"""对话轮次、项目专家消息、子 Agent 与通知/请求日志类模型：ProjectDirectorMessage / ChatTurn / ChatTurnEvent / SubagentSession / SubagentEvent / UserNotification / LLMRequestLog。"""

from sqlalchemy import JSON, Boolean, Column, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from app.db.base import Base, utcnow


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
    # 最近一次模型调用时子 Agent 实际使用的上下文结构（估算）：{tokens, limit, percent, parts, messages,
    # rounds, used_tokens, ...}；仅在子 Agent 回合内更新，旧库由 _add_missing_columns 自动补列
    context_info = Column(JSON, nullable=True)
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


class DirectorReview(Base):
    """模型训练专家（研究总监）对目标协调者的定期/手动复盘结果与发送记录。

    trigger：scheduled（定时）/ manual（手动）；status：running / done / failed。
    details 保存完整解析结果（summary / findings / suggestions / coordinator_message）。
    新表由 create_all 自动创建，不需要 alembic。
    """

    __tablename__ = "director_reviews"
    __table_args__ = (
        Index("ix_director_reviews_project_goal", "project_id", "goal_id"),
        Index("ix_director_reviews_goal_status", "goal_id", "status"),
    )
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, ForeignKey("firms.id"), nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    goal_id = Column(Integer, ForeignKey("goals.id"), nullable=True, index=True)
    trigger = Column(String(20), nullable=False, default="scheduled")  # scheduled | manual
    status = Column(String(20), nullable=False, default="running")  # running | done | failed
    window_minutes = Column(Integer, nullable=False, default=60)
    summary = Column(Text, nullable=False, default="")
    details = Column(JSON, nullable=True)
    coordinator_message = Column(Text, nullable=False, default="")
    sent = Column(Boolean, nullable=False, default=False)
    notice_id = Column(Integer, nullable=True)
    model = Column(String(160), nullable=False, default="")
    error = Column(Text, nullable=False, default="")
    # 关联的模型训练专家对话轮次（ChatTurn.id）：复盘以对话事件 + Agent 答复运行，轮次结束时回填结果
    # 仅可空列，旧库由 _add_missing_columns 自动补列
    turn_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime, nullable=True)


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
