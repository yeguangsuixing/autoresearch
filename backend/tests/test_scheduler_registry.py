"""统一后台任务调度（SchedulerRegistry）单元测试。

覆盖：interval 调度与状态记录、异常隔离、enabled 动态开关、run_immediately / initial_delay、
once_per_day、shutdown 后不再运行、create_app 后的注册表内容与 lifespan 启停、
ops overview 的 scheduler 字段。
"""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from app.main import (
    ASK_TIMEOUT_POLL_INTERVAL_SECONDS,
    BREEDING_POLL_INTERVAL_SECONDS,
    DAILY_DIGEST_HOUR,
    NOTICE_WORKER_INTERVAL_SECONDS,
    SCHEDULER_GUARD_INTERVAL_SECONDS,
    SELFCHECK_POLL_INTERVAL_SECONDS,
    _build_scheduler,
    create_app,
)
from app.services.scheduler import ScheduledTask, SchedulerRegistry

EXPECTED_TASKS = {
    "tick",
    "scheduler_guard",
    "selfcheck",
    "ask_timeout",
    "breeding_poll",
    "storage_sampler",
    "notice_webhook",
    "stop_fallback",
    "scheduled_messages",
    "daily_digest",
}


def _app_stub(**attrs):
    return SimpleNamespace(state=SimpleNamespace(**attrs))


async def _wait_until(predicate, timeout: float = 3.0, interval: float = 0.005) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return predicate()


def test_task_runs_on_interval_and_records_status():
    app = _app_stub()
    calls: list[float] = []

    async def _main():
        registry = SchedulerRegistry()
        registry.register(ScheduledTask(
            name="quick", interval=0.05, run_once=lambda a: calls.append(time.monotonic()),
        ))
        registry.start(app)
        try:
            assert await _wait_until(lambda: len(calls) >= 3, timeout=3.0)
        finally:
            await registry.shutdown()
        return registry.status()

    status = asyncio.run(_main())
    item = next(s for s in status if s["name"] == "quick")
    assert item["runs"] == len(calls) and len(calls) >= 3
    assert item["last_run_at"] is not None
    assert item["last_error"] == ""
    assert item["errors"] == 0
    assert item["last_duration_ms"] is not None and item["last_duration_ms"] >= 0
    assert item["interval"] == 0.05 and item["enabled"] is True
    # 相邻两次调用的间隔接近任务间隔，不应明显快于 interval
    assert calls[-1] - calls[0] >= 0.05 * 2 * 0.8


def test_task_error_is_isolated_and_loop_continues():
    app = _app_stub()
    attempts: list[int] = []
    seen_errors: list[BaseException] = []

    def flaky(_app):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("boom")

    async def _main():
        registry = SchedulerRegistry()
        registry.register(ScheduledTask(
            name="flaky", interval=0.03, run_once=flaky,
            on_error=seen_errors.append,
        ))
        registry.start(app)
        try:
            assert await _wait_until(lambda: len(attempts) >= 3 and registry.get("flaky").runs >= 2, timeout=3.0)
            last_error_on_success = registry.get("flaky").last_error
        finally:
            await registry.shutdown()
        return registry.status(), last_error_on_success

    status, last_error_on_success = asyncio.run(_main())
    item = next(s for s in status if s["name"] == "flaky")
    assert item["errors"] == 1
    assert item["runs"] == len(attempts) - 1
    # 最近一次成功执行后 last_error 被清空，errors 累计保留
    assert last_error_on_success == ""
    assert len(seen_errors) == 1 and str(seen_errors[0]) == "boom"


def test_task_error_persists_when_always_failing():
    app = _app_stub()

    def always_fail(_app):
        raise ValueError("bad")

    async def _main():
        registry = SchedulerRegistry()
        registry.register(ScheduledTask(name="always_fail", interval=0.02, run_once=always_fail))
        registry.register(ScheduledTask(name="healthy", interval=0.02, run_once=lambda a: None))
        registry.start(app)
        try:
            assert await _wait_until(
                lambda: registry.get("always_fail").errors >= 2 and registry.get("healthy").runs >= 1,
                timeout=3.0,
            )
        finally:
            await registry.shutdown()
        return registry

    registry = asyncio.run(_main())
    task = registry.get("always_fail")
    assert task.errors >= 2
    assert task.runs == 0
    assert task.last_error == "ValueError: bad"
    assert task.last_run_at is not None
    # 异常不终止循环：其他任务照常运行；shutdown 后循环已退出
    assert registry.get("healthy").runs >= 1
    assert registry.running is False


def test_disabled_task_does_not_run_and_toggle_is_dynamic():
    app = _app_stub(flag=False)
    calls: list[int] = []

    async def _main():
        registry = SchedulerRegistry()
        registry.register(ScheduledTask(
            name="gated", interval=0.02, run_once=lambda a: calls.append(1), enabled=lambda a: a.state.flag,
        ))
        registry.start(app)
        await asyncio.sleep(0.12)
        assert calls == []
        assert registry.status()[0]["enabled"] is False
        app.state.flag = True
        assert await _wait_until(lambda: len(calls) >= 2, timeout=3.0)
        assert registry.status()[0]["enabled"] is True
        await registry.shutdown()

    asyncio.run(_main())
    assert len(calls) >= 2


def test_run_immediately_runs_before_interval():
    app = _app_stub()
    marks: list[float] = []

    async def _main():
        registry = SchedulerRegistry()
        registry.register(ScheduledTask(
            name="immediate", interval=30.0, run_once=lambda a: marks.append(time.monotonic()),
            run_immediately=True,
        ))
        started = time.monotonic()
        registry.start(app)
        try:
            assert await _wait_until(lambda: registry.get("immediate").runs >= 1, timeout=1.0)
            assert time.monotonic() - started < 1.0
            await asyncio.sleep(0.1)
            assert registry.get("immediate").runs == 1  # 30 秒间隔内不会再次触发
        finally:
            await registry.shutdown()

    asyncio.run(_main())
    assert len(marks) >= 1


def test_initial_delay_and_once_per_day():
    app = _app_stub()
    calls: list[str] = []

    async def _main():
        registry = SchedulerRegistry()
        registry.register(ScheduledTask(
            name="late", interval=0.02, run_once=lambda a: calls.append("late"), initial_delay=0.15,
        ))
        registry.register(ScheduledTask(
            name="daily", interval=0.02, run_once=lambda a: calls.append("daily"), once_per_day=True,
        ))
        registry.start(app)
        try:
            assert await _wait_until(lambda: "daily" in calls, timeout=1.0)
            await asyncio.sleep(0.12)
            assert calls.count("daily") == 1  # 每天只成功执行一次
            assert "late" not in calls  # 尚未到 initial_delay
            assert await _wait_until(lambda: "late" in calls, timeout=1.0)
        finally:
            await registry.shutdown()

    asyncio.run(_main())
    assert calls.count("late") == 1
    assert calls.count("daily") == 1


def test_async_run_once_is_awaited_directly():
    app = _app_stub()
    calls: list[int] = []

    async def coro(_app):
        calls.append(1)

    async def _main():
        registry = SchedulerRegistry()
        registry.register(ScheduledTask(name="coro", interval=0.02, run_once=coro))
        registry.start(app)
        try:
            assert await _wait_until(lambda: len(calls) >= 2, timeout=3.0)
        finally:
            await registry.shutdown()

    asyncio.run(_main())
    assert len(calls) >= 2


def test_sync_task_runs_in_worker_thread():
    app = _app_stub()
    threads: list[int] = []

    async def _main():
        registry = SchedulerRegistry()
        registry.register(ScheduledTask(
            name="worker", interval=0.02, run_once=lambda a: threads.append(threading.get_ident()),
        ))
        registry.start(app)
        try:
            assert await _wait_until(lambda: len(threads) >= 1, timeout=3.0)
        finally:
            await registry.shutdown()

    main_ident = threading.get_ident()
    asyncio.run(_main())
    assert threads and threads[0] != main_ident


def test_shutdown_stops_further_runs_and_is_idempotent():
    app = _app_stub()
    calls: list[int] = []

    async def _main():
        registry = SchedulerRegistry()
        registry.register(ScheduledTask(name="t", interval=0.02, run_once=lambda a: calls.append(1)))
        runner = registry.start(app)
        assert await _wait_until(lambda: len(calls) >= 1, timeout=3.0)
        await registry.shutdown()
        assert runner.done()
        assert registry.running is False
        count = len(calls)
        await asyncio.sleep(0.1)
        assert len(calls) == count
        await registry.shutdown()  # 重复关闭不报错
        assert len(calls) == count

    asyncio.run(_main())


def test_shutdown_while_task_running_cancels_cleanly():
    app = _app_stub()

    async def _main():
        started = asyncio.Event()
        finished = asyncio.Event()

        async def slow(_app):
            started.set()
            try:
                await asyncio.sleep(10)
            finally:
                finished.set()

        registry = SchedulerRegistry()
        registry.register(ScheduledTask(name="slow", interval=0.01, run_once=slow, run_immediately=True))
        runner = registry.start(app)
        await asyncio.wait_for(started.wait(), timeout=2.0)
        await registry.shutdown(timeout=2.0)
        assert runner.done()
        assert finished.is_set()
        assert registry.get("slow").runs == 0 and registry.get("slow").errors == 0

    asyncio.run(_main())


def test_register_rejects_duplicates_and_non_positive_interval():
    registry = SchedulerRegistry()
    registry.register(ScheduledTask(name="a", interval=1.0, run_once=lambda a: None))
    with pytest.raises(ValueError):
        registry.register(ScheduledTask(name="a", interval=1.0, run_once=lambda a: None))
    with pytest.raises(ValueError):
        registry.register(ScheduledTask(name="b", interval=0.0, run_once=lambda a: None))
    assert registry.names() == ["a"]


def test_status_tolerates_exception_in_enabled_check():
    app = _app_stub(flag=False)

    def broken_enabled(_app):
        raise RuntimeError("nope")

    registry = SchedulerRegistry()
    registry.register(ScheduledTask(name="a", interval=1.0, run_once=lambda a: None, enabled=broken_enabled))
    registry.register(ScheduledTask(name="b", interval=1.0, run_once=lambda a: None, enabled=lambda a: a.state.flag))
    items = registry.status(app)
    assert [item["enabled"] for item in items] == [False, False]


def test_create_app_registers_expected_tasks_and_intervals(settings):
    app = create_app(settings)
    registry = app.state.scheduler
    assert isinstance(registry, SchedulerRegistry)
    assert set(registry.names()) == EXPECTED_TASKS
    intervals = {task.name: task.interval for task in registry._tasks}
    assert intervals["tick"] == max(0.05, float(settings.sim_tick_seconds))
    assert intervals["scheduler_guard"] == SCHEDULER_GUARD_INTERVAL_SECONDS
    assert intervals["selfcheck"] == SELFCHECK_POLL_INTERVAL_SECONDS
    assert intervals["ask_timeout"] == ASK_TIMEOUT_POLL_INTERVAL_SECONDS
    assert intervals["breeding_poll"] == BREEDING_POLL_INTERVAL_SECONDS
    assert intervals["notice_webhook"] == NOTICE_WORKER_INTERVAL_SECONDS
    assert intervals["stop_fallback"] == NOTICE_WORKER_INTERVAL_SECONDS
    assert intervals["scheduled_messages"] == NOTICE_WORKER_INTERVAL_SECONDS
    assert intervals["daily_digest"] == NOTICE_WORKER_INTERVAL_SECONDS
    assert intervals["storage_sampler"] == max(60.0, float(settings.storage_sample_seconds))
    # 节流变量已从 app.state 移除，状态由 registry 维护
    for attr in ("ask_timeout_last_scan", "selfcheck_last_scan", "breeding_last_poll", "daily_maintenance_day"):
        assert not hasattr(app.state, attr)
    status = {item["name"]: item for item in app.state.scheduler_status}
    assert set(status) == EXPECTED_TASKS
    assert status["tick"]["enabled"] is False  # 测试 settings 默认 sim_autostart=False
    assert status["scheduler_guard"]["enabled"] is False
    assert status["ask_timeout"]["enabled"] is False
    assert status["selfcheck"]["enabled"] is False
    assert status["breeding_poll"]["enabled"] is False
    assert status["daily_digest"]["enabled"] is False
    assert status["notice_webhook"]["enabled"] is True
    assert status["stop_fallback"]["enabled"] is True
    assert status["scheduled_messages"]["enabled"] is True
    assert status["storage_sampler"]["enabled"] is False  # conftest 默认关闭存储采样


def test_scheduler_settings_are_applied_from_settings(tmp_path):
    from app.core.config import Settings

    custom = Settings(
        database_url=f"sqlite:///{tmp_path / 'custom.db'}",
        sim_autostart=False,
        seed_demo=False,
        sim_tick_seconds=7.5,
        storage_sample_seconds=120,
        frontend_dist=str(tmp_path / "no-dist"),
        workspace_dir=str(tmp_path / "workspaces"),
    )
    registry = _build_scheduler(custom)
    assert registry.get("tick").interval == 7.5
    assert registry.get("storage_sampler").interval == 120.0
    short = Settings(
        database_url=f"sqlite:///{tmp_path / 'short.db'}",
        sim_tick_seconds=0.001,
        storage_sample_seconds=1,
    )
    registry = _build_scheduler(short)
    assert registry.get("tick").interval == 0.05  # 下限保护
    assert registry.get("storage_sampler").interval == 60.0


def test_lifespan_starts_registry_and_shutdown_stops_it(settings):
    application = create_app(settings)
    registry = application.state.scheduler
    assert registry.running is False  # 未进入 lifespan 前不启动

    runner_holder: list = []

    async def _main():
        async with application.router.lifespan_context(application) as _:
            assert registry.running is True
            runner_holder.append(registry._runner)
            assert all("runs" in item for item in application.state.scheduler_status)
        assert registry.running is False
        assert runner_holder[0].done()

    asyncio.run(_main())
    # 退出后再次关闭是幂等的
    asyncio.run(registry.shutdown())


def test_sim_autostart_off_skips_tick_tasks_but_notice_worker_runs(settings, monkeypatch):
    """sim_autostart=False 时 tick / guard / 扫描类任务不执行；通知三项照常到点执行。"""
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "1")
    application = create_app(settings)
    registry = application.state.scheduler
    for name in ("tick", "scheduler_guard", "ask_timeout", "selfcheck", "breeding_poll"):
        task = registry.get(name)
        assert task.enabled(application) is False
        task.interval = 0.02  # 即便到期也因 enabled=False 被跳过
    for name in ("notice_webhook", "stop_fallback", "scheduled_messages"):
        registry.get(name).interval = 0.02
        assert registry.get(name).enabled is None  # 无条件启用

    async def _main():
        registry.start(application)
        try:
            assert await _wait_until(
                lambda: registry.get("notice_webhook").runs >= 1
                and registry.get("stop_fallback").runs >= 1
                and registry.get("scheduled_messages").runs >= 1,
                timeout=5.0,
            )
            await asyncio.sleep(0.1)
            for name in ("tick", "scheduler_guard", "ask_timeout", "selfcheck", "breeding_poll"):
                assert registry.get(name).runs == 0, name
        finally:
            await registry.shutdown()

    asyncio.run(_main())


def test_daily_digest_enabled_respects_sim_autostart_and_hour(monkeypatch):
    from app import main as main_svc

    application = _app_stub(settings=SimpleNamespace(sim_autostart=False))
    monkeypatch.setattr(main_svc, "to_local", lambda dt: SimpleNamespace(hour=23))
    assert main_svc._daily_digest_enabled(application) is False
    application.state.settings = SimpleNamespace(sim_autostart=True)
    assert main_svc._daily_digest_enabled(application) is True
    monkeypatch.setattr(main_svc, "to_local", lambda dt: SimpleNamespace(hour=DAILY_DIGEST_HOUR - 1))
    assert main_svc._daily_digest_enabled(application) is False


def test_ops_overview_exposes_scheduler_status(client, h_admin1):
    r = client.get("/api/v1/ops/overview", headers=h_admin1)
    assert r.status_code == 200, r.text
    items = r.json()["scheduler"]
    assert isinstance(items, list)
    by_name = {item["name"]: item for item in items}
    assert set(by_name) == EXPECTED_TASKS
    for item in items:
        assert {"name", "interval", "enabled", "last_run_at", "last_error", "runs", "errors", "last_duration_ms"} <= set(item)
        assert item["interval"] > 0
        assert isinstance(item["enabled"], bool)
        assert isinstance(item["runs"], int) and isinstance(item["errors"], int)
