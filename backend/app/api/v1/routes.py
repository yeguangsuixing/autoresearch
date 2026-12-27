"""API v1 路由聚合入口。

各领域端点已拆分到 ``app/api/v1/routers/*.py``：本模块只负责组合各子 router（保持原有注册顺序），
并 re-export 拆分前的模块级辅助函数与请求模型，保证 ``from app.api.v1.routes import ...`` 兼容。
新增端点请直接放到对应领域模块。
"""

from fastapi import APIRouter

from .routers import (
    admin,
    auth,
    breeding,
    coordinator,
    director,
    drafts,
    eval_sets,
    events,
    experiments,
    goal_insights,
    goals,
    intranet,
    mcp,
    me_agent,
    notifications,
    ops,
    projects,
    quality,
    storage,
    strategy,
    subagents,
    system,
    training_envs,
    uploads,
    wiki,
)
from .routers._common import _draft_env as _draft_env
from .routers._common import _draft_response as _draft_response
from .routers._common import _draft_test_env as _draft_test_env
from .routers._common import _mcp_merge_secret_items as _mcp_merge_secret_items
from .routers._common import _resolve_attachments as _resolve_attachments
from .routers._common import _stop_info as _stop_info
from .routers._models import MCPHeaderBody as MCPHeaderBody
from .routers._models import MessageBody as MessageBody
from .routers._models import RowsBody as RowsBody
from .routers._models import StopBody as StopBody
from .routers._models import TestBody as TestBody
from .routers.admin import AdminUserPatchBody as AdminUserPatchBody
from .routers.admin import FirmBody as FirmBody
from .routers.admin import ResetPasswordBody as ResetPasswordBody
from .routers.admin import UserBody as UserBody
from .routers.auth import ChangePasswordBody as ChangePasswordBody
from .routers.auth import LoginBody as LoginBody
from .routers.auth import _user_dto as _user_dto
from .routers.breeding import BreedingConfigBody as BreedingConfigBody
from .routers.breeding import BreedingTaskBody as BreedingTaskBody
from .routers.coordinator import BypassMessageBody as BypassMessageBody
from .routers.coordinator import BypassThreadBody as BypassThreadBody
from .routers.coordinator import SessionBody as SessionBody
from .routers.coordinator import SessionTitleBody as SessionTitleBody
from .routers.drafts import ConfirmBody as ConfirmBody
from .routers.drafts import DraftCreateBody as DraftCreateBody
from .routers.drafts import StreamMessageBody as StreamMessageBody
from .routers.drafts import _get_draft as _get_draft
from .routers.eval_sets import BenchmarkBody as BenchmarkBody
from .routers.eval_sets import EvalSetBody as EvalSetBody
from .routers.experiments import ExperimentAgentMessageBody as ExperimentAgentMessageBody
from .routers.experiments import _get_exp as _get_exp
from .routers.goal_insights import HypothesisConcludeBody as HypothesisConcludeBody
from .routers.goals import AskTimeoutBody as AskTimeoutBody
from .routers.goals import ConcurrencyBody as ConcurrencyBody
from .routers.goals import ExecutionModeBody as ExecutionModeBody
from .routers.goals import FreezeSlotBody as FreezeSlotBody
from .routers.goals import GoalBody as GoalBody
from .routers.goals import GoalUpdateBody as GoalUpdateBody
from .routers.goals import GpusPerExperimentBody as GpusPerExperimentBody
from .routers.goals import InterventionBody as InterventionBody
from .routers.goals import SelfcheckBody as SelfcheckBody
from .routers.goals import _fresh_goal_detail as _fresh_goal_detail
from .routers.goals import _goal_create_response as _goal_create_response
from .routers.intranet import IntranetSiteBody as IntranetSiteBody
from .routers.intranet import IntranetSiteProbeBody as IntranetSiteProbeBody
from .routers.intranet import IntranetSiteUpdateBody as IntranetSiteUpdateBody
from .routers.intranet import _intranet_headers as _intranet_headers
from .routers.intranet import _intranet_site_get_or_404 as _intranet_site_get_or_404
from .routers.mcp import MCPProbeBody as MCPProbeBody
from .routers.mcp import MCPServerBody as MCPServerBody
from .routers.mcp import MCPServerUpdateBody as MCPServerUpdateBody
from .routers.mcp import _mcp_env as _mcp_env
from .routers.mcp import _mcp_get_or_404 as _mcp_get_or_404
from .routers.mcp import _mcp_headers as _mcp_headers
from .routers.me_agent import AGENT_OPTION_RANGES as AGENT_OPTION_RANGES
from .routers.me_agent import AgentConfigBody as AgentConfigBody
from .routers.me_agent import AgentTestBody as AgentTestBody
from .routers.me_agent import PreviewBody as PreviewBody
from .routers.me_agent import PromptsBody as PromptsBody
from .routers.notifications import NotificationsReadBody as NotificationsReadBody
from .routers.ops import SearchConfigTestBody as SearchConfigTestBody
from .routers.ops import SearchConfigUpdateBody as SearchConfigUpdateBody
from .routers.ops import _ops_search_config_ret as _ops_search_config_ret
from .routers.projects import ProfileBody as ProfileBody
from .routers.projects import RunCommandBody as RunCommandBody
from .routers.projects import ShareBody as ShareBody
from .routers.projects import TaskTypeBody as TaskTypeBody
from .routers.projects import TestDeleteBody as TestDeleteBody
from .routers.projects import TestKindBody as TestKindBody
from .routers.quality import ProposalCreateBody as ProposalCreateBody
from .routers.quality import ProposalDecideBody as ProposalDecideBody
from .routers.storage import StorageActionBody as StorageActionBody
from .routers.strategy import StrategyGenerateBody as StrategyGenerateBody
from .routers.subagents import SubagentSettingsBody as SubagentSettingsBody
from .routers.training_envs import BreedingEnvsBody as BreedingEnvsBody
from .routers.training_envs import OverlayInstallBody as OverlayInstallBody
from .routers.training_envs import ProjectTrainingEnvBody as ProjectTrainingEnvBody
from .routers.training_envs import TrainingEnvBody as TrainingEnvBody

router = APIRouter()

# 子 router 依次 include，顺序与拆分前端点注册顺序保持一致（静态路径先于路径参数）。
router.include_router(uploads.router)
router.include_router(auth.router)
router.include_router(me_agent.router)
router.include_router(mcp.router)
router.include_router(intranet.router)
router.include_router(notifications.router)
router.include_router(projects.router)
router.include_router(drafts.router)
router.include_router(strategy.router)
router.include_router(director.router)
router.include_router(breeding.router)
router.include_router(goals.router)
router.include_router(subagents.router)
router.include_router(coordinator.router)
router.include_router(goal_insights.router)
router.include_router(experiments.router)
router.include_router(system.router)
router.include_router(storage.router)
router.include_router(ops.router)
router.include_router(quality.router)
router.include_router(admin.router)
router.include_router(events.router)
router.include_router(training_envs.router)
router.include_router(eval_sets.router)
router.include_router(wiki.router)
