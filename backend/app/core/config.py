from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="ORBIT_", extra="ignore")

    app_name: str = "Orbit"
    # 数据库连接串：默认 SQLite，便于本地开发与测试，测试与本地不强制依赖 PostgreSQL。
    # 生产环境建议 PostgreSQL（驱动 psycopg 3，与仓库根目录 docker-compose.postgres.yml 对齐）：
    #   ORBIT_DATABASE_URL=postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit
    # 也兼容 postgres://（Heroku 风格）与 postgresql://，make_engine 会统一改写为 psycopg 驱动。
    database_url: str = "sqlite:///./orbit.db"
    jwt_secret: str = "orbit-dev-secret-change-me-please-0123456789"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60 * 24
    # “记住登录”勾选时签发的长效令牌有效期（默认 30 天）；未勾选时使用 access_token_minutes
    remember_token_minutes: int = 60 * 24 * 30
    fernet_secret: str = "orbit-dev-fernet-secret-change-me-0123456789"
    sim_autostart: bool = True
    sim_tick_seconds: float = 1.0
    # 演示种子数据默认关闭；需要时通过 ORBIT_SEED_DEMO=true 或 .env 显式开启
    seed_demo: bool = False
    # 登录页演示身份快捷登录：只对白名单演示账号生效，且要求密码仍是 orbit123；
    # 与 seed_demo 解耦，开启后不会写入任何演示数据
    demo_login_enabled: bool = False
    cors_origins: str = "*"
    frontend_dist: str = ""
    # 响应 gzip 压缩（GZipMiddleware）：只压缩不小于 gzip_minimum_bytes 的可压缩类型响应
    # （text/*、JSON、JavaScript/CSS 等；SSE 事件流 text/event-stream、图片、视频、字体与已压缩归档不压缩）。
    # gzip_compress_level 为 1-9：默认 6（实测 750KB 级 JS 产物 6 与 9 体积几乎一致，6 快约 1/3）。
    # 桌面端安装包 (.exe/.blockmap) 是已压缩二进制，不按文本类型压缩。
    gzip_enabled: bool = True
    gzip_minimum_bytes: int = 1024
    gzip_compress_level: int = 6
    # anyio 默认线程池容量：同步路由与 run_in_threadpool / anyio.to_thread.run_sync 共用，uvicorn 默认只有 40；
    # Agent 调度与实验轮询里有大量 time.sleep 的同步调用，慢请求占满线程池会让静态资源与 /healthz 一起排队。
    # 应用启动（ASGI lifespan）时生效，<=0 表示保持 anyio 默认值。
    threadpool_tokens: int = 120
    # 桌面端版本策略（随 /api/v1/meta/build 下发）：桌面端启动/轮询时比对自身版本与内置界面构建
    # - latest_version：最新桌面端版本，高于客户端时提示可下载（不阻断）；
    #   配置 desktop_update_dir 时优先从其中 latest.yml 自动读取，无需手工维护
    # - min_version：最低兼容桌面端版本，低于此版本将弹窗要求升级（API 不兼容时使用）
    # - download_url：安装包下载地址（可为服务器上的静态文件，亦可留空只在服务端说明）
    desktop_latest_version: str = ""
    desktop_min_version: str = ""
    desktop_download_url: str = ""
    # 桌面端静默自动更新源（electron-updater generic provider）：
    # - update_url：显式更新源地址（目录下应有 latest.yml 与安装包）；为空时优先由 download_url 所在目录推导
    # - update_dir：服务器本地存放 latest.yml/安装包的目录；配置后由后端在 /desktop-updates/ 下只读托管，
    #   未显式配置 update_url 时自动推导为 <public_url>/desktop-updates/
    desktop_update_url: str = ""
    desktop_update_dir: str = ""
    llm_timeout_seconds: float = 45.0
    llm_max_retries: int = 1
    llm_retry_backoff_seconds: float = 0.5
    # 真实 Agent 角色调用：新建/修改项目对话、新建目标、协调者派发、执行者 Agent 回报
    llm_agents_enabled: bool = True
    # 协调者摘要后台预生成：对话接近压缩阈值时先写摘要，下一次自动压缩直接复用（不阻塞对话）
    compact_precompute: bool = True
    # 模型训练专家（研究总监）定期/手动复盘：调度开关、同一目标最小复盘间隔（秒）与默认复盘窗口（分钟）
    director_review_enabled: bool = True
    director_review_interval_seconds: int = 3600
    director_review_window_minutes: int = 60
    # 模拟线程里的模型调用（派发任务书、实验回报）超时上限，避免卡住调度
    llm_sim_timeout_seconds: float = 20.0
    # 网络搜索与网页抓取（对话 Agent 内置 web_search / intranet_search / web_fetch 工具）：
    # search_provider 可选 ""（关闭）/ "searxng" / "tavily" / "brave"；
    # SearXNG 需要 search_base_url（如 https://searx.example.com），Tavily / Brave 需要 search_api_key。
    search_provider: str = ""
    search_api_key: str = ""
    search_base_url: str = ""
    search_timeout_seconds: float = 15.0
    # web_fetch 默认禁止访问本机 / 内网 / 保留地址；仅测试或内网部署时显式开启
    # （用户在「个人 Agent 设置」里启用的内网站点走单独的白名单，不受此开关影响）
    web_fetch_allow_private: bool = False
    # 内网站点（intranet_search / 白名单 web_fetch）的请求超时（秒）
    intranet_fetch_timeout_seconds: float = 10.0
    # 实验工作目录的根目录：每个实验在 <workspace_dir>/p<项目>/g<目标>/exp-<序号>/ 下拥有独立工作目录
    workspace_dir: str = "./workspaces"
    # 可选 Webhook 外发：为空表示关闭；只外发严重度不低于 notify_webhook_min_severity 的用户通知
    notify_webhook_url: str = ""
    notify_webhook_min_severity: str = "critical"
    # 存储采样间隔（秒）：默认 15 分钟记录一次容量与占用，供历史趋势使用
    storage_sample_seconds: int = 900
    # 后台存储采样总开关：测试 / 只跑接口时不写采样（另受 PYTEST_CURRENT_TEST 与 ORBIT_DISABLE_STORAGE_SAMPLER 约束）
    storage_sampler_enabled: bool = True
    # 存储采样保留天数
    storage_sample_days: int = 30
    # SSH 远端训练环境（平台直连远端裸机）连接参数：默认值保持不启用远端时不产生任何影响
    ssh_connect_timeout_seconds: float = 8.0
    ssh_banner_timeout_seconds: float = 10.0
    ssh_auth_timeout_seconds: float = 12.0
    ssh_command_timeout_seconds: float = 20.0
    # 真实模式远端状态轮询间隔（秒）：<=0 表示每个 tick 都轮询
    ssh_poll_interval_seconds: float = 5.0
    # 远端实验派发后多久仍没有 pid / 日志 / 退出码，就判定为「未启动」（秒）
    remote_launch_timeout_seconds: float = 600.0
    # 实验完成后为协调者保留的总结窗口（秒）：窗口内不自动补位，协调者回合结束后提前解除
    dispatch_hold_seconds: float = 120.0
    # 停止实验后的兜底提醒（秒）：期间没有新派发且槽位/目标状态未变化时，提醒协调者总结并决定下一步
    stop_fallback_seconds: float = 600.0
    # 对话附件上传：单文件大小上限（字节，默认 10 MB）；存储根目录留空时使用 backend/uploads/
    upload_max_bytes: int = 10 * 1024 * 1024
    upload_dir: str = ""
    # 自进化闭环（RSI）P3：允许在其上创建 git worktree / 跑测试 / 留分支的仓库根目录；
    # 留空表示禁用自动补丁验证（不会执行任何 git 操作）
    evolution_repo_root: str = ""
    # 补丁验证时要跑的测试命令（在 worktree 内执行，如 "python -m pytest tests/test_quality.py -q"）；
    # 留空表示只做语法/应用检查、不跑测试
    evolution_test_command: str = ""
    # 说明：模型上下文窗口、压缩触发比例、压缩保留条数等均在各用户的“个人 Agent 设置”中配置
    # （见 AgentConfig），这里不再提供隐藏默认值。

    # 执行者 Agent 流式输出（reasoning/text）尾部重复检测命中后是否自动重试。
    # 思考内容重复多为模型瞬态故障，重试一轮通常能恢复；不应直接放弃整个实验准备。
    agent_stream_loop_retry_enabled: bool = True
    # 同一条 Agent 回合内自动重试的最大次数。超限后按原 LoopGuardStop 路径失败，error 会带上重试信息。
    agent_stream_loop_retry_max: int = 2


@lru_cache
def get_settings() -> Settings:
    return Settings()
