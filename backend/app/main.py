import asyncio
import contextlib
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.v1.routes import router
from app.core.config import Settings, get_settings
from app.db.base import to_local, utcnow
from app.db.seed import seed_demo
from app.db.session import init_schema, make_engine, make_session_factory
from app.services import ask_timeout, chat_turns, coordinator_selfcheck, data_breeding, notices, ops_notifications
from app.services import storage as storage_svc
from app.services.goals import run_tick

log = logging.getLogger("orbit")


def _tick_once(app: FastAPI) -> None:
    with app.state.session_factory() as db:
        changed = run_tick(
            db,
            settings=app.state.settings,
            transport=getattr(app.state, "llm_transport", None),
        )
        if changed:
            log.debug("tick changed goals: %s", changed)
        ops_notifications.note_scheduler_tick(db)


BREEDING_POLL_INTERVAL_SECONDS = 2.5  # 数据繁衍任务轮询节流：若干次 tick 才访问一次远端


def _breeding_poll_once(app: FastAPI) -> None:
    """节流轮询数据繁衍任务（避免每个 1 秒 tick 都 SSH 一次）。"""
    now = time.monotonic()
    last = getattr(app.state, "breeding_last_poll", 0.0)
    if last and (now - last) < BREEDING_POLL_INTERVAL_SECONDS:
        return
    app.state.breeding_last_poll = now
    with app.state.session_factory() as db:
        data_breeding.poll_tasks(db, app.state.settings)


SELFCHECK_POLL_INTERVAL_SECONDS = 15.0  # 协调者定时自检扫描节流：无需每个 tick 都查库


def _selfcheck_once(app: FastAPI) -> None:
    """节流扫描协调者对话是否超时无消息，超时则登记自检通知。"""
    now = time.monotonic()
    last = getattr(app.state, "selfcheck_last_scan", 0.0)
    if last and (now - last) < SELFCHECK_POLL_INTERVAL_SECONDS:
        return
    app.state.selfcheck_last_scan = now
    created = coordinator_selfcheck.scan(app.state)
    if created:
        log.info("coordinator self-check queued %s notice(s)", created)


ASK_TIMEOUT_POLL_INTERVAL_SECONDS = 15.0


def _ask_timeout_once(app: FastAPI) -> None:
    """节流扫描协调者待答提问是否超时，超时则告知协调者按自己的思路继续。"""
    now = time.monotonic()
    last = getattr(app.state, "ask_timeout_last_scan", 0.0)
    if last and (now - last) < ASK_TIMEOUT_POLL_INTERVAL_SECONDS:
        return
    app.state.ask_timeout_last_scan = now
    handled = ask_timeout.scan(app.state)
    if handled:
        log.info("ask timeout auto-continue queued %s goal(s)", handled)


async def _scheduler(app: FastAPI) -> None:
    interval = max(0.05, float(app.state.settings.sim_tick_seconds))
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(notices.deliver, app.state)
            await asyncio.to_thread(_tick_once, app)
        except Exception as exc:
            log.exception("simulation tick failed")
            ops_notifications.note_scheduler_error(exc)
        try:
            await asyncio.to_thread(_selfcheck_once, app)
        except Exception:
            log.exception("coordinator self-check scan failed")
        try:
            await asyncio.to_thread(_ask_timeout_once, app)
        except Exception:
            log.exception("ask timeout scan failed")
        try:
            await asyncio.to_thread(_breeding_poll_once, app)
        except Exception:
            log.exception("data breeding poll failed")


SCHEDULER_GUARD_INTERVAL_SECONDS = 30.0


def _check_scheduler_stall(app: FastAPI) -> None:
    with app.state.session_factory() as db:
        ops_notifications.check_scheduler_stall(db)


async def _scheduler_guard(app: FastAPI) -> None:
    """独立守护协程：调度循环被阻塞（不是进程退出）时也能发现停摆并通知管理员。"""
    while True:
        await asyncio.sleep(SCHEDULER_GUARD_INTERVAL_SECONDS)
        try:
            await asyncio.to_thread(_check_scheduler_stall, app)
        except Exception:
            log.exception("scheduler stall check failed")


def _sample_storage_once(app: FastAPI) -> None:
    with app.state.session_factory() as db:
        created = storage_svc.collect_samples(db, app.state.settings)
        pruned = storage_svc.prune_samples(db, app.state.settings)
        storage_svc.check_disk_alerts(db, app.state.settings)  # 磁盘水位告警（采样顺带判定，失败不影响采样）
        if created or pruned:
            log.debug("storage samples created=%s pruned=%s", created, pruned)


async def _storage_sampler(app: FastAPI) -> None:
    """每 storage_sample_seconds（默认 15 分钟）记录一次各运行环境的存储快照。"""
    import os

    # 测试环境不需要后台采样：它会与对话事件的高频写入争抢 SQLite 写锁，且断言不依赖采样
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("ORBIT_DISABLE_STORAGE_SAMPLER"):
        return
    interval = max(60, int(getattr(app.state.settings, "storage_sample_seconds", 900) or 900))
    await asyncio.sleep(5)  # 启动后先采一次，页面立刻有基线
    while True:
        try:
            await asyncio.to_thread(_sample_storage_once, app)
        except Exception:
            log.exception("storage sampling failed")
        await asyncio.sleep(interval)


NOTICE_WORKER_INTERVAL_SECONDS = 30.0
DAILY_DIGEST_HOUR = 9


def _notice_worker_once(app: FastAPI) -> None:
    """外发 Webhook 队列；每天本地 09:00 后第一次触发时生成摘要并清理过期通知。"""
    try:
        from app.services import notification_webhook

        sent = notification_webhook.dispatch_pending(session_factory=app.state.session_factory)
        if sent:
            log.info("dispatched %s user notification(s) to webhook", sent)
    except Exception:  # noqa: BLE001 外发失败不影响其余定时任务
        log.exception("notification webhook dispatch failed")
    # 停止实验兜底提醒：与调度是否启用无关，必须放在 sim_autostart 提前返回之前
    try:
        from app.services import goals as goals_svc

        with app.state.session_factory() as db:
            sent = goals_svc.check_stop_fallbacks(db, app.state.settings)
            db.commit()
        if sent:
            log.info("sent %s stop fallback notice(s)", sent)
    except Exception:  # noqa: BLE001 兜底检查失败不影响其余定时任务
        log.exception("stop fallback check failed")
    # 定时消息：到点把协调者写的提醒投递回本目标对话；与调度是否启用无关，必须放在 sim_autostart 提前返回之前
    try:
        from app.services import scheduled_messages

        with app.state.session_factory() as db:
            fired = scheduled_messages.fire_due(db)
            db.commit()
        if fired:
            log.info("fired %s scheduled message(s)", fired)
    except Exception:  # noqa: BLE001 定时消息失败不影响其余定时任务
        log.exception("scheduled message dispatch failed")
    if not getattr(app.state.settings, "sim_autostart", False):
        # 研究调度未启用时不生成研究摘要（与 _scheduler_guard 的启用条件保持一致）
        return
    try:
        local_now = to_local(utcnow())
        if local_now.hour < DAILY_DIGEST_HOUR:
            return
        day = local_now.date().isoformat()
        if getattr(app.state, "daily_maintenance_day", "") == day:
            return
        app.state.daily_maintenance_day = day
        from app.services import daily_digest

        stats = daily_digest.run_daily_maintenance(app.state.session_factory)
        log.info("daily maintenance: %s", stats)
    except Exception:  # noqa: BLE001 摘要 / 清理失败不影响调度器
        log.exception("daily maintenance failed")


async def _notice_worker(app: FastAPI) -> None:
    """每 30 秒处理一次通知外发与每日维护，独立协程，不阻塞 tick。"""
    while True:
        await asyncio.sleep(NOTICE_WORKER_INTERVAL_SECONDS)
        try:
            await asyncio.to_thread(_notice_worker_once, app)
        except Exception:  # noqa: BLE001
            log.exception("notification worker failed")


def _resolve_dist(settings: Settings) -> Path:
    if settings.frontend_dist:
        return Path(settings.frontend_dist)
    return Path(__file__).resolve().parents[2] / "frontend" / "dist"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine = make_engine(settings.database_url)
    init_schema(engine)
    session_factory = make_session_factory(engine)
    if settings.seed_demo:
        # 仅在显式开启 ORBIT_SEED_DEMO=true 时写入演示数据；默认不写入
        log.info("seed_demo enabled: writing demo data")
        with session_factory() as db:
            seed_demo(db)
    # 启动对账：进程重启会带走正在执行的 Agent 调用，把库里仍为 running 的会话收尾为中断
    restart_stats: dict = {"experiments": {}, "agent_sessions": {}, "chat_turns": []}
    try:
        from app.services import sim as sim_svc

        with session_factory() as db:
            stats = sim_svc.reconcile_experiments_on_startup(db, settings=settings)
        restart_stats["experiments"] = stats
        if any(stats.values()):
            log.info("reconciled experiments on startup: %s", stats)
    except Exception:  # noqa: BLE001 对账失败不能阻止服务启动
        log.exception("startup reconcile of experiments failed")
    try:
        from app.services import experiment_trace

        with session_factory() as db:
            stale = experiment_trace.reconcile_interrupted_sessions(db)
        if stale:
            log.info("reconciled %s interrupted agent session(s) on startup", stale)
        stats = experiment_trace.resume_interrupted_sessions(session_factory, settings=settings)
        restart_stats["agent_sessions"] = {"closed": stale, **stats}
        if any(stats.values()):
            log.info("resumed interrupted agent session(s) on startup: %s", stats)
    except Exception:  # noqa: BLE001 对账失败不能阻止服务启动
        log.exception("startup reconcile of agent sessions failed")
    # 对话轮次对账：上一进程遗留的 running 轮次改为 interrupted，启动完成后自动续跑
    try:
        restart_stats["chat_turns"] = chat_turns.reconcile_on_startup(session_factory) or []
    except Exception:  # noqa: BLE001 对账失败不能阻止服务启动
        log.exception("startup reconcile of chat turns failed")
    # 平台事件与排队消息自愈：重启会带走 notice 回合，重置卡住的「处理中」并过期无回合的「排队中」
    try:
        with session_factory() as db:
            reset = notices.reset_stuck(db)
            expired = chat_turns.expire_stale_queued(db)
            db.commit()
        if reset or expired:
            log.info("startup self-heal: reset %s notice(s), expired %s queued message(s)", reset, expired)
    except Exception:  # noqa: BLE001 对账失败不能阻止服务启动
        log.exception("startup self-heal of notices and queued messages failed")
    # 子 Agent 对账：只读子 Agent 可安全自动续跑，running 改为 interrupted 后由启动流程重新投递
    try:
        from app.services import subagents

        subagents.reconcile_on_startup(session_factory)
    except Exception:  # noqa: BLE001 对账失败不能阻止服务启动
        log.exception("startup reconcile of subagent sessions failed")
    # 重启影响汇总：受影响的实验 / Agent 会话 / 对话轮次按属主各发一条通知（失败不影响启动）
    try:
        from app.services import startup_notices

        startup_notices.summarize_restart(session_factory, restart_stats)
    except Exception:  # noqa: BLE001 通知失败不能阻止服务启动
        log.exception("startup restart summary notice failed")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        tasks: list[asyncio.Task] = []
        # 服务重启后续跑中断的对话轮次与只读子 Agent（后台线程执行，不阻塞启动）
        try:
            from app.services import chat_runtime, subagents

            subagents.resume_interrupted(app.state)
            chat_runtime.resume_interrupted(app.state)
        except Exception:  # noqa: BLE001 续跑失败不能阻止服务启动
            log.exception("resume interrupted chat turns failed")
        if settings.sim_autostart:
            ops_notifications.note_scheduler_start()
            tasks.append(asyncio.create_task(_scheduler(app)))
            tasks.append(asyncio.create_task(_scheduler_guard(app)))
        tasks.append(asyncio.create_task(_storage_sampler(app)))
        tasks.append(asyncio.create_task(_notice_worker(app)))
        yield
        for task in tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="Orbit API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    origins = [o.strip() for o in settings.cors_origins.split(",")] if settings.cors_origins else ["*"]
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=False, allow_methods=["*"], allow_headers=["*"])
    app.include_router(router, prefix="/api/v1")

    @app.get("/healthz", include_in_schema=False)
    def root_health():
        # 带上服务名、API 版本与时间，供桌面端连接诊断/断线提示展示
        from app.db.base import local_str, utcnow
        from app.services.build_info import API_VERSION

        return {
            "ok": True,
            "service": "orbit-backend",
            "api_version": API_VERSION,
            "app_version": app.version,
            "time": local_str(utcnow()),
        }

    # 桌面端自动更新包目录（latest.yml + 安装包 + blockmap）：配置 ORBIT_DESKTOP_UPDATE_DIR 后只读托管
    desktop_update_dir = str(getattr(settings, "desktop_update_dir", "") or "").strip()
    if desktop_update_dir and Path(desktop_update_dir).is_dir():
        app.mount("/desktop-updates", StaticFiles(directory=desktop_update_dir), name="desktop-updates")

    dist = _resolve_dist(settings)
    index_file = dist / "index.html"
    if index_file.exists():
        assets = dist / "assets"
        if assets.exists():
            app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (dist / full_path).resolve()
            if full_path and candidate.is_file() and str(candidate).startswith(str(dist.resolve())):
                # 入口 HTML 不缓存，避免升级后浏览器继续引用旧版前端资源
                if candidate.suffix.lower() == ".html":
                    return FileResponse(candidate, headers={"Cache-Control": "no-cache"})
                return FileResponse(candidate)
            return FileResponse(index_file, headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
