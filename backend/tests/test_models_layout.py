"""模型包布局守护测试：app/models 按领域拆分子模块，__init__.py 只做显式 re-export。

只验证「重组前后对外契约不变」（名字可导入、表/映射齐全、每个模型只在唯一子模块定义、__all__ 一致），
不涉及任何表结构断言；表结构本身由迁移与其它测试覆盖。
"""

import importlib
import inspect

import app.models as models
from app.db.base import Base

SUBMODULES = ("identity", "project", "goal", "experiment", "chat", "observability")

# 每个子模块下的模型类（新增模型时请加到对应子模块并更新此表，再在 __init__.py 中导出）
EXPECTED = {
    "identity": [
        "Firm", "User", "AgentConfig", "PromptTemplate", "AuditLog", "SystemSetting", "OpsEvent", "TokenUsageRecord",
    ],
    "project": [
        "TrainingEnv", "Project", "ProjectConfigVersion", "ProjectStrategy", "ConversationDraft", "ProjectMessage",
        "DataBreedingTask", "DataBreedingRun", "MCPServer", "IntranetSite", "UploadedFile", "EvalSet", "Benchmark",
    ],
    "goal": [
        "Goal", "CoordinatorNotice", "CoordinatorScheduledMessage", "CoordinatorTodo", "Hypothesis",
        "HypothesisExperiment", "GoalChatSession", "GoalChatMessage", "CoordinatorBypassThread",
        "CoordinatorBypassMessage", "GoalHistorySummary", "ChatHistorySummary",
    ],
    "experiment": [
        "Experiment", "KnowledgeEntry", "Checkpoint", "AgentRun", "ExperimentAgentSession", "ExperimentAgentEvent",
    ],
    "chat": [
        "ProjectDirectorMessage", "ChatTurn", "ChatTurnEvent", "SubagentSession", "SubagentEvent", "UserNotification",
        "LLMRequestLog",
    ],
    "observability": [
        "StorageAccount", "StorageSample", "QualityEvent", "ImprovementProposal", "SelfImproveJob",
    ],
}

ALL_MODELS = [name for names in EXPECTED.values() for name in names]


def test_reexports_resolve_to_submodule_classes():
    for sub, names in EXPECTED.items():
        module = importlib.import_module(f"app.models.{sub}")
        for name in names:
            cls = getattr(models, name)
            assert cls is getattr(module, name), f"{name} 应从 app.models.{sub} re-export"
            assert issubclass(cls, Base)
            assert hasattr(cls, "__tablename__")


def test_every_model_lives_in_expected_submodule_and_tables_are_registered():
    tables = Base.metadata.tables
    for name in ALL_MODELS:
        cls = getattr(models, name)
        table = cls.__table__
        assert tables[table.name] is table
    # 每个子模块里定义的 Base 子类都应登记在 EXPECTED 中（防止新增模型漏导出）
    for sub in SUBMODULES:
        module = importlib.import_module(f"app.models.{sub}")
        defined = [n for n, obj in vars(module).items() if inspect.isclass(obj) and issubclass(obj, Base) and obj is not Base]
        assert sorted(defined) == sorted(EXPECTED[sub]), sub


def test_all_lists_every_model_and_legacy_base_names():
    assert sorted(models.__all__) == sorted([*ALL_MODELS, "Base", "utcnow"])
    for name in ("Base", "utcnow"):
        assert name in models.__all__
        assert hasattr(models, name)
    assert models.Base is Base


def test_models_namespace_has_no_unexpected_public_names():
    assert set(SUBMODULES) <= {n for n in vars(models) if not n.startswith("_")}
    exported = set(models.__all__)
    unexpected = [
        n for n, obj in vars(models).items()
        if not n.startswith("_") and n not in exported and n not in SUBMODULES
    ]
    assert unexpected == []
