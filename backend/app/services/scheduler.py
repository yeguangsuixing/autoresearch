"""统一后台任务调度：把进程内的周期任务收敛到一个 ``SchedulerRegistry``。

设计要点：
- 每个周期任务声明为 ``ScheduledTask``（名字、间隔、同步 / 异步 ``run_once``、启用条件、
  是否立即执行、是否每日只跑一次、错误回调），取代分散在 ``main.py`` 里的
  ``app.state.*_last_scan`` / ``daily_maintenance_day`` 之类的进程内节流变量；
- ``SchedulerRegistry.run(app)`` 是**单个** asyncio 循环：按到期时间串行 ``await``
  各任务（同步函数放进 ``asyncio.to_thread``，不阻塞事件循环），某个任务抛异常只记录
  ``last_error`` / ``errors``，不会终止循环；
- ``SchedulerRegistry.shutdown()`` 取消调度循环并等待其退出，供 FastAPI lifespan
  优雅关闭；``status()`` 暴露每个任务的运行状态，供 ``/ops/overview`` 展示；
- 只负责「周期任务」，不托管各处独立的线程池 / 守护线程。
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.db.base import local_str, to_local, utcnow

log = logging.getLogger("orbit")

# 状态里 last_error 摘要最大长度
ERROR_MAX_LENGTH = 300
# shutdown 等待调度循环退出的默认超时（秒）
SHUTDOWN_TIMEOUT_SECONDS = 5.0


@dataclass
class ScheduledTask:
    """一个周期任务的定义 + 运行状态。

    - ``run_once(app)``：入参是 FastAPI 应用（或带 ``state`` 的对象），可为同步函数
      （放到后台线程执行）或 ``async def`` 协程函数；
    - ``interval``：相邻两次执行之间的目标间隔（秒，从上一次执行结束开始计）；
    - ``min_gap``：可选的最小间隔下限，实际周期 = ``max(interval, min_gap)``；
    - ``enabled(app)``：每次到期时动态判定是否执行（如 ``sim_autostart``、本地 9 点后），
      返回 False 时跳过本次但不影响后续到期检查；
    - ``run_immediately``：启动后立即执行第一次（默认先等一个周期）；
    - ``initial_delay``：启动后第一次执行的延迟（秒），优先于 ``run_immediately``；
    - ``once_per_day``：按本地日期每天只成功执行一次（用于每日摘要 / 清理）；
    - ``on_error(exc)``：执行抛异常时的额外回调（如调度器心跳错误摘要），自身异常被吞掉。
    """

    name: str
    interval: float
    run_once: Callable[[Any], Any]
    enabled: Callable[[Any], bool] | None = None
    min_gap: float = 0.0
    run_immediately: bool = False
    initial_delay: float | None = None
    once_per_day: bool = False
    on_error: Callable[[BaseException], None] | None = None
    # ---- 运行状态（由 SchedulerRegistry 维护）----
    last_run_at: datetime | None = None
    last_ok_at: datetime | None = None
    last_error: str = ""
    runs: int = 0
    errors: int = 0
    last_duration_ms: float | None = None
    last_run_day: str = ""
    next_due: float = 0.0

    @property
    def period(self) -> float:
        return max(0.0, float(self.interval), float(self.min_gap or 0.0))


class SchedulerRegistry:
    """周期任务注册表：单个 asyncio 循环按到期时间调度，带状态与优雅关闭。"""

    def __init__(self, app: Any = None) -> None:
        self._app = app
        self._tasks: list[ScheduledTask] = []
        self._by_name: dict[str, ScheduledTask] = {}
        self._runner: asyncio.Task | None = None
        self._stopped = False

    # ------------------------------------------------------------ 注册 / 查询
    def bind(self, app: Any) -> None:
        """绑定所属应用（用于 ``status()`` 动态判定 enabled；start() 时也会重新绑定）。"""
        self._app = app

    def register(self, task: ScheduledTask) -> ScheduledTask:
        if not task.name:
            raise ValueError("scheduled task requires a name")
        if task.name in self._by_name:
            raise ValueError(f"duplicate scheduled task: {task.name}")
        if task.period <= 0:
            raise ValueError(f"scheduled task {task.name} requires a positive interval")
        self._tasks.append(task)
        self._by_name[task.name] = task
        return task

    def get(self, name: str) -> ScheduledTask | None:
        return self._by_name.get(name)

    def names(self) -> list[str]:
        return [task.name for task in self._tasks]

    def __len__(self) -> int:
        return len(self._tasks)

    @property
    def running(self) -> bool:
        return self._runner is not None and not self._runner.done()

    def status(self, app: Any = None) -> list[dict]:
        """每个任务的状态快照（JSON 可序列化），供 ``/ops/overview`` 等展示。"""
        target = app if app is not None else self._app
        return [
            {
                "name": task.name,
                "interval": task.period,
                "enabled": self._is_enabled(task, target),
                "last_run_at": local_str(task.last_run_at) if task.last_run_at is not None else None,
                "last_error": task.last_error,
                "runs": task.runs,
                "errors": task.errors,
                "last_duration_ms": task.last_duration_ms,
            }
            for task in self._tasks
        ]

    # ------------------------------------------------------------ 生命周期
    def start(self, app: Any) -> asyncio.Task:
        """在事件循环里启动调度循环（幂等：已在运行则返回现有 task）。"""
        self._app = app
        if self._runner is not None and not self._runner.done():
            return self._runner
        self._stopped = False
        self._runner = asyncio.create_task(self.run(app), name="scheduler-registry")
        return self._runner

    async def run(self, app: Any) -> None:
        """调度主循环：不断挑出到期任务串行执行，取消时干净退出。"""
        self._app = app
        self._stopped = False
        if self._runner is None:
            self._runner = asyncio.current_task()
        now = time.monotonic()
        for task in self._tasks:
            task.next_due = now + self._first_delay(task)
        try:
            while not self._stopped:
                now = time.monotonic()
                due = [task for task in self._tasks if task.next_due <= now]
                if due:
                    for task in due:
                        if self._stopped:
                            return
                        if not self._is_enabled(task, app):
                            task.next_due = time.monotonic() + task.period
                            continue
                        if task.once_per_day and task.last_run_day == self._today():
                            task.next_due = time.monotonic() + task.period
                            continue
                        await self._execute(task, app)
                    self._publish_status(app)
                    continue
                await asyncio.sleep(self._sleep_seconds(now))
        except asyncio.CancelledError:
            raise
        finally:
            if self._runner is asyncio.current_task():
                self._runner = None

    async def shutdown(self, timeout: float = SHUTDOWN_TIMEOUT_SECONDS) -> None:
        """取消调度循环并等待其退出（可重复调用）。"""
        self._stopped = True
        runner = self._runner
        self._runner = None
        if runner is None or runner.done():
            return
        runner.cancel()
        with contextlib.suppress(asyncio.CancelledError, asyncio.TimeoutError):
            await asyncio.wait_for(runner, timeout=timeout)

    # ------------------------------------------------------------ 内部实现
    def _first_delay(self, task: ScheduledTask) -> float:
        if task.initial_delay is not None:
            return max(0.0, float(task.initial_delay))
        if task.run_immediately:
            return 0.0
        return task.period

    def _sleep_seconds(self, now: float) -> float:
        if not self._tasks:
            return 1.0
        wait = min(max(0.0, task.next_due - now) for task in self._tasks)
        return max(0.001, wait)

    def _is_enabled(self, task: ScheduledTask, app: Any) -> bool:
        if task.enabled is None:
            return True
        if app is None:
            return False
        try:
            return bool(task.enabled(app))
        except Exception:  # noqa: BLE001 启用条件异常按禁用处理，不影响其余任务
            log.exception("scheduled task %s enabled check failed", task.name)
            return False

    @staticmethod
    def _today() -> str:
        return to_local(utcnow()).date().isoformat()

    def _publish_status(self, app: Any) -> None:
        """把状态快照同步到 ``app.state.scheduler_status``（兼容直接读取该属性的旧入口）。"""
        state = getattr(app, "state", None)
        if state is None:
            return
        with contextlib.suppress(Exception):
            state.scheduler_status = self.status(app)

    async def _execute(self, task: ScheduledTask, app: Any) -> None:
        started = time.monotonic()
        task.last_run_at = utcnow()
        try:
            if inspect.iscoroutinefunction(task.run_once):
                await task.run_once(app)
            else:
                outcome = await asyncio.to_thread(task.run_once, app)
                if inspect.isawaitable(outcome):
                    await outcome
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 单个任务失败不能终止调度循环
            task.errors += 1
            task.last_error = f"{type(exc).__name__}: {exc}".strip()[:ERROR_MAX_LENGTH]
            log.exception("scheduled task %s failed", task.name)
            if task.on_error is not None:
                try:
                    task.on_error(exc)
                except Exception:  # noqa: BLE001 错误回调失败不影响循环
                    log.exception("scheduled task %s on_error callback failed", task.name)
        else:
            task.runs += 1
            task.last_error = ""
            task.last_ok_at = utcnow()
            task.last_run_day = self._today()
        finally:
            task.last_duration_ms = round((time.monotonic() - started) * 1000.0, 2)
            task.next_due = time.monotonic() + task.period
