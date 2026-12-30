"""实验与执行者 Agent 类模型：Experiment / KnowledgeEntry / Checkpoint / AgentRun / ExperimentAgentSession / ExperimentAgentEvent。"""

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
    # 报告完成时刻固化：仅收口时写入的易变字段（知识库条目内容 / checkpoint 清单 / 历史实验统计等），
    # 旧实验为空时报告按当前数据重建并在报告中标注，不回退崩溃
    report_frozen = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    finished_at = Column(DateTime, nullable=True)
    goal = relationship("Goal", back_populates="experiments")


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
    # 计划版本号（仅 kind="plan" 且 status="ok" 的记录有意义）：目标内成功写入的第几版计划，从 1 开始递增；
    # 旧库启动时由 db/session.py 补列并按 id 顺序回填
    plan_version = Column(Integer, nullable=True)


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
