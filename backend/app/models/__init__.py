"""ORM 模型聚合导出：各领域子模块 re-export 到这里，保持 ``from app.models import X`` 的旧用法。

原单文件（约 1260 行、51 个模型类）按领域拆分为：identity / project / goal / experiment / chat /
observability。表定义逐字搬迁、未做任何 schema 改动；新模型请加到对应子模块，并在下方显式导出。

导出集合：51 个模型类 + 原本即可导入的 ``Base`` / ``utcnow``（SQLAlchemy 类型与 ``relationship`` /
``text`` 仅是子模块内部依赖，不再作为 ``app.models`` 的附带属性）。
"""

from app.db.base import Base, utcnow

from .chat import (
    ChatTurn,
    ChatTurnEvent,
    DirectorReview,
    LLMRequestLog,
    ProjectDirectorMessage,
    SubagentEvent,
    SubagentSession,
    UserNotification,
)
from .experiment import (
    AgentRun,
    Checkpoint,
    Experiment,
    ExperimentAgentEvent,
    ExperimentAgentSession,
    KnowledgeEntry,
)
from .goal import (
    ChatHistorySummary,
    CoordinatorBypassMessage,
    CoordinatorBypassThread,
    CoordinatorNotice,
    CoordinatorScheduledMessage,
    CoordinatorTodo,
    Goal,
    GoalChatMessage,
    GoalChatSession,
    GoalHistorySummary,
    Hypothesis,
    HypothesisExperiment,
)
from .identity import (
    AgentConfig,
    AuditLog,
    Firm,
    OpsEvent,
    PromptTemplate,
    SystemSetting,
    TokenUsageRecord,
    User,
)
from .observability import (
    ImprovementProposal,
    QualityEvent,
    SelfImproveJob,
    StorageAccount,
    StorageSample,
)
from .project import (
    Benchmark,
    ConversationDraft,
    DataBreedingRun,
    DataBreedingTask,
    EvalSet,
    IntranetSite,
    MCPServer,
    Project,
    ProjectConfigVersion,
    ProjectMessage,
    ProjectStrategy,
    TrainingEnv,
    UploadedFile,
)

__all__ = [
    "Firm",
    "User",
    "AgentConfig",
    "PromptTemplate",
    "AuditLog",
    "SystemSetting",
    "OpsEvent",
    "TokenUsageRecord",
    "TrainingEnv",
    "Project",
    "ProjectConfigVersion",
    "ProjectStrategy",
    "ConversationDraft",
    "ProjectMessage",
    "DataBreedingTask",
    "DataBreedingRun",
    "MCPServer",
    "IntranetSite",
    "UploadedFile",
    "EvalSet",
    "Benchmark",
    "Goal",
    "CoordinatorNotice",
    "CoordinatorScheduledMessage",
    "CoordinatorTodo",
    "Hypothesis",
    "HypothesisExperiment",
    "GoalChatSession",
    "GoalChatMessage",
    "CoordinatorBypassThread",
    "CoordinatorBypassMessage",
    "GoalHistorySummary",
    "ChatHistorySummary",
    "Experiment",
    "KnowledgeEntry",
    "Checkpoint",
    "AgentRun",
    "ExperimentAgentSession",
    "ExperimentAgentEvent",
    "ProjectDirectorMessage",
    "ChatTurn",
    "ChatTurnEvent",
    "DirectorReview",
    "SubagentSession",
    "SubagentEvent",
    "UserNotification",
    "LLMRequestLog",
    "StorageAccount",
    "StorageSample",
    "QualityEvent",
    "ImprovementProposal",
    "SelfImproveJob",
    # 兼容旧命名空间：Base / utcnow 原本即可从 app.models 导入
    "Base",
    "utcnow",
]
