from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import relationship

from app.db.base import Base, utcnow


class Firm(Base):
    __tablename__ = "firms"
    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    created_at = Column(DateTime, default=utcnow)
    users = relationship("User", back_populates="firm")
    projects = relationship("Project", back_populates="firm")


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, ForeignKey("firms.id"), nullable=True)
    name = Column(String(80), nullable=False)
    email = Column(String(160), unique=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(30), nullable=False, default="member")  # platform_admin | firm_admin | member
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=utcnow)
    firm = relationship("Firm", back_populates="users")
    agent_config = relationship("AgentConfig", uselist=False, back_populates="user", cascade="all, delete-orphan")
    prompt_templates = relationship("PromptTemplate", back_populates="user", cascade="all, delete-orphan")


class AgentConfig(Base):
    __tablename__ = "agent_configs"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True, nullable=False)
    base_url = Column(String(500), nullable=False)
    model = Column(String(160), nullable=False)
    # 摘要/压缩专用模型（可空）：为空时沿用主模型 model；同一端点与 API Key
    compact_model = Column(String(200), nullable=True)
    # 备用模型（逗号分隔，可空）：主模型 429/5xx 等重试耗尽后按顺序降级；同一端点与 API Key
    fallback_models = Column(String(600), nullable=True)
    # 多模型路由：single=统一主模型；by_role=按 Agent 角色选择模型；cost_first=候选池中选综合单价最低
    routing_mode = Column(String(20), nullable=True)
    # 按 Agent 角色配置的模型名：{role: model}（可空）
    role_models = Column(JSON, nullable=True)
    api_key_enc = Column(Text, nullable=False)
    system_prompt = Column(Text, nullable=False)
    # 模型上下文窗口（tokens，由用户在配置界面填写，不用隐藏默认值）与调用参数
    context_tokens = Column(Integer, nullable=True)
    compact_ratio = Column(Float, nullable=True)
    compact_keep_messages = Column(Integer, nullable=True)
    temperature = Column(Float, nullable=True)
    max_output_tokens = Column(Integer, nullable=True)
    timeout_seconds = Column(Float, nullable=True)
    # 后台调度线程（派发任务书、实验回报等）的模型调用超时；NULL 时回退平台默认 20 秒
    sim_timeout_seconds = Column(Float, nullable=True)
    max_retries = Column(Integer, nullable=True)
    # 深度思考开关（enable_thinking）：None=模型默认，True=开启，False=关闭
    enable_thinking = Column(Boolean, nullable=True)
    # 训练工程目录（只读参考）：Agent 只读探索用户自己的训练目录，派发实验时作为实验工作目录的初始代码来源
    workspace_root = Column(String(500), nullable=True)
    # 工具调用轮次上限：0 或 NULL 表示不限制
    max_tool_rounds = Column(Integer, nullable=True)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    user = relationship("User", back_populates="agent_config")


class PromptTemplate(Base):
    __tablename__ = "prompt_templates"
    __table_args__ = (UniqueConstraint("user_id", "role", name="uq_prompt_user_role"),)
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    role = Column(Integer, nullable=False)  # 0 new, 1 modify, 2 dispatch, 3 coordinator
    content = Column(Text, nullable=False)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    user = relationship("User", back_populates="prompt_templates")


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
    # 最近一次草稿训练契约校验结果（结构同 Project.contract）
    contract = Column(JSON, nullable=True)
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


class Goal(Base):
    repeats = Column(Integer, nullable=True)  # 同一改动的重复次数（1..5），用于中位数/波动判定
    __tablename__ = "goals"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    config_version_id = Column(Integer, nullable=True)
    version = Column(Integer, default=1)
    name = Column(String(200), nullable=False)
    target = Column(JSON, nullable=False, default=lambda: [None, None, None])
    # 按测试集设定的目标条件（规范化列表，见 metric_schema）；为空表示仅按 target 指标达标
    conditions = Column(JSON, nullable=True)
    n = Column(Integer, nullable=False, default=4)
    slots = Column(JSON, nullable=True)  # ["GPU 0", ...]
    # 每个实验占用的 GPU 数（1 表示单卡/现有行为；>1 时需按组原子占用多张不同 GPU）
    gpus_per_experiment = Column(Integer, nullable=True)
    # 执行方式：platform=平台托管（默认，训练结束后平台轮询自动评估收口）；
    # executor=执行者 Agent 监督（训练期间会话保持，训练/评估由执行者 Agent 接管，平台保留轮询与兜底收口）
    execution_mode = Column(String(20), nullable=True)
    tests = Column(JSON, nullable=False, default=list)
    dataset = Column(JSON, nullable=False, default=dict)
    state = Column(String(30), nullable=False, default="待开始")
    best = Column(JSON, nullable=False, default=list)
    top = Column(Integer, nullable=False, default=0)  # serial of best parent
    serial = Column(Integer, nullable=False, default=0)
    log = Column(JSON, nullable=False, default=list)
    guide = Column(Text, default="")
    held = Column(JSON, nullable=False, default=list)
    from_goal_id = Column(Integer, nullable=True)
    archived_at = Column(DateTime, nullable=True)
    # 实验完成后的「协调者总结窗口」截止时间：窗口内调度器不自动补位，等协调者先归纳经验
    dispatch_hold_until = Column(DateTime, nullable=True)
    # 停止实验兜底：截止时间，以及停止时的快照（实验序号 / 可用槽位 / 在途数 / 冻结槽位 / 目标状态）
    stop_fallback_until = Column(DateTime, nullable=True)
    stop_fallback_state = Column(JSON, nullable=True)
    # 最近一次「用户主动停止协调者」的原因：供下一轮协调者判断是否需要重新派活
    last_stop_code = Column(String(40), nullable=True)
    last_stop_label = Column(String(80), nullable=True)
    last_stop_note = Column(Text, nullable=True)
    last_stop_at = Column(DateTime, nullable=True)
    # 协调者调用 ask_user 后的待回答问题（{id, questions, purpose, created_at, status}）；用户回答或发新消息后清空
    pending_question = Column(JSON, nullable=True)
    # 最近一次结束（回答/过期/被替代/终态/超时）的提问快照：{id, questions, purpose, created_at, status, expired_reason, expired_at}
    last_expired_question = Column(JSON, nullable=True)
    # 协调者 30 分钟自动自检开关，NULL 视为开启
    selfcheck_enabled = Column(Boolean, nullable=True)
    # 协调者提问（ask_user）超时自动继续的分钟数；NULL 视为默认 10，0 表示关闭
    ask_timeout_minutes = Column(Integer, nullable=True)
    # 协调者子 Agent 并发上限（1–10），NULL 表示默认 3
    subagent_max_parallel = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    project = relationship("Project")
    config_version = relationship(
        "ProjectConfigVersion",
        primaryjoin="foreign(Goal.config_version_id) == ProjectConfigVersion.id",
        uselist=False,
    )
    experiments = relationship("Experiment", back_populates="goal", order_by="Experiment.serial")


class Experiment(Base):
    idea = Column(JSON, nullable=True)  # 派发时的实验方向/改动，重复组复用
    repeat_index = Column(Integer, nullable=True)  # 组内第几次重复（0 起）
    group_serial = Column(Integer, nullable=True)  # 同组首个实验的序号，用于聚合判定
    __tablename__ = "experiments"
    __table_args__ = (
        UniqueConstraint("goal_id", "serial", name="uq_goal_serial"),
        # 目标列表 / 概览按状态聚合实验计数（goal_summary）；大目标上万条实验时避免扫描整表
        Index("ix_experiments_goal_state", "goal_id", "state"),
    )
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False)
    goal_id = Column(Integer, ForeignKey("goals.id"), nullable=False)
    serial = Column(Integer, nullable=False)
    kind = Column(Integer, nullable=False)
    parent = Column(Integer, nullable=False, default=0)
    refs_list = Column(JSON, nullable=False, default=list)
    slot = Column(Integer, nullable=False)
    device = Column(String(30), nullable=False, default="CPU")
    # 多 GPU 实验占用槽位组：如 [1, 2]；旧数据为空时按 [slot] 处理
    slot_indices = Column(JSON, nullable=True)
    # 多 GPU 实验设备组：如 ["GPU 0", "GPU 1"]；旧数据为空时按 [device] 处理
    devices = Column(JSON, nullable=True)
    # 实验级 GPU 数请求（缺省/旧数据按设备组或 1 处理；不能超过目标 gpus_per_experiment）
    gpu_count = Column(Integer, nullable=True)
    dataset = Column(JSON, nullable=False, default=dict)
    tests = Column(JSON, nullable=False, default=list)
    prompt_snapshot = Column(Text, nullable=False, default="")
    warm = Column(Boolean, default=False)
    state = Column(String(20), nullable=False, default="running")  # running | completed | interrupted
    t = Column(Integer, nullable=False, default=0)
    length = Column(Integer, nullable=False, default=30)
    metrics = Column(JSON, nullable=True)
    # 按测试集的实测指标：{测试集名: {指标键: 数值}}（唤醒 / 识别项目及带 test 字段的真实训练）
    test_metrics = Column(JSON, nullable=True)
    prev = Column(JSON, nullable=True)
    result = Column(String(30), nullable=True)
    note = Column(Text, default="")
    # 该实验独立的工作目录（平台创建；执行者 Agent 只在此目录内修改代码/配置）与 Agent 改动摘要
    workspace = Column(String(500), nullable=True)
    workspace_note = Column(Text, nullable=True)
    # 创建实验工作目录时的实际模式（overlay|worktree|copy|local）与复制统计
    workspace_stats = Column(JSON, nullable=True)
    # 派发中间态：preparing=Agent 正在准备工作区（尚未真正启动）| submitted=远端已提交 | sim=模拟已开始推进
    # None 表示历史数据。服务重启时据此判断实验是「继续」「未启动」还是「无法跟踪」。
    launch_state = Column(String(20), nullable=True)
    # 派发时快照的执行方式（platform | executor），创建后不受目标后续调整影响
    execution_mode = Column(String(20), nullable=True)
    # SSH 远端训练（Wave 1 仅占位列，Wave 2 真实执行时写入）
    env_id = Column(Integer, nullable=True)
    remote_dir = Column(String(500), nullable=True)
    remote_pid = Column(Integer, nullable=True)
    remote_status = Column(String(20), nullable=True)
    remote_exit = Column(Integer, nullable=True)
    remote_started_at = Column(DateTime, nullable=True)
    remote_finished_at = Column(DateTime, nullable=True)
    remote_command = Column(Text, nullable=True)
    remote_log = Column(Text, nullable=True)
    remote_log_bytes = Column(Integer, nullable=True)
    remote_metrics = Column(JSON, nullable=True)
    remote_check_at = Column(DateTime, nullable=True)
    logs = Column(JSON, nullable=False, default=list)
    # 假设账本二期：派发/关联时快照所验证的假设（hypotheses.id；可空，旧库由 _add_missing_columns 补列）
    hypothesis_id = Column(Integer, ForeignKey("hypotheses.id"), nullable=True, index=True)
    # {"hypothesis_id", "code", "statement", "predicted": {...}|null}：派发时的假设快照，后续修订假设不影响已派发实验
    hypothesis_snapshot = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime, nullable=True)
    goal = relationship("Goal", back_populates="experiments")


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


class CoordinatorNotice(Base):
    __tablename__ = "coordinator_notices"
    id = Column(Integer, primary_key=True)
    goal_id = Column(Integer, nullable=False, index=True)
    firm_id = Column(Integer, nullable=False)
    text = Column(Text, nullable=False)
    state = Column(String(30), default="排队中", index=True)
    created_at = Column(DateTime, default=utcnow)


class CoordinatorScheduledMessage(Base):
    """协调者给自己设的定时提醒：到点由平台在本目标协调者对话里投递一条消息。

    state：待触发 -> 已触发；「仅记录」表示目标已结束，只留痕、不触发回合。
    新表由 create_all 自动创建，不需要 alembic。
    """

    __tablename__ = "coordinator_scheduled_messages"
    id = Column(Integer, primary_key=True)
    goal_id = Column(Integer, nullable=False, index=True)
    firm_id = Column(Integer, nullable=False)
    message = Column(Text, nullable=False)
    due_at = Column(DateTime, nullable=False, index=True)
    state = Column(String(20), default="待触发", index=True)
    created_at = Column(DateTime, default=utcnow)
    fired_at = Column(DateTime, nullable=True)
    notice_id = Column(Integer, nullable=True)


class CoordinatorTodo(Base):
    """协调者维护的目标级待办清单（跨会话/跨平台事件共享，同一份清单）。

    status：pending（待办）| done（已完成）| cancelled（已取消）。
    sort_id 按目标内加入顺序递增，用于稳定排序。
    新表由 create_all 自动创建，不需要 alembic。
    """

    __tablename__ = "coordinator_todos"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False)
    goal_id = Column(Integer, ForeignKey("goals.id"), nullable=False, index=True)
    user_id = Column(Integer, nullable=False)
    content = Column(Text, nullable=False)
    status = Column(String(20), nullable=False, default="pending", index=True)
    sort_id = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class Hypothesis(Base):
    """目标级研究假设账本：协调者登记假设、挂实验、下结论；用户可人工裁断。

    status：open（待验证）| testing（验证中）| supported（证实）| refuted（证伪）|
    inconclusive（不确定）| dropped（放弃）。code 在目标内唯一（H1、H2…）。
    predicted：可选的量化预期 {"metric", "op"(".>="|"<="|">"|"<"), "target"(number), "test_set"}。
    新表由 create_all 自动创建（旧库启动时补建），不需要 alembic。
    """

    __tablename__ = "hypotheses"
    __table_args__ = (
        UniqueConstraint("goal_id", "code", name="uq_hypothesis_goal_code"),
        Index("ix_hypotheses_goal_status", "goal_id", "status"),
    )
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False)
    goal_id = Column(Integer, ForeignKey("goals.id"), nullable=False)
    code = Column(String(16), nullable=False)
    statement = Column(Text, nullable=False)
    rationale = Column(Text, nullable=False, default="")
    predicted = Column(JSON, nullable=True)
    status = Column(String(20), nullable=False, default="open")
    conclusion = Column(Text, nullable=False, default="")
    concluded_by = Column(String(60), nullable=False, default="")
    concluded_at = Column(DateTime, nullable=True)
    created_by = Column(String(60), nullable=False, default="")
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class HypothesisExperiment(Base):
    """假设与实验的关联：relation 为 tests（验证）/ control（对照）/ ablation（消融）。

    同一条假设与同一实验只保留一条关联（关系以本表为准）；二期起 Experiment 上另存派发时的
    hypothesis_id 与 hypothesis_snapshot 快照，自动判定结果写在本表的 verdict / verdict_note /
    verdict_at / verdict_metrics 列。
    """

    __tablename__ = "hypothesis_experiments"
    __table_args__ = (
        UniqueConstraint("hypothesis_id", "experiment_id", name="uq_hypothesis_experiment"),
    )
    id = Column(Integer, primary_key=True)
    hypothesis_id = Column(Integer, ForeignKey("hypotheses.id"), nullable=False, index=True)
    experiment_id = Column(Integer, ForeignKey("experiments.id"), nullable=False, index=True)
    relation = Column(String(20), nullable=False, default="tests")  # tests | control | ablation
    # 假设账本二期：自动判定结果（可空，旧库由 _add_missing_columns 补列）
    # verdict：predicted_met | predicted_not_met | inconclusive | null（未判定）；control 实验不判
    verdict = Column(String(30), nullable=True)
    verdict_note = Column(Text, nullable=False, default="")  # 一句话说明（预测 / 实测 / 对照 / 证据）
    verdict_at = Column(DateTime, nullable=True)
    # {predicted_metric, predicted_op, predicted_target, test_set, actual, control_actual, delta, repeats, verdict}
    verdict_metrics = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=utcnow)


class GoalChatSession(Base):
    """目标协调者对话的多会话：同一目标下可同时开多个会话，各自独立消息历史、摘要与后台回合。

    is_default=True 的默认会话每个目标至多一个（惰性创建，标题「主会话」）；
    平台事件（CoordinatorNotice）只投递到默认会话。旧数据（GoalChatMessage.session_id 为 NULL）归入默认会话。
    """

    __tablename__ = "goal_chat_sessions"
    __table_args__ = (
        # 每个目标至多一个默认会话（SQLite / PostgreSQL 部分唯一索引）
        Index(
            "uq_goal_chat_sessions_default", "goal_id", unique=True,
            sqlite_where=text("is_default = TRUE"), postgresql_where=text("is_default = TRUE"),
        ),
    )
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, ForeignKey("firms.id"), nullable=False)
    goal_id = Column(Integer, ForeignKey("goals.id"), nullable=False, index=True)
    title = Column(String(120), nullable=False, default="")
    is_default = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class GoalChatMessage(Base):
    """用户与目标协调者的对话记录（按目标+会话保存，可随时询问最新进展）。"""

    __tablename__ = "goal_chat_messages"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False)
    goal_id = Column(Integer, ForeignKey("goals.id"), nullable=False)
    # 所属会话（goal_chat_sessions.id）；NULL 为旧数据，归入默认会话
    session_id = Column(Integer, ForeignKey("goal_chat_sessions.id"), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    role = Column(String(20), nullable=False)  # user | assistant
    content = Column(Text, nullable=False, default="")
    reasoning = Column(Text, nullable=False, default="")  # 助手回复对应的思考过程
    tools = Column(JSON, nullable=False, default=list)  # 本轮使用的工具摘要 [{name, ok, summary}]
    segments = Column(JSON, nullable=True)  # 有序片段：reasoning / text / tool，按真实发生顺序
    # 用户消息处理状态：queued（排队中）/ running（本轮执行中）/ sent（已送入模型）；空字符串为历史数据
    status = Column(String(20), nullable=False, default="")
    # 用户消息附件（上传文件描述 [{id, filename, mime, kind, url}]）；旧数据为 NULL
    attachments = Column(JSON, nullable=True)
    # 关联的对话轮次（ChatTurn.id）；助手消息用于按轮次查询 LLM 请求日志
    turn_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=utcnow)


class CoordinatorBypassThread(Base):
    """协调者旁路提问会话：锚定主对话某条消息，以截至该条（含）的主对话快照作为只读上下文。

    与主对话完全隔离：不写入 goal_chat_messages / chat_turns / agent_runs，
    不进入主对话上下文统计、压缩、导出、续跑与后续主对话请求。
    """

    __tablename__ = "coordinator_bypass_threads"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, ForeignKey("firms.id"), nullable=False)
    goal_id = Column(Integer, ForeignKey("goals.id"), nullable=False, index=True)
    session_id = Column(Integer, ForeignKey("goal_chat_sessions.id"), nullable=False, index=True)
    anchor_message_id = Column(Integer, ForeignKey("goal_chat_messages.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    # 创建时固化的锚点前缀快照 [{id, role, content, created_at}]，后续旁路轮次复用同一快照
    prefix_snapshot = Column(JSON, nullable=False, default=list)
    anchor_preview = Column(String(300), nullable=False, default="")
    anchor_role = Column(String(20), nullable=False, default="")
    anchor_created_at = Column(DateTime, nullable=True)
    context_message_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class CoordinatorBypassMessage(Base):
    """旁路提问会话内的消息（独立于主对话，仅旁路自身使用）。"""

    __tablename__ = "coordinator_bypass_messages"
    id = Column(Integer, primary_key=True)
    thread_id = Column(Integer, ForeignKey("coordinator_bypass_threads.id"), nullable=False, index=True)
    role = Column(String(20), nullable=False)  # user | assistant
    content = Column(Text, nullable=False, default="")
    reasoning = Column(Text, nullable=False, default="")
    segments = Column(JSON, nullable=True)
    # user: queued | running | sent | cancelled；assistant: done | stopped | error
    status = Column(String(20), nullable=False, default="")
    error = Column(Text, nullable=False, default="")
    context_tokens = Column(Integer, nullable=True)
    context_truncated = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime, nullable=True)


class ProjectDirectorMessage(Base):
    """用户与项目级模型训练专家的对话记录（按项目保存，上下文为项目全部目标与最新战略）。"""

    __tablename__ = "project_director_messages"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, ForeignKey("firms.id"), nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    role = Column(String(20), nullable=False)  # user | assistant
    content = Column(Text, nullable=False, default="")
    reasoning = Column(Text, nullable=False, default="")  # 助手回复对应的思考过程
    tools = Column(JSON, nullable=False, default=list)  # 本轮使用的工具摘要 [{name, ok, summary, ...}]
    segments = Column(JSON, nullable=True)  # 有序片段：reasoning / text / tool，按真实发生顺序
    # 用户消息处理状态：queued（排队中）/ running（本轮执行中）/ sent（已送入模型）；空字符串为历史数据
    status = Column(String(20), nullable=False, default="")
    # 用户消息附件（上传文件描述 [{id, filename, mime, kind, url}]）；旧数据为 NULL
    attachments = Column(JSON, nullable=True)
    # 关联的对话轮次（ChatTurn.id）；助手消息用于按轮次查询 LLM 请求日志
    turn_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    project = relationship("Project", back_populates="director_messages")


class KnowledgeEntry(Base):
    __tablename__ = "knowledge_entries"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False)
    goal_id = Column(Integer, ForeignKey("goals.id"), nullable=False)
    experiment_id = Column(Integer, ForeignKey("experiments.id"), nullable=False)
    code = Column(String(40), nullable=False)
    kind = Column(String(40), nullable=False)
    content = Column(Text, nullable=False)
    credibility = Column(String(60), nullable=False, default="中（单次实验，待复验）")
    created_at = Column(DateTime, default=utcnow)


class GoalHistorySummary(Base):
    """目标全部已完成实验的全量经验总结缓存（按历史与知识库指纹失效重算）。"""

    __tablename__ = "goal_history_summaries"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False)
    goal_id = Column(Integer, ForeignKey("goals.id"), unique=True, nullable=False)
    fingerprint = Column(String(64), nullable=False, default="")
    up_to_serial = Column(Integer, nullable=False, default=0)
    experiment_count = Column(Integer, nullable=False, default=0)
    knowledge_count = Column(Integer, nullable=False, default=0)
    content = Column(Text, nullable=False, default="")
    method = Column(String(20), nullable=False, default="rule")  # model | rule
    model = Column(String(160), nullable=False, default="")
    error = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class ChatHistorySummary(Base):
    """协调者 / 项目模型训练专家对话的滚动摘要持久化（按维度只保留一份，记录折叠边界）。

    scope_type：coordinator（scope_id=goal_id）| director（scope_id=project_id）；
    covered_id：摘要已覆盖到的最后一条消息 id（消息被删除/重置导致边界失效时自动重算）。
    """

    __tablename__ = "chat_history_summaries"
    __table_args__ = (
        UniqueConstraint("scope_type", "scope_id", name="uq_chat_history_summary_scope"),
    )
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False, default=0)
    scope_type = Column(String(20), nullable=False)
    scope_id = Column(Integer, nullable=False)
    covered_id = Column(Integer, nullable=True)
    # 边界消息（id + 角色 + 内容）的哈希：消息被删除/重置导致 id 复用时可识别边界失效
    covered_hash = Column(String(64), nullable=True)
    summary = Column(Text, nullable=False, default="")
    model = Column(String(160), nullable=False, default="")
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class Checkpoint(Base):
    __tablename__ = "checkpoints"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False)
    experiment_id = Column(Integer, ForeignKey("experiments.id"), nullable=False)
    path = Column(String(500), nullable=False)
    size_mb = Column(Float, nullable=False, default=0.0)
    protected = Column(Boolean, default=True)
    # 训练中按 epoch 或 step 产出的 checkpoint 评估结果：指标由平台在训练期间计算
    epoch = Column(Integer, nullable=True)
    step = Column(Integer, nullable=True)
    loss = Column(Float, nullable=True)
    metrics = Column(JSON, nullable=True)
    role = Column(String(20), nullable=True)  # metric_best | loss_best | other
    evaluated_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow)


class StorageAccount(Base):
    __tablename__ = "storage_accounts"
    firm_id = Column(Integer, primary_key=True)
    used_gb = Column(Float, nullable=False, default=0.0)
    auto = Column(Boolean, default=False)
    locked = Column(Boolean, default=False)
    events = Column(JSON, nullable=False, default=list)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class StorageSample(Base):
    """存储采样：每 15 分钟记录一次各运行环境的容量与占用，用于历史趋势。"""

    __tablename__ = "storage_samples"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False, index=True)
    env_id = Column(Integer, nullable=False, default=0)  # 0 = 本地（模拟）
    capacity_gb = Column(Float, nullable=True)
    used_gb = Column(Float, nullable=True)
    free_gb = Column(Float, nullable=True)
    orbit_used_gb = Column(Float, nullable=True)
    protected_gb = Column(Float, nullable=False, default=0.0)
    reclaimable_gb = Column(Float, nullable=True)
    sampled_at = Column(DateTime, nullable=False, default=utcnow, index=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=True)
    user_id = Column(Integer, nullable=True)
    action = Column(String(80), nullable=False)
    detail = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=utcnow)


class OpsEvent(Base):
    """运维平台审计事件：记录平台在后台执行的关键动作（战略、派发、实验、评估、繁衍、系统）。"""

    __tablename__ = "ops_events"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=True, index=True)
    project_id = Column(Integer, nullable=True, index=True)
    goal_id = Column(Integer, nullable=True, index=True)
    category = Column(String(40), nullable=False, default="system", index=True)  # strategy | dispatch | experiment | evaluation | breeding | system
    action = Column(String(80), nullable=False, default="")
    actor = Column(String(40), nullable=False, default="system")  # system | scheduler | coordinator | model_expert | user
    status = Column(String(20), nullable=False, default="ok")  # ok | error | info
    summary = Column(Text, nullable=False, default="")
    detail = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=utcnow, index=True)


class AgentRun(Base):
    __tablename__ = "agent_runs"
    # 报告按 (goal_id, kind) + result.serial 精确取数；旧库由 db/session.py 启动时补建同名索引
    __table_args__ = (Index("ix_agent_runs_goal_kind_id", "goal_id", "kind", "id"),)
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False)
    goal_id = Column(Integer, ForeignKey("goals.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    kind = Column(String(20), nullable=False, default="plan")  # plan | dispatch | workspace | experiment
    provider = Column(String(160), nullable=False, default="")
    base_url = Column(String(500), nullable=False, default="")
    model = Column(String(160), nullable=False, default="")
    status = Column(String(20), nullable=False, default="ok")  # ok | error
    prompt = Column(Text, nullable=False, default="")
    response = Column(Text, nullable=False, default="")
    result = Column(JSON, nullable=False, default=dict)
    error = Column(Text, nullable=False, default="")
    latency_ms = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=utcnow)


class ExperimentAgentSession(Base):
    """执行者 Agent 的一次执行会话（每个实验一条），用于实时展示执行过程与上下文占用。"""

    __tablename__ = "experiment_agent_sessions"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False)
    goal_id = Column(Integer, ForeignKey("goals.id"), nullable=False)
    experiment_id = Column(Integer, ForeignKey("experiments.id"), unique=True, nullable=False)
    status = Column(String(20), nullable=False, default="running")  # running | done | error
    model = Column(String(160), nullable=False, default="")
    context = Column(JSON, nullable=False, default=dict)
    summary = Column(Text, nullable=False, default="")
    error = Column(Text, nullable=False, default="")
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    # 可观测性：本次运行实际使用的 system prompt、首轮用户消息、工具清单、模型参数与运行环境
    system_prompt = Column(Text, nullable=True)
    user_prompt = Column(Text, nullable=True)
    tools = Column(JSON, nullable=True)
    params = Column(JSON, nullable=True)
    runtime = Column(JSON, nullable=True)


class ExperimentAgentEvent(Base):
    """执行者 Agent 执行过程中的事件流（seq 从 1 递增；独立短事务写入，前端轮询实时可见）。"""

    __tablename__ = "experiment_agent_events"
    __table_args__ = (UniqueConstraint("experiment_id", "seq", name="uq_exp_agent_event_seq"),)
    id = Column(Integer, primary_key=True)
    experiment_id = Column(Integer, ForeignKey("experiments.id"), nullable=False)
    seq = Column(Integer, nullable=False)
    type = Column(String(20), nullable=False)  # user | assistant | tool_call | tool_result | compaction | error | status
    data = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=utcnow)


class ChatTurn(Base):
    """一轮对话（草稿 / 目标协调者 / 项目模型训练专家）的持久化状态。

    生成在后台线程执行；用户消息在轮次开始时立即落库，思考/正文/工具事件按 seq 追加到
    ``ChatTurnEvent``。服务重启时 running 轮次统一改为 interrupted，再由启动流程续跑。
    """

    __tablename__ = "chat_turns"
    __table_args__ = (
        Index("ix_chat_turns_target", "kind", "target_id", "id"),
        Index("ix_chat_turns_status", "status"),
    )
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=False)
    kind = Column(String(20), nullable=False)  # draft | coordinator | director
    target_id = Column(Integer, nullable=False)  # 草稿 id / 目标 id / 项目 id
    # 协调者多会话：所属会话（goal_chat_sessions.id）；NULL 为旧数据，归入默认会话
    session_id = Column(Integer, nullable=True, index=True)
    user_id = Column(Integer, nullable=True)
    status = Column(String(20), nullable=False, default="running")  # running | done | error | stopped | interrupted
    user_text = Column(Text, nullable=False, default="")
    user_message_id = Column(Integer, nullable=True)
    error = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=utcnow)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    last_seq = Column(Integer, nullable=False, default=0)


class ChatTurnEvent(Base):
    """对话轮次事件日志：seq 从 1 递增，独立短事务写入，重启后按 seq 重放。"""

    __tablename__ = "chat_turn_events"
    __table_args__ = (
        UniqueConstraint("turn_id", "seq", name="uq_chat_turn_event_seq"),
        Index("ix_chat_turn_events_turn", "turn_id", "seq"),
    )
    id = Column(Integer, primary_key=True)
    turn_id = Column(Integer, ForeignKey("chat_turns.id"), nullable=False)
    seq = Column(Integer, nullable=False)
    type = Column(String(30), nullable=False)
    data = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=utcnow)


class SubagentSession(Base):
    """协调者派出的研究子 Agent 会话（默认只读；可由协调者授权可写）。"""

    __tablename__ = "subagent_sessions"
    __table_args__ = (
        Index("ix_subagent_sessions_goal_status", "goal_id", "status"),
        Index("ix_subagent_sessions_goal_id", "goal_id", "id"),
    )
    id = Column(Integer, primary_key=True)
    goal_id = Column(Integer, ForeignKey("goals.id"), nullable=False)
    project_id = Column(Integer, nullable=True)
    user_id = Column(Integer, nullable=True)
    title = Column(String(200), nullable=False, default="")
    objective = Column(Text, nullable=False, default="")
    mode = Column(String(20), nullable=False, default="wait")  # wait | background
    # 是否由协调者授权可写（True 时允许 write_file / edit_file / run_bash 修改训练环境允许范围内的文件）
    writable = Column(Boolean, nullable=False, default=False)
    # running | interrupted | done | failed | stopped
    status = Column(String(20), nullable=False, default="running")
    summary = Column(Text, nullable=False, default="")
    error = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=utcnow)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class SubagentEvent(Base):
    """子 Agent 执行事件流：seq 从 1 递增，独立短事务写入，前端按 after_seq 增量轮询。"""

    __tablename__ = "subagent_events"
    __table_args__ = (
        UniqueConstraint("session_id", "seq", name="uq_subagent_event_seq"),
        Index("ix_subagent_events_session", "session_id", "seq"),
    )
    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("subagent_sessions.id"), nullable=False)
    seq = Column(Integer, nullable=False)
    type = Column(String(30), nullable=False)  # user | reasoning | text | tool_call | tool_result | status | error
    data = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=utcnow)


class UserNotification(Base):
    """面向用户的站内通知收件箱（与目标级 CoordinatorNotice 分离）。

    业务侧在状态变更的同一事务里通过 app.services.user_notifications.emit 写入；
    新表由 create_all 自动创建，不给旧表加非空无默认列。
    """

    __tablename__ = "user_notifications"
    __table_args__ = (
        Index("ix_user_notifications_user_state_created", "user_id", "state", "created_at"),
    )
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, ForeignKey("firms.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    kind = Column(String(32), nullable=False, default="")          # dispatch_failed / experiment_failed / question / restart_resumed ...
    severity = Column(String(16), nullable=False, default="info")  # info / warning / critical
    title = Column(String(200), nullable=False, default="")
    body = Column(Text, nullable=False, default="")
    target_type = Column(String(16), nullable=False, default="system")  # project / goal / experiment / chat / system
    target_id = Column(Integer, nullable=True)
    link_path = Column(String(300), nullable=False, default="")     # 前端可直接 router.push 的站内路径
    dedupe_key = Column(String(200), nullable=False, default="")    # 同类事件去重
    state = Column(String(16), nullable=False, default="unread")    # unread / read / dismissed
    created_at = Column(DateTime, default=utcnow, index=True)
    read_at = Column(DateTime, nullable=True)


class LLMRequestLog(Base):
    """显式 LLM 请求日志（协调者对话等），记录每次 HTTP 尝试的请求体、响应与耗时。

    scope_type：coordinator（scope_id=goal_id）等；kind：chat 等。
    prompt_segments 记录本次提示词各部分的来源说明（每段含 key/label/source/message_index/text/empty/note）。
    新表由 create_all 自动创建。
    """

    __tablename__ = "llm_request_logs"
    __table_args__ = (
        Index("ix_llm_request_logs_scope", "scope_type", "scope_id", "message_id"),
        Index("ix_llm_request_logs_turn", "turn_id"),
    )
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=True)
    scope_type = Column(String(30), nullable=False)
    scope_id = Column(Integer, nullable=False)
    kind = Column(String(30), nullable=False, default="chat")
    message_id = Column(Integer, nullable=True)
    turn_id = Column(Integer, nullable=True)
    round_no = Column(Integer, nullable=False, default=1)
    attempt_no = Column(Integer, nullable=False, default=1)
    status = Column(String(20), nullable=False, default="running")
    model = Column(String(120), nullable=False, default="")
    provider = Column(String(60), nullable=False, default="")
    base_url = Column(String(300), nullable=False, default="")
    request_url = Column(String(500), nullable=False, default="")
    request_headers = Column(JSON, nullable=True)
    request_body = Column(JSON, nullable=True)
    prompt_segments = Column(JSON, nullable=True)
    response_body = Column(JSON, nullable=True)
    error = Column(Text, nullable=False, default="")
    duration_ms = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)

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


class SystemSetting(Base):
    """平台级系统设置（运维「系统设置 / 搜索配置」界面写入；运行时优先于环境变量 Settings）。

    key 为主键（如 ``search.provider`` / ``search.base_url`` / ``search.api_key`` /
    ``search.timeout_seconds`` / ``web_fetch.allow_private``，见 web_search.SYSTEM_SETTING_KEYS）；
    value_enc 为整条 JSON 值的 Fernet 密文（含 api_key 等敏感值，库里不存明文）；
    任何 DTO / 日志 / 审计都不返回或记录明文。没有对应行的键回退环境变量。新表由 create_all 自动建。
    """

    __tablename__ = "system_settings"
    key = Column(String(100), primary_key=True)
    value_enc = Column(Text, nullable=False)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    updated_by = Column(Integer, ForeignKey("users.id"), nullable=True)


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


class QualityEvent(Base):
    """平台质量信号事件：用户纠偏（编辑重发、停止）、回合失败等反馈，供质量观测与自进化闭环使用。

    由 create_all 自动创建；旧库无需手工迁移。
    """

    __tablename__ = "quality_events"
    __table_args__ = (
        Index("ix_quality_events_firm_created", "firm_id", "created_at"),
        Index("ix_quality_events_kind_created", "kind", "created_at"),
    )
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=True, index=True)
    user_id = Column(Integer, nullable=True)
    kind = Column(String(40), nullable=False, default="", index=True)
    goal_id = Column(Integer, nullable=True)
    project_id = Column(Integer, nullable=True)
    target_type = Column(String(20), nullable=False, default="")
    target_id = Column(Integer, nullable=True)
    detail = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=utcnow, index=True)


class ImprovementProposal(Base):
    """自进化提案（RSI P1/P2）：提示词优化、工具/工作流候选、代码补丁等。新表由 create_all 自动创建。"""

    __tablename__ = "improvement_proposals"
    __table_args__ = (
        Index("ix_improvement_proposals_firm_created", "firm_id", "created_at"),
        Index("ix_improvement_proposals_layer_status", "layer", "status"),
    )
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=True, index=True)
    user_id = Column(Integer, nullable=True)
    layer = Column(String(20), nullable=False, default="prompt")  # prompt | tool | workflow | code
    target = Column(String(200), nullable=False, default="")
    title = Column(String(200), nullable=False, default="")
    hypothesis = Column(Text, nullable=False, default="")
    patch = Column(Text, nullable=False, default="")
    evidence = Column(JSON, nullable=False, default=dict)
    eval = Column(JSON, nullable=False, default=dict)
    status = Column(String(20), nullable=False, default="draft")  # draft | accepted | rejected | applied
    source = Column(String(30), nullable=False, default="signal")  # heuristic | llm | signal
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)


class SelfImproveJob(Base):
    """自进化补丁验证任务（RSI P3）：在隔离 worktree 中应用补丁、跑测试、留分支待人工合并。"""

    __tablename__ = "self_improve_jobs"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=True, index=True)
    user_id = Column(Integer, nullable=True)
    proposal_id = Column(Integer, ForeignKey("improvement_proposals.id"), nullable=False, index=True)
    status = Column(String(20), nullable=False, default="pending")  # pending | passed | failed | error
    branch = Column(String(200), nullable=False, default="")
    worktree = Column(String(500), nullable=False, default="")
    commit_sha = Column(String(60), nullable=False, default="")
    test_output = Column(Text, nullable=False, default="")
    error = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime, nullable=True)


class TokenUsageRecord(Base):
    """LLM token 用量账本：每次模型请求（成功或部分成功）一行的标准化用量记录。

    维度：firm_id/user_id（谁）、scope_type/scope_id（哪条链路 / 哪个目标或项目）、
    kind（chat / compaction / plan / dispatch / workspace / report 等用途）、
    model/provider/base_url（哪个模型）、tool_name（触发的工具，可空）、message_id/turn_id（回溯）。
    数值：prompt/completion/reasoning/total tokens + estimated 标志（上游缺失时本地估算）。
    成本：input_cost/output_cost/total_cost 按定价表计算（USD），pricing_version 记录定价快照。
    新表由 create_all 自动创建，不需要 alembic。
    """

    __tablename__ = "token_usage_records"
    __table_args__ = (
        Index("ix_token_usage_dims", "firm_id", "user_id", "scope_type", "model"),
        Index("ix_token_usage_created", "created_at"),
        Index("ix_token_usage_scope", "scope_type", "scope_id"),
    )
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=True, index=True)
    user_id = Column(Integer, nullable=True, index=True)
    # 链路与用途：scope_type ∈ coordinator/director/draft/experiment_agent/subagent/notice 等
    scope_type = Column(String(30), nullable=False)
    scope_id = Column(Integer, nullable=True)
    kind = Column(String(30), nullable=False, default="chat")
    goal_id = Column(Integer, nullable=True, index=True)
    project_id = Column(Integer, nullable=True, index=True)
    model = Column(String(160), nullable=False, default="")
    provider = Column(String(60), nullable=False, default="")
    base_url = Column(String(300), nullable=False, default="")
    tool_name = Column(String(120), nullable=True)
    message_id = Column(Integer, nullable=True)
    turn_id = Column(Integer, nullable=True)
    attempt_no = Column(Integer, nullable=False, default=1)
    status = Column(String(20), nullable=False, default="success")
    prompt_tokens = Column(Integer, nullable=False, default=0)
    completion_tokens = Column(Integer, nullable=False, default=0)
    reasoning_tokens = Column(Integer, nullable=False, default=0)
    total_tokens = Column(Integer, nullable=False, default=0)
    estimated = Column(Integer, nullable=False, default=0)  # 0 = 上游准确值, 1 = 本地估算
    input_cost = Column(Float, nullable=False, default=0.0)   # USD
    output_cost = Column(Float, nullable=False, default=0.0)  # USD
    total_cost = Column(Float, nullable=False, default=0.0)   # USD
    pricing_version = Column(String(40), nullable=False, default="")
    duration_ms = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=utcnow, index=True)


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
