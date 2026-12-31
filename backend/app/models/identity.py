"""身份与账号、审计、平台级设置与用量账本类模型：Firm / User / AgentConfig / PromptTemplate / AuditLog / SystemSetting / OpsEvent / TokenUsageRecord。"""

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
    # 登录令牌版本：写入 JWT 的 ver 声明；修改/重置密码或停用账号时递增，使旧令牌立即失效
    token_version = Column(Integer, nullable=False, default=0)
    # 首次登录强制改密：管理员创建用户（默认/指定密码）或重置密码后置 True；
    # 用户下次登录须先改密，改密成功后清零并递增 token_version
    must_change_password = Column(Boolean, nullable=False, default=False)
    # 登录失败锁定：连续失败次数与锁定截止时间（UTC）；成功登录或锁定过期后清零
    failed_login_count = Column(Integer, nullable=False, default=0)
    locked_until = Column(DateTime, nullable=True)
    last_login_at = Column(DateTime, nullable=True)
    # 忘记密码自助重置：管理员生成的一次性重置码（存哈希）与过期时间；用后即清
    password_reset_code_hash = Column(String(255), nullable=True)
    password_reset_expires_at = Column(DateTime, nullable=True)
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
    # 按 Agent 角色配置的模型名：{role: model}（可空；旧配置兼容字段）
    role_models = Column(JSON, nullable=True)
    # 多平台多模型配置：平台列表（含加密 API Key）及各平台下的模型（model_providers）
    model_providers = Column(JSON, nullable=True)
    # 多模型用途与路由：default_model_id / compact_model_id / fallback_model_ids / routes（model_routing）
    model_routing = Column(JSON, nullable=True)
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


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True)
    firm_id = Column(Integer, nullable=True)
    user_id = Column(Integer, nullable=True)
    action = Column(String(80), nullable=False)
    detail = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=utcnow)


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
