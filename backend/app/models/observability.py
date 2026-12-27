"""存储观测、质量信号与自进化类模型：StorageAccount / StorageSample / QualityEvent / ImprovementProposal / SelfImproveJob。"""

from sqlalchemy import JSON, Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, String, Text

from app.db.base import Base, utcnow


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
