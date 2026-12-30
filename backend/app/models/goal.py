"""目标与协调者类模型：Goal / CoordinatorNotice / CoordinatorScheduledMessage / CoordinatorTodo / Hypothesis / HypothesisExperiment / GoalChatSession / GoalChatMessage / CoordinatorBypassThread / CoordinatorBypassMessage / GoalHistorySummary / ChatHistorySummary。"""

from sqlalchemy import JSON, Boolean, Column, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import relationship

from app.db.base import Base, utcnow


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
    # 目标持续优化：达到预设指标后仍继续派发优化（不进入「达标收尾」）；NULL/False 视为关闭
    continue_optimizing = Column(Boolean, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    project = relationship("Project")
    config_version = relationship(
        "ProjectConfigVersion",
        primaryjoin="foreign(Goal.config_version_id) == ProjectConfigVersion.id",
        uselist=False,
    )
    experiments = relationship("Experiment", back_populates="goal", order_by="Experiment.serial")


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
    # 用户消息附件（上传文件描述 [{id, filename, mime, size, url, kind}]，与主对话同格式）；旧数据为 NULL
    attachments = Column(JSON, nullable=True)
    # 本次回合实际送入模型的上下文信息（助手消息落库）：{tokens, limit, percent, messages, included_messages, ...}
    context = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime, nullable=True)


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
