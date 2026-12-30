import asyncio
import contextlib
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import Response
from starlette.types import Scope

from app.api.v1.routes import router
from app.core.config import Settings, get_settings
from app.db.base import to_local, utcnow
from app.db.seed import seed_demo
from app.db.session import init_schema, make_engine, make_session_factory
from app.models import Goal, Project
from app.services import (
    ask_timeout,
    chat_turns,
    coordinator_selfcheck,
    data_breeding,
    director_review,
    notices,
    ops_notifications,
)

# 说明：director_review 复盘以「对话事件 + 模型训练专家 Agent 答复」方式运行，见 app.services.director_review
from app.services import storage as storage_svc
from app.services.goals import run_tick
from app.services.scheduler import ScheduledTask, SchedulerRegistry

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


BREEDING_POLL_INTERVAL_SECONDS = 2.5  # 数据繁衍任务轮询间隔（注册为 scheduler 任务 breeding_poll）


def _breeding_poll_once(app: FastAPI) -> None:
    """轮询一次数据繁衍任务（旧入口：节流已收敛到 SchedulerRegistry 的 interval）。"""
    with app.state.session_factory() as db:
        data_breeding.poll_tasks(db, app.state.settings)


SELFCHECK_POLL_INTERVAL_SECONDS = 15.0  # 协调者定时自检扫描间隔（注册为 scheduler 任务 selfcheck）


def _selfcheck_once(app: FastAPI) -> None:
    """扫描协调者对话是否超时无消息，超时则登记自检通知。"""
    created = coordinator_selfcheck.scan(app.state)
    if created:
        log.info("coordinator self-check queued %s notice(s)", created)


ASK_TIMEOUT_POLL_INTERVAL_SECONDS = 15.0  # 待答提问超时扫描间隔（注册为 scheduler 任务 ask_timeout）


def _ask_timeout_once(app: FastAPI) -> None:
    """扫描协调者待答提问是否超时，超时则告知协调者按自己的思路继续。"""
    handled = ask_timeout.scan(app.state)
    if handled:
        log.info("ask timeout auto-continue queued %s goal(s)", handled)


DIRECTOR_REVIEW_POLL_INTERVAL_SECONDS = 60.0  # 模型训练专家复盘扫描间隔（注册为 scheduler 任务 director_review）


def _director_review_scan_once(app: FastAPI) -> int:
    """扫描需要定时复盘的目标，并把复盘事件推入项目级模型训练专家对话（调度线程只扫描与投递，不阻塞 LLM 调用）。

    每个项目按 director_review_interval_minutes 节流（NULL 回退系统设置 director_review_interval_seconds；
    0 表示关闭定时复盘，due_goals 会跳过该项目）。
    """
    settings = app.state.settings
    try:
        interval = max(1, int(getattr(settings, "director_review_interval_seconds", 3600) or 3600))
    except (TypeError, ValueError):
        interval = 3600
    with app.state.session_factory() as db:
        due = director_review.due_goals(db, interval_seconds=interval, settings=settings)
    started = 0
    for project_id, goal_id in due:
        try:
            with app.state.session_factory() as db:
                project = db.get(Project, project_id)
                goal = db.get(Goal, goal_id)
                if project is None or goal is None or goal.project_id != project.id:
                    continue
                res = director_review.trigger_review_via_chat(
                    db, project, goal, trigger="scheduled", settings=settings,
                    transport=getattr(app.state, "llm_transport", None), app_state=app.state,
                )
            if res.get("started"):
                started += 1
        except Exception:  # noqa: BLE001 单个目标失败不影响其它目标
            log.exception("start director review failed (project %s goal %s)", project_id, goal_id)
    return started


def _director_review_task(app: FastAPI) -> None:
    try:
        started = _director_review_scan_once(app)
        if started:
            log.info("model expert review started for %s goal(s)", started)
    except Exception:  # noqa: BLE001 扫描异常记日志吞掉，不影响其它调度任务
        log.exception("director review scan failed")


def _director_review_enabled(app: FastAPI) -> bool:
    settings = getattr(app.state, "settings", None)
    if settings is not None and not getattr(settings, "director_review_enabled", True):
        return False
    return bool(getattr(settings, "sim_autostart", False))


def _tick_with_notices(app: FastAPI) -> None:
    """调度 tick 任务：先投递站内通知，再推进目标（与原 ``_scheduler`` 中的两段连续执行等价）。"""
    try:
        notices.deliver(app.state)
        _tick_once(app)
    except Exception:
        # 心跳错误摘要由 registry 的 on_error（ops_notifications.note_scheduler_error）记录
        log.exception("simulation tick failed")
        raise


def _selfcheck_task(app: FastAPI) -> None:
    try:
        _selfcheck_once(app)
    except Exception:
        log.exception("coordinator self-check scan failed")
        raise


def _ask_timeout_task(app: FastAPI) -> None:
    try:
        _ask_timeout_once(app)
    except Exception:
        log.exception("ask timeout scan failed")
        raise


def _breeding_poll_task(app: FastAPI) -> None:
    try:
        _breeding_poll_once(app)
    except Exception:
        log.exception("data breeding poll failed")
        raise


def _scheduler_guard_task(app: FastAPI) -> None:
    try:
        _check_scheduler_stall(app)
    except Exception:
        log.exception("scheduler stall check failed")
        raise


def _storage_sample_task(app: FastAPI) -> None:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        _sample_storage_once(app)
    except Exception:
        log.exception("storage sampling failed")
        raise


SCHEDULER_GUARD_INTERVAL_SECONDS = 30.0


def _check_scheduler_stall(app: FastAPI) -> None:
    with app.state.session_factory() as db:
        ops_notifications.check_scheduler_stall(db)


def _sample_storage_once(app: FastAPI) -> None:
    with app.state.session_factory() as db:
        created = storage_svc.collect_samples(db, app.state.settings)
        pruned = storage_svc.prune_samples(db, app.state.settings)
        storage_svc.check_disk_alerts(db, app.state.settings)  # 磁盘水位告警（采样顺带判定，失败不影响采样）
        if created or pruned:
            log.debug("storage samples created=%s pruned=%s", created, pruned)


NOTICE_WORKER_INTERVAL_SECONDS = 30.0
DAILY_DIGEST_HOUR = 9


def _dispatch_notification_webhooks(app: FastAPI) -> None:
    try:
        from app.services import notification_webhook

        sent = notification_webhook.dispatch_pending(session_factory=app.state.session_factory)
        if sent:
            log.info("dispatched %s user notification(s) to webhook", sent)
    except Exception:  # noqa: BLE001
        log.exception("notification webhook dispatch failed")


def _run_stop_fallbacks(app: FastAPI) -> None:
    try:
        from app.services import goals as goals_svc

        with app.state.session_factory() as db:
            sent = goals_svc.check_stop_fallbacks(db, app.state.settings)
            db.commit()
        if sent:
            log.info("sent %s stop fallback notice(s)", sent)
    except Exception:  # noqa: BLE001
        log.exception("stop fallback check failed")


def _fire_scheduled_messages(app: FastAPI) -> None:
    try:
        from app.services import scheduled_messages

        with app.state.session_factory() as db:
            fired = scheduled_messages.fire_due(db)
            db.commit()
        if fired:
            log.info("fired %s scheduled message(s)", fired)
    except Exception:  # noqa: BLE001
        log.exception("scheduled message dispatch failed")


def _run_daily_digest(app: FastAPI) -> None:
    try:
        from app.services import daily_digest

        stats = daily_digest.run_daily_maintenance(app.state.session_factory)
        log.info("daily maintenance: %s", stats)
    except Exception:  # noqa: BLE001
        log.exception("daily maintenance failed")


def _notice_worker_once(app: FastAPI) -> None:
    """每 30 秒处理一次通知外发、停止兜底、定时消息与每日维护。

    各步骤保持原有顺序并各自吞掉异常；前三项与调度是否启用无关（即使 ``sim_autostart`` 为
    False 也会执行），每日摘要在 ``sim_autostart`` 为 False 时跳过。
    """
    _dispatch_notification_webhooks(app)
    _run_stop_fallbacks(app)
    _fire_scheduled_messages(app)
    if not getattr(app.state.settings, "sim_autostart", False):
        # 研究调度未启用时不生成研究摘要（与 _scheduler_guard 的启用条件保持一致）
        return
    if to_local(utcnow()).hour < DAILY_DIGEST_HOUR:
        return
    _run_daily_digest(app)


def _storage_sampler_enabled(app: FastAPI) -> bool:
    """存储采样在测试环境与显式关闭时禁用（避免与对话写入争抢 SQLite 锁）。"""
    settings = getattr(app.state, "settings", None)
    if settings is not None and not getattr(settings, "storage_sampler_enabled", True):
        return False
    return not (os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("ORBIT_DISABLE_STORAGE_SAMPLER"))


def _daily_digest_enabled(app: FastAPI) -> bool:
    if not getattr(app.state.settings, "sim_autostart", False):
        # 研究调度未启用时不生成研究摘要（与 _scheduler_guard 的启用条件保持一致）
        return False
    return to_local(utcnow()).hour >= DAILY_DIGEST_HOUR


def _build_scheduler(settings: Settings) -> SchedulerRegistry:
    """按 Settings 组装调度任务表（create_app 时注册，lifespan 启动）。"""
    sim_enabled = lambda app: bool(getattr(app.state.settings, "sim_autostart", False))  # noqa: E731
    storage_interval = max(60.0, float(getattr(settings, "storage_sample_seconds", 900) or 900))
    registry = SchedulerRegistry()
    registry.register(ScheduledTask(
        name="tick",
        interval=max(0.05, float(settings.sim_tick_seconds)),
        run_once=_tick_with_notices,
        enabled=sim_enabled,
        on_error=ops_notifications.note_scheduler_error,
    ))
    registry.register(ScheduledTask(
        name="scheduler_guard",
        interval=SCHEDULER_GUARD_INTERVAL_SECONDS,
        run_once=_scheduler_guard_task,
        enabled=sim_enabled,
    ))
    registry.register(ScheduledTask(
        name="selfcheck",
        interval=SELFCHECK_POLL_INTERVAL_SECONDS,
        run_once=_selfcheck_task,
        enabled=sim_enabled,
    ))
    registry.register(ScheduledTask(
        name="ask_timeout",
        interval=ASK_TIMEOUT_POLL_INTERVAL_SECONDS,
        run_once=_ask_timeout_task,
        enabled=sim_enabled,
    ))
    registry.register(ScheduledTask(
        name="director_review",
        interval=DIRECTOR_REVIEW_POLL_INTERVAL_SECONDS,
        run_once=_director_review_task,
        enabled=_director_review_enabled,
    ))
    registry.register(ScheduledTask(
        name="breeding_poll",
        interval=BREEDING_POLL_INTERVAL_SECONDS,
        run_once=_breeding_poll_task,
        enabled=sim_enabled,
    ))
    registry.register(ScheduledTask(
        name="storage_sampler",
        interval=storage_interval,
        run_once=_storage_sample_task,
        enabled=_storage_sampler_enabled,
        initial_delay=5.0,  # 启动后先采一次，页面立刻有基线
    ))
    registry.register(ScheduledTask(
        name="notice_webhook",
        interval=NOTICE_WORKER_INTERVAL_SECONDS,
        run_once=_dispatch_notification_webhooks,
    ))
    registry.register(ScheduledTask(
        name="stop_fallback",
        interval=NOTICE_WORKER_INTERVAL_SECONDS,
        run_once=_run_stop_fallbacks,
    ))
    registry.register(ScheduledTask(
        name="scheduled_messages",
        interval=NOTICE_WORKER_INTERVAL_SECONDS,
        run_once=_fire_scheduled_messages,
    ))
    registry.register(ScheduledTask(
        name="daily_digest",
        interval=NOTICE_WORKER_INTERVAL_SECONDS,
        run_once=_run_daily_digest,
        enabled=_daily_digest_enabled,
        once_per_day=True,
    ))
    return registry


# /assets 下是 Vite 构建产物（文件名带内容哈希），可长缓存且 immutable；index.html 仍保持 no-cache（见下方 spa 路由）
ASSETS_CACHE_CONTROL = "public, max-age=31536000, immutable"


def _configure_thread_pool(tokens: int) -> int:
    """调大当前事件循环内 anyio 默认线程池的并发上限，返回生效值。

    FastAPI 的同步路由（run_in_threadpool）与 StaticFiles 的文件操作都跑在 anyio 默认线程池里，
    uvicorn 默认上限只有 40；Agent 对话 / 实验里大量 time.sleep 轮询占满线程池后，首页、静态资源与
    /healthz 也会跟着排队。anyio 4.x 的默认 limiter 按事件循环（RunVar）懒创建，因此必须在运行中的
    事件循环内（lifespan 启动阶段）设置，不能在导入期设置。tokens <= 0 时保持 anyio 默认值。
    """
    import anyio.to_thread

    limiter = anyio.to_thread.current_default_thread_limiter()
    if tokens > 0:
        limiter.total_tokens = int(tokens)
    return int(limiter.total_tokens)


class ImmutableStaticFiles(StaticFiles):
    """/assets 等带内容哈希的静态资源目录：为 200 与 304 响应注入长效缓存头，并声明 Vary: Accept-Encoding。

    Starlette 自带 StaticFiles 不接受 headers 参数、也不写 Cache-Control；覆写 file_response
    （常规文件 200 与 304 Not Modified 分支的共同出口）即可统一注入。

    Vary: Accept-Encoding 由外层 GZipMiddleware 自行追加（Starlette 1.x 对不小于阈值的可压缩响应，
    压缩与未压缩两个分支都会加，IdentityResponder 同样会加）；只有中间件不管的情况——304（无响应体）
    与小于阈值的文件——才由本类补上，避免重复追加。
    """

    def __init__(
        self,
        *args,
        gzip_middleware: bool = True,
        gzip_minimum_bytes: int = 1024,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        # 该挂载外层是否启用了 GZipMiddleware 及压缩阈值：由 create_app 按 settings 传入
        self.gzip_middleware = gzip_middleware
        self.gzip_minimum_bytes = gzip_minimum_bytes

    def file_response(self, full_path, stat_result, scope: Scope, status_code: int = 200) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        response.headers["Cache-Control"] = ASSETS_CACHE_CONTROL
        if self.gzip_middleware and (
            response.status_code == 304 or stat_result.st_size < self.gzip_minimum_bytes
        ):
            response.headers.add_vary_header("Accept-Encoding")
        return response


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

    scheduler_registry = _build_scheduler(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # 扩容 anyio 默认线程池（须在运行中的事件循环内设置，见 _configure_thread_pool）
        try:
            applied = _configure_thread_pool(settings.threadpool_tokens)
            _app.state.threadpool_tokens = applied
            log.info("anyio default thread pool size: %s", applied)
        except Exception:  # noqa: BLE001 扩容失败只影响并发上限，不能阻止服务启动
            log.exception("configure anyio thread pool failed")
        # 服务重启后续跑中断的对话轮次与只读子 Agent（后台线程执行，不阻塞启动）
        try:
            from app.services import chat_runtime, subagents

            subagents.resume_interrupted(app.state)
            chat_runtime.resume_interrupted(app.state)
        except Exception:  # noqa: BLE001 续跑失败不能阻止服务启动
            log.exception("resume interrupted chat turns failed")
        if settings.sim_autostart:
            ops_notifications.note_scheduler_start()
        # 统一调度：单循环按到期时间串行执行；``sim_autostart`` 关闭时 tick / guard / 扫描类任务
        # 由各自 enabled() 判定为禁用并跳过，notice_webhook / stop_fallback / scheduled_messages /
        # storage_sampler 照常运行
        runner = app.state.scheduler.start(app)
        app.state.scheduler_status = app.state.scheduler.status(app)
        try:
            yield
        finally:
            await app.state.scheduler.shutdown()
            app.state.scheduler_status = app.state.scheduler.status(app)
            # 调度循环若因意外异常提前退出，关闭时确保不留下未回收的 task
            if not runner.done():
                runner.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await runner
            # 调度停止后再关闭进程级共享的 LLM HTTP 连接池（keep-alive 复用），避免退出时残留连接
            try:
                from app.providers.llm import close_shared_http_clients

                close_shared_http_clients()
            except Exception:  # noqa: BLE001 清理失败不能阻止服务关闭
                log.exception("close shared llm http clients failed")

    app = FastAPI(title="Orbit API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.scheduler = scheduler_registry
    scheduler_registry.bind(app)
    app.state.scheduler_status = scheduler_registry.status()
    origins = [o.strip() for o in settings.cors_origins.split(",")] if settings.cors_origins else ["*"]
    if settings.gzip_enabled:
        # add_middleware 后添加的在外层：先加 GZipMiddleware、再加 CORSMiddleware，
        # 实际执行顺序为 CORS -> GZip -> 路由，304 与错误响应也会带 CORS 头。
        # 默认排除列表已含 text/event-stream：SSE 响应既不压缩也不追加 Vary: Accept-Encoding（逐帧原样透传）。
        app.add_middleware(
            GZipMiddleware,
            minimum_size=settings.gzip_minimum_bytes,
            compresslevel=settings.gzip_compress_level,
        )
    app.add_middleware(
        CORSMiddleware, allow_origins=origins, allow_credentials=False, allow_methods=["*"], allow_headers=["*"],
        expose_headers=["X-Access-Token"],
    )

    @app.middleware("http")
    async def _attach_renewed_token(request: Request, call_next):
        # 滑动续期令牌：get_current_user 检测到令牌剩余有效期不足一半时签发新令牌，
        # 暂存在 request.state.renewed_token；这里写入响应头供前端替换保存。
        response = await call_next(request)
        renewed = getattr(request.state, "renewed_token", None)
        if renewed:
            response.headers["X-Access-Token"] = renewed
        return response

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
            # 带内容哈希的构建产物：长缓存 + immutable（见 ImmutableStaticFiles）
            app.mount(
                "/assets",
                ImmutableStaticFiles(
                    directory=str(assets),
                    gzip_middleware=settings.gzip_enabled,
                    gzip_minimum_bytes=settings.gzip_minimum_bytes,
                ),
                name="assets",
            )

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
