"""项目与平台配置类模型：TrainingEnv / Project / ProjectConfigVersion / ProjectStrategy / ConversationDraft / ProjectMessage / DataBreedingTask / DataBreedingRun / MCPServer / IntranetSite / UploadedFile / EvalSet / Benchmark。"""

from sqlalchemy import JSON, Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from app.db.base import Base, utcnow


class TrainingEnv(Base):
    env_lock = Column(Text, nullable=True)  # 远端依赖快照（pip freeze / conda list）
    """SSH 远端训练环境：平台直连远端裸机的连接信息、远端工作根目录与参考训练工程目录。"""

    __tablename__ = "training_envs"
    id = Column(Integer, primary_key=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String(120), nullable=False)
    # 环境类型：training（训练）/ test（测试）/ breeding（繁衍）；历史数据为空按 training 处理
    kind = Column(String(20), nullable=True)
    host = Column(String(255), nullable=False)
    port = Column(Integer, nullable=False, default=22)
    username = Column(String(120), nullable=False)
    auth_type = Column(String(20), nullable=False, default="password")  # password | key
    password_enc = Column(Text, nullable=True)
    private_key_enc = Column(Text, nullable=True)
    passphrase_enc = Column(Text, nullable=True)
    host_key_fp = Column(String(255), nullable=True)  # SHA256 指纹，首次测试连接时记录，之后不匹配则拒绝
    remote_root = Column(String(500), nullable=False, default="/tmp/orbit")
    reference_dir = Column(String(500), nullable=False, default="")
    activate_cmd = Column(String(500), nullable=True)
    max_parallel = Column(Integer, nullable=True)  # 并发实验上限；None=不额外限制
    # 训练数据目录指纹校验每个目录的超时（秒）；None 回退 3 秒；旧库由 session.py 的 _add_missing_columns 自动补列
    manifest_timeout_seconds = Column(Float, nullable=True)
    # 实验工作目录模式：auto（优先 overlay，不可用时 copy）| overlay | worktree | copy；仅显式 worktree 才用 git worktree
    workspace_mode = Column(String(20), nullable=True)
    # copy 模式的白名单：相对参考工程目录的 glob；匹配的文件即使超过大小/类型限制也强制复制
    seed_allowlist = Column(JSON, nullable=True)
    note = Column(Text, nullable=True)
    last_status = Column(String(20), nullable=True)  # ok | error
    last_error = Column(Text, nullable=True)
    last_check_at = Column(DateTime, nullable=True)
    last_probe = Column(JSON, nullable=True)
    # 最近一次 overlay 依赖探测结果（workspace_mode=overlay/auto 时参考）
    # {status, detail, fuse_installed, fuse_path, fusermount3, is_root, sudo, sudo_nopass,
    #  package_manager, mount_ok, fallback_mount, checked_at}；仅可空列，旧库启动时自动补列
    overlay = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class Project(Base):
    __tablename__ = "projects"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, ForeignKey("firms.id"), nullable=False)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    # 绑定的 SSH 远端训练环境；非空表示项目进入「真实训练模式」（Wave 2 实现真实执行）
    env_id = Column(Integer, ForeignKey("training_envs.id"), nullable=True)
    # 单独绑定的测试环境（测试集所在机器）；为空表示测试环境与训练环境相同
    test_env_id = Column(Integer, ForeignKey("training_envs.id"), nullable=True)
    # 绑定的繁衍环境（TrainingEnv id 列表，按项目绑定顺序保存；独立于训练环境与测试环境）
    # 仅 nullable 无默认值，旧库启动时由 db/session.py 的 _add_missing_columns 自动补列
    breed_env_ids = Column(JSON, nullable=True)
    # 绑定的通用环境（TrainingEnv id 列表，kind=general，可多选，按项目绑定顺序保存）
    general_env_ids = Column(JSON, nullable=True)
    name = Column(String(200), nullable=False)
    domain = Column(Integer, nullable=False, default=0)  # 0 视觉, 1 声学, 2 通用（按任务自动匹配的指标模板）
    # 任务类型键：vision / acoustic / generic / wake_word / asr（为空时由 task/domain 推导）
    task_type = Column(String(40), nullable=True)
    share = Column(Boolean, default=False)
    info = Column(JSON, nullable=False, default=list)
    metric_keys = Column(JSON, nullable=False, default=lambda: [0, 1, 2])
    # 自定义指标名（3 项，与 metric_keys 下标对应）；为空时使用领域默认指标名
    metric_names = Column(JSON, nullable=True)
    base_metrics = Column(JSON, nullable=False, default=list)
    current_version_id = Column(Integer, nullable=True)
    # 数据繁衍配置（项目级）：{command, command_cwd, blacklist:{entries,paths}, quarantine_retention_days, timeout_seconds}
    # 仅定义 nullable 无默认值的列，旧库启动时由 db/session.py 的 _add_missing_columns 自动补列；读取时 None 按 {} 处理
    breeding_config = Column(JSON, nullable=True)
    # 最近一次训练契约校验结果：{ok, checked_at, env_id, env_name, test_env_id, test_env_name, checks:[{name,label,ok,detail}], error}
    # 仅保存最近一次结果，旧库启动时由 _add_missing_columns 自动补列
    contract = Column(JSON, nullable=True)
    # 项目级默认训练启动命令模板（可选）；支持 {seed}/{device}/{script}/{serial}/{config}/{gpu_count}/{gpu_ids}/{devices}/{cuda_visible_devices}
    run_command = Column(Text, nullable=True)
    # 模型训练专家定时复盘间隔（分钟）：0 表示关闭定时复盘；NULL 为旧数据，回退到系统设置 director_review_interval_seconds
    # 仅定义 nullable 无默认值的列，旧库启动时由 _add_missing_columns 自动补列
    director_review_interval_minutes = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    firm = relationship("Firm", back_populates="projects")
    owner = relationship("User")
    versions = relationship("ProjectConfigVersion", back_populates="project", cascade="all, delete-orphan")
    strategies = relationship("ProjectStrategy", back_populates="project", cascade="all, delete-orphan", order_by="ProjectStrategy.id")
    director_messages = relationship(
        "ProjectDirectorMessage",
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="ProjectDirectorMessage.id",
    )
    breeding_tasks = relationship(
        "DataBreedingTask",
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="DataBreedingTask.id",
    )


class ProjectConfigVersion(Base):
    dataset_manifest = Column(JSON, nullable=True)  # 数据目录指纹：经 SSH 在项目绑定的训练环境计算（相对路径/大小/内容哈希），用于复现
    __tablename__ = "project_config_versions"
    __table_args__ = (UniqueConstraint("project_id", "version", name="uq_project_version"),)
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    version = Column(Integer, nullable=False)
    info = Column(JSON, nullable=False)
    metric_keys = Column(JSON, nullable=False)
    base_metrics = Column(JSON, nullable=False)
    dataset = Column(JSON, nullable=False)  # {ver, rows}
    tests = Column(JSON, nullable=False)  # [[name, path, description]]（兼容旧数据 [name, path]）
    brief = Column(Text, default="")
    # 版本快照的指标名：目标按 config_version_id 读取，项目后续修改不影响旧目标
    metric_names = Column(JSON, nullable=True)
    # 版本快照的任务类型：与 metric_names 一起冻结目标指标定义；为空时运行时回退项目当前任务类型
    task_type = Column(String(40), nullable=True)
    created_at = Column(DateTime, default=utcnow)
    project = relationship("Project", back_populates="versions")


class ProjectStrategy(Base):
    __tablename__ = "project_strategies"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, ForeignKey("firms.id"), nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    # 目标级研究战略所属目标；所有拆分/读取均严格按 goal_id，NULL 历史行不参与任何逻辑
    goal_id = Column(Integer, ForeignKey("goals.id"), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    # 同一项目下按目标（project_id + goal_id）各自从 1 递增的版本号（成功/失败均占版本）
    version = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False, default="ok")  # ok | error
    provider = Column(String(160), nullable=False, default="")
    base_url = Column(String(500), nullable=False, default="")
    model = Column(String(160), nullable=False, default="")
    error = Column(Text, nullable=False, default="")
    result = Column(JSON, nullable=False, default=dict)
    prompt = Column(Text, nullable=False, default="")
    response = Column(Text, nullable=False, default="")
    latency_ms = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=utcnow)
    project = relationship("Project", back_populates="strategies")


class ConversationDraft(Base):
    __tablename__ = "conversation_drafts"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    project_id = Column(Integer, nullable=True)
    env_id = Column(Integer, ForeignKey("training_envs.id"), nullable=True)
    # 单独绑定的测试环境；为空表示测试环境与训练环境相同
    test_env_id = Column(Integer, ForeignKey("training_envs.id"), nullable=True)
    # 草稿阶段绑定的繁衍环境（TrainingEnv id 列表，按绑定顺序）；modify 草稿创建时复制项目当前值
    breed_env_ids = Column(JSON, nullable=True)
    # 草稿阶段绑定的通用环境（TrainingEnv id 列表，kind=general，按绑定顺序）；modify 草稿创建时复制项目当前值
    general_env_ids = Column(JSON, nullable=True)
    # 最近一次草稿训练契约校验结果（结构同 Project.contract）
    contract = Column(JSON, nullable=True)
    # 由「让 Agent 自动修复契约」入口创建时记录的初始修复指令（后端首轮对话自动执行，前端用于展示「契约修复」）
    contract_fix_prompt = Column(Text, nullable=True)
    # 待消费的初始指令（契约修复 / 初始消息）在 draft.messages 中的 0 基下标；None 表示无待消费指令（未创建或已消费）
    contract_fix_upto = Column(Integer, nullable=True)
    kind = Column(String(20), nullable=False, default="new")  # new | modify
    values = Column(JSON, nullable=False, default=list)
    rows = Column(JSON, nullable=False, default=list)
    tests = Column(JSON, nullable=False, default=list)
    messages = Column(JSON, nullable=False, default=list)
    test_changed = Column(Boolean, default=False)
    ds_changed = Column(Boolean, default=False)
    index = Column(Integer, default=0)
    status = Column(String(20), default="draft")
    # 对话历史自动压缩：较早消息的摘要，以及摘要覆盖到的消息条数（messages[0:summary_upto]）
    context_summary = Column(Text, nullable=True)
    summary_upto = Column(Integer, nullable=True)
    # Agent 通过 Question Tool 提出的待回答提问（{id, tool_call_id, question, options}）
    pending_question = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class ProjectMessage(Base):
    __tablename__ = "project_messages"
    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    user_id = Column(Integer, nullable=True)
    role = Column(String(20), nullable=False)  # user | assistant
    content = Column(Text, nullable=False)
    prompt_snapshot = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow)


class DataBreedingTask(Base):
    """数据繁衍任务：在项目绑定的远端训练环境上执行项目配置的繁衍命令，成功后自动登记为新训练数据源。

    一次任务可选择多个繁衍环境，每个环境对应一条 ``DataBreedingRun`` 子执行（各自独立工作/输出目录）；
    任务上的 env_id/work_dir/output_dir 等旧列保留为第一条 run 的值以兼容旧数据，核心状态以 runs 为准。
    """

    __tablename__ = "data_breeding_tasks"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    config_version_id = Column(Integer, nullable=True)  # 启动时的项目配置版本
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)  # 发起人（启动任务的项目 owner / 协调者所属用户）
    env_id = Column(Integer, nullable=True)  # 第一条 run 的 TrainingEnv id（兼容旧字段）
    env_ids = Column(JSON, nullable=True)  # 本次任务选中的繁衍环境 id 列表（保持提交顺序）
    name = Column(String(200), nullable=False, default="")
    status = Column(String(20), nullable=False, default="pending")  # pending | running | succeeded | partial | failed | cancelled
    source_path = Column(String(600), nullable=False, default="")
    source_row = Column(JSON, nullable=True)  # 若源目录匹配当前数据版本的训练数据源，记录该行快照
    category = Column(String(100), nullable=False, default="音频")
    weight = Column(Float, nullable=False, default=1.0)
    params = Column(JSON, nullable=False, default=dict)  # 传给繁衍工具的额外参数（写入 config.json）
    work_dir = Column(String(600), nullable=True)
    output_dir = Column(String(600), nullable=True)
    quarantine_dir = Column(String(600), nullable=True)
    remote_pid = Column(Integer, nullable=True)
    exit_code = Column(Integer, nullable=True)
    summary = Column(JSON, nullable=True)
    error = Column(Text, nullable=False, default="")
    log_tail = Column(Text, nullable=False, default="")
    is_registered = Column(Boolean, nullable=False, default=False)
    dataset_version = Column(Integer, nullable=True)  # 登记后生成/对应的项目数据版本号 D{n}
    registered_at = Column(DateTime, nullable=True)
    quarantine_pruned_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    project = relationship("Project", back_populates="breeding_tasks")
    runs = relationship(
        "DataBreedingRun",
        back_populates="task",
        cascade="all, delete-orphan",
        order_by="DataBreedingRun.id",
    )


class DataBreedingRun(Base):
    """一次繁衍任务在某一台繁衍环境上的子执行（独立工作目录 / 输出目录 / 隔离目录）。"""

    __tablename__ = "data_breeding_runs"
    id = Column(Integer, primary_key=True)
    task_id = Column(Integer, ForeignKey("data_breeding_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(Integer, nullable=False)
    env_id = Column(Integer, nullable=True)  # 执行该子任务的 TrainingEnv id
    status = Column(String(20), nullable=False, default="pending")  # pending | running | succeeded | failed | cancelled
    work_dir = Column(String(600), nullable=True)
    output_dir = Column(String(600), nullable=True)
    quarantine_dir = Column(String(600), nullable=True)
    remote_pid = Column(Integer, nullable=True)
    exit_code = Column(Integer, nullable=True)
    summary = Column(JSON, nullable=True)
    error = Column(Text, nullable=False, default="")
    log_tail = Column(Text, nullable=False, default="")
    is_registered = Column(Boolean, nullable=False, default=False)
    dataset_version = Column(Integer, nullable=True)
    registered_at = Column(DateTime, nullable=True)
    quarantine_pruned_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    task = relationship("DataBreedingTask", back_populates="runs")


class MCPServer(Base):
    """用户配置的 MCP 服务器（transport: http = Streamable HTTP，sse = 旧版 HTTP+SSE，stdio = 本地进程）。

    headers_enc 存 Fernet 加密后的 JSON 数组 ``[{"name": ..., "value": ...}]``，只存密文；
    任何 DTO / 日志都不返回或记录 header 值，只返回 header_names。新表由 create_all 自动创建。
    stdio：command 为启动命令，args 为字符串数组（JSON），env_enc 存加密后的环境变量
    ``[{"name": ..., "value": ...}]``（DTO 只返回 env_names）；此时 url 存空字符串。
    command / args / env_enc 为后加的可空列，旧库由 db/session.py 的 _add_missing_columns 自动补列。
    """

    __tablename__ = "mcp_servers"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    transport = Column(String(20), nullable=False, default="http")
    url = Column(String(1000), nullable=False)
    headers_enc = Column(Text, nullable=True)
    command = Column(String(1000), nullable=True)
    args = Column(JSON, nullable=True)
    env_enc = Column(Text, nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    timeout_seconds = Column(Float, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    # mcp.py DTO 需要 updated_at；旧库由 db/session.py 的 _add_missing_columns 补列
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class IntranetSite(Base):
    """用户配置的内网站点（内网网页 / Wiki 搜索与抓取，有的站点需要鉴权、有的不需要）。

    - kind：``mediawiki``（MediaWiki API 搜索）| ``web``（内网网页搜索页 / SearXNG 形态）；
    - auth_type：``none`` | ``header`` | ``cookie`` | ``basic``；
    - headers_enc 存 Fernet 加密后的 JSON 数组 ``[{"name": ..., "value": ...}]``，只存密文：
      header / cookie 存请求头（如 Authorization / X-Api-Key / Cookie），basic 存 ``user`` + ``password``（或 Authorization），
      任何 DTO 只返回 header_names / auth_summary，日志与工具结果不出现凭据值；
    - 新表由 create_all 自动创建（旧库启动时同样 create_all 建新表）。
    """

    __tablename__ = "intranet_sites"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    base_url = Column(String(1000), nullable=False)
    kind = Column(String(30), nullable=False, default="web")
    auth_type = Column(String(20), nullable=False, default="none")
    headers_enc = Column(Text, nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class UploadedFile(Base):
    """对话附件上传记录（图片 / 纯文本）。文件本体存 ``backend/uploads/<firm_id>/<uuid><ext>``。

    ``path`` 是相对存储根目录的路径，不对外暴露；接口返回的 url 为 ``/api/v1/uploads/{id}``，
    下载需登录且仅上传者或同 firm 用户可见。新表由 create_all 自动创建。
    """

    __tablename__ = "uploaded_files"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    filename = Column(String(255), nullable=False, default="")
    mime = Column(String(120), nullable=False, default="")
    size = Column(Integer, nullable=False, default=0)
    path = Column(String(500), nullable=False, default="")
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class EvalSet(Base):
    """评测集：一组可复用的评测用例（输入 / 期望输出 / 备注），按用户隔离。

    items 为 [{input, expected, note}]；旧数据/空值按 [] 处理。
    """

    __tablename__ = "eval_sets"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=False, default="")
    kind = Column(String(30), nullable=False, default="custom")  # custom | qa | classification | generation | regression
    items = Column(JSON, nullable=False, default=list)
    tags = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class Benchmark(Base):
    """基准：评测集上的指标基线与目标值（如 accuracy ≥ 0.9）。"""

    __tablename__ = "benchmarks"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    eval_set_id = Column(Integer, ForeignKey("eval_sets.id"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=False, default="")
    metric = Column(String(100), nullable=False, default="accuracy")
    baseline_value = Column(Float, nullable=True)
    target_value = Column(Float, nullable=True)
    higher_is_better = Column(Boolean, nullable=False, default=True)
    notes = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
