import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db, require_firm_admin, require_platform_admin, user_from_token
from app.core.events import bus
from app.core.security import (
    create_access_token,
    decrypt_secret,
    encrypt_secret,
    mask_secret,
    verify_password,
)
from app.db.base import local_str, utcnow
from app.db.seed import DEMO_PASSWORD, DEMO_USER_BY_EMAIL
from app.models import (
    AgentConfig,
    AuditLog,
    ChatTurn,
    ConversationDraft,
    Firm,
    Goal,
    GoalChatMessage,
    LLMRequestLog,
    Project,
    ProjectDirectorMessage,
    TrainingEnv,
    User,
)
from app.services import chat_runtime, chat_turns, ops, prompts, storage
from app.services import contract as contract_svc
from app.services import data_breeding as breeding_svc
from app.services import goals as goal_svc
from app.services import projects as proj_svc
from app.services import subagents as subagent_svc
from app.services import training_env as training_env_svc
from app.services import uploads as uploads_svc
from app.services.metric_schema import goal_task_type, task_type_label
from app.services.reports import build_review
from app.services.sim import desc, experiment_to_dto, goal_effective_concurrency, goal_gpu_count, metric_names

router = APIRouter()


# ---------- schemas ----------
class LoginBody(BaseModel):
    email: str
    password: str


class DraftCreateBody(BaseModel):
    kind: str = "new"
    project_id: int | None = None


class MessageBody(BaseModel):
    text: str
    goal_id: int | None = None
    # 可选：消息附件（先用 POST /api/v1/uploads 上传得到的附件 id）
    attachments: list[int] | None = None
    # 协调者消息：可选提问身份（回答 ask_user 时携带 pending_question.id）；不匹配当前待答 → 409
    question_id: str | None = None


class StrategyGenerateBody(BaseModel):
    goal_id: int


class SessionBody(BaseModel):
    title: str | None = None


class SessionTitleBody(BaseModel):
    title: str | None = None


class StopBody(BaseModel):
    # 兼容最简 body {"reason": "..."}：reason 未给出时沿用 reason_code / reason_label / note
    reason: str | None = None
    reason_code: str | None = None
    reason_label: str | None = None
    note: str | None = None


class SimpleStopBody(BaseModel):
    """草稿 / 模型训练专家 / 执行者 Agent 的停止请求：可选原因，空 body 也可调用。"""

    reason: str | None = None
    reason_code: str | None = None
    reason_label: str | None = None
    note: str | None = None


class ExperimentAgentMessageBody(BaseModel):
    text: str = ""
    attachments: list[int] | None = None


class StreamMessageBody(BaseModel):
    text: str | None = None
    answer: str | None = None
    question_id: str | None = None
    attachments: list[int] | None = None


class BreedingConfigBody(BaseModel):
    command: str | None = None
    command_cwd: str | None = None
    blacklist: dict | None = None
    quarantine_retention_days: int | None = None
    timeout_seconds: int | None = None


class BreedingTaskBody(BaseModel):
    source_path: str | None = None
    name: str | None = None
    weight: float | None = None
    category: str | None = None
    params: dict | None = None
    # 可选：指定一个或多个已绑定的繁衍环境 id；用 Any 接收，由服务层严格校验
    # （env_ids 必须为非空 list，元素为非 bool 正整数；同时传 env_id 时以 env_ids 为准）
    env_id: Any = None
    env_ids: Any = None


class BreedingEnvsBody(BaseModel):
    # 用 Any 接收，由服务层严格校验每项必须是整数（拒绝 bool / 字符串）；缺失或非数组由 Pydantic 返回 422
    env_ids: list[Any]


class RowsBody(BaseModel):
    rows: list


class TestBody(BaseModel):
    name: str
    path: str
    description: str = ""
    kind: str = ""


class TestKindBody(BaseModel):
    kind: str = ""


class TestDeleteBody(BaseModel):
    name: str
    path: str = ""  # 可选：同时给出时按「名称 + 路径」精确匹配


class TaskTypeBody(BaseModel):
    task_type: str


class ConfirmBody(BaseModel):
    brief: str | None = None


class ShareBody(BaseModel):
    share: bool


class ProfileBody(BaseModel):
    values: list[str]
    brief: str = ""


class AgentConfigBody(BaseModel):
    base_url: str
    model: str
    api_key: str | None = None
    system_prompt: str
    # 深度思考开关：default / on / off（不填保持原值）
    thinking_mode: str | None = None
    # 训练工程目录（只读参考；不填保持原值，空字符串表示清空）
    workspace_root: str | None = None
    # 模型上下文窗口（tokens）必须由用户填写，不使用隐藏默认值
    context_tokens: int | None = None
    # 摘要/压缩专用模型（不填保持原值；空字符串表示清空，回退主模型）
    compact_model: str | None = None
    # 备用模型（逗号分隔；不填保持原值；空字符串表示清空，不降级）
    fallback_models: str | None = None
    # 多模型路由：single / by_role / cost_first（不填保持原值）
    routing_mode: str | None = None
    # 按 Agent 角色配置的模型：{role: model}（不填保持原值；空对象表示清空）
    role_models: Any = None
    # 可选调用参数（不填时用默认值，保存后回显）
    compact_ratio: float | None = None
    compact_keep_messages: int | None = None
    temperature: float | None = None
    max_output_tokens: int | None = None
    timeout_seconds: float | None = None
    sim_timeout_seconds: float | None = None
    max_retries: int | None = None
    max_tool_rounds: int | None = None


AGENT_OPTION_RANGES = {
    "compact_ratio": ("自动压缩触发比例", 0.3, 0.95),
    "compact_keep_messages": ("压缩后保留最近消息条数", 2, 100),
    "temperature": ("温度 temperature", 0.0, 2.0),
    "max_output_tokens": ("最大输出 tokens", 128, 65536),
    "timeout_seconds": ("单次请求超时（秒）", 5.0, 600.0),
    "sim_timeout_seconds": ("后台调度调用超时（秒）", 5.0, 600.0),
    "max_retries": ("失败重试次数", 0, 5),
    "max_tool_rounds": ("工具调用轮次上限（0 表示不限制）", 0, 200),
}


class AgentTestBody(BaseModel):
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    thinking_mode: str | None = None


class MCPHeaderBody(BaseModel):
    name: str
    value: str | None = ""


class MCPServerBody(BaseModel):
    # 校验放在服务层（mcp.validate_*），这里放宽类型以便统一返回可读的 422 提示
    name: str | None = None
    url: str | None = None
    transport: str | None = "http"
    headers: list[MCPHeaderBody] | None = None
    command: str | None = None
    args: list[Any] | None = None
    env: list[MCPHeaderBody] | None = None
    enabled: bool | None = True
    timeout_seconds: float | None = None


class MCPServerUpdateBody(BaseModel):
    name: str | None = None
    url: str | None = None
    transport: str | None = None
    # None / 省略 = 保留原值；[] = 清空；新数组 = 替换
    headers: list[MCPHeaderBody] | None = None
    command: str | None = None
    args: list[Any] | None = None
    # env 契约同 headers：None / 省略 = 保留原值；[] = 清空；新数组 = 替换（同名空值保留旧值）
    env: list[MCPHeaderBody] | None = None
    enabled: bool | None = None
    timeout_seconds: float | None = None


class MCPProbeBody(BaseModel):
    name: str | None = None
    url: str | None = None
    transport: str | None = "http"
    headers: list[MCPHeaderBody] | None = None
    command: str | None = None
    args: list[Any] | None = None
    env: list[MCPHeaderBody] | None = None
    timeout_seconds: float | None = None


class IntranetSiteBody(BaseModel):
    # 校验放在服务层（web_search.validate_*），这里放宽类型以便统一返回可读的 422 提示
    name: str | None = None
    base_url: str | None = None
    kind: str | None = "web"
    auth_type: str | None = "none"
    # 鉴权项 [{name, value}]：与 MCP headers 契约一致（None / 省略 = 保留原值；[] = 清空；新数组 = 替换，同名空值保留旧值）
    headers: list[MCPHeaderBody] | None = None
    enabled: bool | None = True


class IntranetSiteUpdateBody(BaseModel):
    name: str | None = None
    base_url: str | None = None
    kind: str | None = None
    auth_type: str | None = None
    headers: list[MCPHeaderBody] | None = None
    enabled: bool | None = None


class IntranetSiteProbeBody(BaseModel):
    # 可选 site_id：带上已保存的配置（headers 省略 / 空值沿用已保存凭据）做覆盖测试
    site_id: int | None = None
    name: str | None = None
    base_url: str | None = None
    kind: str | None = None
    auth_type: str | None = None
    headers: list[MCPHeaderBody] | None = None


class SearchConfigUpdateBody(BaseModel):
    # 校验放在服务层（web_search.plan_search_config_update）：空 / 省略 api_key 保留原值，clear_api_key=true 清空
    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    clear_api_key: bool | None = None
    timeout_seconds: float | None = None
    allow_private: bool | None = None


class SearchConfigTestBody(BaseModel):
    # 字段均可选：省略用已保存 / 环境生效配置；api_key 为空用已保存的 api_key
    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    query: str | None = None


class PromptsBody(BaseModel):
    templates: list[str] | None = None
    role: int | None = None
    content: str | None = None


class PreviewBody(BaseModel):
    role: int = 0
    template: str | None = None
    system_prompt: str | None = None


class GoalBody(BaseModel):
    project_id: int | None = None
    name: str
    target: list = []
    conditions: list = []
    tests: list = []
    slots: list[str] | None = None
    concurrency: int | None = 4
    gpus_per_experiment: int | None = None  # 每实验 GPU 数（默认 1）
    execution_mode: str | None = None  # platform=平台托管（默认）| executor=执行者 Agent 监督
    repeats: int | None = None  # 同一改动的重复次数（1..5），默认 1


class GoalUpdateBody(BaseModel):
    """修改目标：名称 / 指标值 / 条件；tests 与 project_id 仅用于检测测试集冲突。"""
    name: str | None = None
    repeats: int | None = None
    target: list | None = None
    conditions: list | None = None
    tests: list | None = None
    project_id: int | None = None


class ConcurrencyBody(BaseModel):
    n: int | None = None
    delta: int | None = None
    device: str | None = None


class GpusPerExperimentBody(BaseModel):
    gpus_per_experiment: int


class ExecutionModeBody(BaseModel):
    execution_mode: str


class RunCommandBody(BaseModel):
    command: str = ""


class SelfcheckBody(BaseModel):
    enabled: bool


class SubagentSettingsBody(BaseModel):
    max_parallel: int | None = None


class InterventionBody(BaseModel):
    action: str
    experiment_ids: list[int] | None = None
    guide: str | None = None


class StorageActionBody(BaseModel):
    action: str


class FirmBody(BaseModel):
    name: str
    admin_name: str
    admin_email: str
    password: str = "orbit123"


class UserBody(BaseModel):
    name: str
    email: str
    password: str = "orbit123"
    firm_id: int | None = None
    role: str = "member"


class ChangePasswordBody(BaseModel):
    old_password: str
    new_password: str


class ResetPasswordBody(BaseModel):
    password: str | None = None


class AdminUserPatchBody(BaseModel):
    name: str | None = None
    role: str | None = None
    is_active: bool | None = None


# ---------- helpers ----------
def _user_dto(db: Session, user: User) -> dict:
    firm = db.get(Firm, user.firm_id) if user.firm_id else None
    return {
        "id": user.id, "name": user.name, "email": user.email, "role": user.role,
        "firm_id": user.firm_id, "firm_name": firm.name if firm else ("平台" if user.role == "platform_admin" else ""),
        "is_admin": user.role == "firm_admin", "is_platform_admin": user.role == "platform_admin",
    }


def _draft_env(db: Session, draft, project: Project | None) -> TrainingEnv | None:
    """草稿展示用的训练环境：优先草稿自身绑定的 env_id，其次项目绑定的环境；只展示草稿属主自己的环境。"""
    env = db.get(TrainingEnv, draft.env_id) if getattr(draft, "env_id", None) else None
    if env is None and project is not None and project.env_id:
        env = db.get(TrainingEnv, project.env_id)
    if env is not None and env.owner_id != draft.user_id:
        return None
    return env


def _draft_test_env(db: Session, draft, project: Project | None) -> TrainingEnv | None:
    """草稿展示用的测试环境：优先草稿自身绑定的 test_env_id，其次项目绑定的测试环境；只展示草稿属主自己的环境。"""
    env = db.get(TrainingEnv, draft.test_env_id) if getattr(draft, "test_env_id", None) else None
    if env is None and project is not None and project.test_env_id:
        env = db.get(TrainingEnv, project.test_env_id)
    if env is not None and env.owner_id != draft.user_id:
        return None
    return env


def _draft_response(db: Session, user: User, draft, settings=None) -> dict:
    from app.services import agent as agent_svc
    from app.services import experiment_trace

    project = db.get(Project, draft.project_id) if draft.project_id else None
    if proj_svc.recover_stale_confirm(db, draft):
        db.commit()
    domain = project.domain if project else proj_svc.detect_domain((draft.values[1] if len(draft.values) > 1 else "") or "")
    dto = proj_svc.draft_dto(draft, project.info if project else None, domain, project, db=db)
    dto["generating"] = chat_runtime.hub.is_active(("draft", draft.id))
    dto["queued_messages"] = [
        {
            "index": idx, "content": m.get("content") or "",
            "attachments": m.get("attachments") or [],
        }
        for idx, m in enumerate(draft.messages or [])
        if isinstance(m, dict) and m.get("role") == "user" and m.get("status") == "queued"
    ]
    dto["env"] = training_env_svc.env_summary(_draft_env(db, draft, project))
    dto["test_env"] = training_env_svc.env_summary(_draft_test_env(db, draft, project))
    dto["context"] = agent_svc.draft_context_usage(db, draft.user_id, draft, settings)
    dto["system_prompt"] = agent_svc.draft_system_prompt(db, draft.user_id, draft)
    dto["available_tools"] = experiment_trace.tool_manifest(
        agent_svc._draft_tools_for(
            db, draft.user_id, getattr(settings, "fernet_secret", None), settings=settings,
        )
    )
    dto["compression"] = agent_svc.draft_compression(draft)
    return dto


def _get_draft(db: Session, user: User, draft_id: int):
    return proj_svc.get_draft_for_user(db, user, draft_id)


def _stop_info(body) -> dict:
    """规范化停止原因（兼容最小 body {"reason": "..."} 与协调者 reason_code/reason_label/note）。"""
    reason_code = str(getattr(body, "reason_code", None) or "other").strip()[:40] or "other"
    reason_label = str(getattr(body, "reason_label", None) or "").strip()[:80] or "用户主动停止"
    note = str(getattr(body, "note", None) or "").strip()
    reason = str(getattr(body, "reason", None) or "").strip()
    if not note and reason:
        note = reason
    return {"reason_code": reason_code, "reason_label": reason_label, "note": note[:500]}


def _resolve_attachments(db: Session, user: User, ids) -> list[dict]:
    return uploads_svc.resolve_attachment_descriptors(db, user, ids)


# ---------- 对话附件上传 / 下载 ----------
@router.post("/uploads", status_code=201)
def upload_chat_file(
    request: Request, file: UploadFile = File(...),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """上传对话附件（图片 png/jpeg/webp/gif 或文本 / 代码文件，默认上限 10 MB）。

    返回 ``{id, filename, mime, size, url, kind}``；url 为 ``/api/v1/uploads/{id}``，下载需登录。
    """
    row = uploads_svc.save_upload(db, user, file, request.app.state.settings)
    db.commit()
    return uploads_svc.file_dto(row)


@router.get("/uploads/{upload_id}")
def download_chat_file(
    upload_id: int, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """下载附件流：仅上传者或同 firm 用户可见；图片 inline、文本 attachment，私有缓存不落共享缓存。"""
    row = uploads_svc.get_accessible_upload(db, user, upload_id)
    path = uploads_svc.row_path(request.app.state.settings, row)
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="附件不存在或不可用")
    kind = uploads_svc.file_kind(row.mime)
    return FileResponse(
        path,
        media_type=row.mime or "application/octet-stream",
        filename=row.filename or path.name,
        content_disposition_type="inline" if kind == "image" else "attachment",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


# ---------- auth ----------
@router.get("/healthz")
def healthz():
    return {"ok": True, "service": "orbit-backend"}


@router.get("/auth/demo-accounts")
def demo_accounts(request: Request, db: Session = Depends(get_db)):
    """仅返回显式演示账号（严格白名单）。

    开关：``seed_demo`` 或 ``demo_login_enabled`` 任一开启即可；后者不会写入演示数据。
    只返回密码仍为演示密码的账号，避免把改过密码的真实账号当成快捷登录入口。
    """
    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        return []
    if not (getattr(settings, "seed_demo", False) or getattr(settings, "demo_login_enabled", False)):
        return []
    users = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.id)).all()
    firms = {f.id: f.name for f in db.scalars(select(Firm)).all()}
    out = []
    for u in users:
        meta = DEMO_USER_BY_EMAIL.get(u.email)
        if meta is None:
            continue
        if meta["firm"] is None:
            if u.firm_id is not None or u.role != "platform_admin":
                continue
            firm_name = "平台"
        else:
            if u.role != meta["role"] or firms.get(u.firm_id) != meta["firm"]:
                continue
            firm_name = firms.get(u.firm_id, "")
        from app.core.security import verify_password as _verify

        if not _verify(DEMO_PASSWORD, u.password_hash):
            continue
        out.append({
            "id": u.id, "name": u.name, "email": u.email, "role": u.role,
            "firm_id": u.firm_id, "firm_name": firm_name,
            "role_name": "平台管理员" if u.role == "platform_admin" else ("企业管理员" if u.role == "firm_admin" else "成员"),
            "demo_password": DEMO_PASSWORD,
            "is_demo": True,
        })
    return out


@router.post("/auth/login")
def login(body: LoginBody, request: Request, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="邮箱或密码错误")
    token = create_access_token(user.id, request.app.state.settings.jwt_secret, request.app.state.settings.access_token_minutes)
    return {"token": token, "user": _user_dto(db, user)}


@router.get("/auth/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _user_dto(db, user)


# ---------- system ----------
@router.get("/system/database")
def system_database(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """接入文档：当前后端数据库类型、驱动、版本与库名（登录用户均可读取）。"""
    bind = db.get_bind()
    engine = getattr(bind, "engine", bind)
    dialect = bind.dialect.name
    database = engine.url.database or ""
    if dialect == "sqlite":
        # SQLite 的 database 是文件路径，只返回文件名（内存库保留 :memory:）
        database = database.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    version = None
    try:
        if dialect == "postgresql":
            version = db.execute(text("SELECT version()")).scalar()
        elif dialect == "sqlite":
            version = db.execute(text("SELECT sqlite_version()")).scalar()
    except Exception:  # noqa: BLE001  版本查询失败不阻断接口，返回 null
        version = None
    return {
        "dialect": dialect,
        "driver": bind.dialect.driver,
        "version": version,
        "database": database,
    }


@router.put("/auth/password")
def change_password(body: ChangePasswordBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """登录用户修改自己的密码（需验证原密码）。"""
    storage.change_own_password(db, user, body.old_password, body.new_password)
    return {"ok": True}


# ---------- personal agent config & prompts ----------
@router.get("/me/agent-config")
def get_agent_config(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import agent as agent_svc

    cfg = db.scalar(select(AgentConfig).where(AgentConfig.user_id == user.id))
    templates = prompts.get_templates(db, user.id)
    db.commit()
    opts = agent_svc.resolve_options(cfg, request.app.state.settings)
    option_fields = {
        "compact_model": opts.get("compact_model"),
        "fallback_models": ", ".join(opts.get("fallback_models") or []),
        "routing_mode": opts.get("routing_mode") or "single",
        "role_models": opts.get("role_models") or {},
        "compact_ratio": opts["compact_ratio"],
        "compact_keep_messages": opts["compact_keep_messages"],
        "temperature": opts["temperature"],
        "max_output_tokens": opts["max_output_tokens"],
        "timeout_seconds": opts["timeout_seconds"],
        "sim_timeout_seconds": opts["sim_timeout_seconds"],
        "max_retries": opts["max_retries"],
        "max_tool_rounds": opts["max_tool_rounds"],
    }
    if not cfg:
        return {
            "configured": False, "base_url": "", "model": "", "has_api_key": False, "api_key_masked": "",
            "system_prompt": prompts.SHARED_RULE, "roles": prompts.ROLES, "templates": templates,
            "defaults": prompts.DEFAULTS, "shared_rule": prompts.SHARED_RULE,
            "thinking_mode": "default", "workspace_root": "",
            "context_tokens": None, "context_ready": False, "usage_ready": False, **option_fields,
        }
    key = decrypt_secret(cfg.api_key_enc, request.app.state.settings.fernet_secret)
    missing = agent_svc.missing_config_detail(cfg, opts)
    return {
        "configured": True, "base_url": cfg.base_url, "model": cfg.model, "has_api_key": True,
        "api_key_masked": mask_secret(key), "system_prompt": prompts.system_rule(db, user.id),
        "roles": prompts.ROLES, "templates": templates, "defaults": prompts.DEFAULTS, "shared_rule": prompts.SHARED_RULE,
        "thinking_mode": agent_svc.thinking_mode_of(cfg),
        "workspace_root": cfg.workspace_root or "",
        "context_tokens": cfg.context_tokens,
        "context_ready": bool(cfg.context_tokens and cfg.context_tokens >= 1024),
        "usage_ready": not missing, **option_fields,
    }


@router.get("/me/web-tools")
def get_web_tools(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """当前用户的网络搜索 / 内网搜索 / 网页抓取工具状态（不返回任何 API Key 或内网站点凭据值）。

    公网 provider 由部署环境变量配置；内网站点按当前用户启用（enabled）的 IntranetSite 动态包含 intranet_search / web_fetch。
    """
    from app.services import web_search as web_search_svc

    settings = request.app.state.settings
    sites = web_search_svc.intranet_sites_for_user(db, user.id)
    return web_search_svc.get_web_tools_config(
        settings, sites, getattr(settings, "fernet_secret", None), db=db,
    )


@router.put("/me/agent-config")
def put_agent_config(body: AgentConfigBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import agent as agent_svc

    settings = request.app.state.settings
    base_url = agent_svc.validate_base_url(body.base_url)
    if not body.model.strip() or not body.system_prompt.strip():
        raise HTTPException(status_code=422, detail="模型名称与公共 System Prompt 不能为空")
    if body.thinking_mode is not None and body.thinking_mode not in ("default", "on", "off"):
        raise HTTPException(status_code=422, detail="思考模式取值应为 default / on / off")
    workspace_root: str | None = None
    if body.workspace_root is not None:
        try:
            workspace_root = agent_svc.normalize_workspace_root(body.workspace_root)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    compact_model: str | None = None
    if body.compact_model is not None:
        compact_model = body.compact_model.strip()
        if len(compact_model) > 200:
            raise HTTPException(status_code=422, detail="摘要模型名称不能超过 200 个字符")
        compact_model = compact_model or None
    fallback_raw: str | None = None
    if body.fallback_models is not None:
        fallback_raw = body.fallback_models
        for part in str(fallback_raw).replace("，", ",").replace(";", ",").replace("；", ",").replace("\n", ",").split(","):
            if len(part.strip()) > 160:
                raise HTTPException(status_code=422, detail="备用模型名称不能超过 160 个字符")
    routing_mode: str | None = None
    if body.routing_mode is not None:
        routing_mode = str(body.routing_mode).strip().lower() or "single"
        if routing_mode not in agent_svc.ROUTING_MODES:
            raise HTTPException(status_code=422, detail="模型路由模式取值应为 single / by_role / cost_first")
    role_models: dict | None = None
    if body.role_models is not None:
        raw_roles = body.role_models
        if isinstance(raw_roles, str):
            try:
                raw_roles = json.loads(raw_roles) if raw_roles.strip() else {}
            except Exception:  # noqa: BLE001
                raise HTTPException(status_code=422, detail="按角色模型需为对象")
        if not isinstance(raw_roles, dict):
            raise HTTPException(status_code=422, detail="按角色模型需为对象")
        unknown_roles = [str(k) for k in raw_roles if str(k) not in agent_svc.AGENT_ROLE_KEYS]
        if unknown_roles:
            raise HTTPException(status_code=422, detail="未知的 Agent 角色：" + "、".join(unknown_roles))
        for value in raw_roles.values():
            if value is not None and len(str(value).strip()) > 160:
                raise HTTPException(status_code=422, detail="角色模型名称不能超过 160 个字符")
        role_models = agent_svc.normalize_role_models(raw_roles)
    cfg = db.scalar(select(AgentConfig).where(AgentConfig.user_id == user.id))
    key_value = (body.api_key or "").strip()
    if cfg is None and not key_value:
        raise HTTPException(status_code=422, detail="首次配置需要提供 API Key（离线演示可用 demo-only）")
    context_tokens = body.context_tokens if body.context_tokens is not None else (cfg.context_tokens if cfg is not None else None)
    if context_tokens is None:
        raise HTTPException(status_code=422, detail="请填写模型上下文窗口（tokens），例如 32000 / 64000 / 128000")
    if context_tokens < 1024 or context_tokens > 10_000_000:
        raise HTTPException(status_code=422, detail="模型上下文窗口需在 1024–10000000 tokens 之间")
    defaults = agent_svc.option_defaults(settings)
    resolved: dict = {}
    for field, (label, lo, hi) in AGENT_OPTION_RANGES.items():
        val = getattr(body, field)
        if val is None and cfg is not None:
            val = getattr(cfg, field)
        if val is None:
            val = defaults[field]
        val = int(val) if field in ("compact_keep_messages", "max_retries", "max_tool_rounds") else float(val)
        if val < lo or val > hi:
            raise HTTPException(status_code=422, detail=f"{label}需在 {lo}–{hi} 之间")
        resolved[field] = val
    if cfg is None:
        cfg = AgentConfig(user_id=user.id, base_url=base_url, model=body.model.strip(), api_key_enc="", system_prompt=body.system_prompt.strip())
        db.add(cfg)
    else:
        cfg.base_url = base_url
        cfg.model = body.model.strip()
        cfg.system_prompt = body.system_prompt.strip()
    cfg.context_tokens = int(context_tokens)
    for field, val in resolved.items():
        setattr(cfg, field, val)
    if body.thinking_mode is not None:
        cfg.enable_thinking = None if body.thinking_mode == "default" else body.thinking_mode == "on"
    if workspace_root is not None:
        cfg.workspace_root = workspace_root
    if body.compact_model is not None:
        cfg.compact_model = compact_model
    if body.fallback_models is not None:
        parsed_fallbacks = agent_svc.parse_fallback_models(fallback_raw, primary=cfg.model)
        cfg.fallback_models = ", ".join(parsed_fallbacks) or None
    if routing_mode is not None:
        cfg.routing_mode = routing_mode
    if body.role_models is not None:
        cfg.role_models = role_models or None
    if key_value:
        cfg.api_key_enc = encrypt_secret(key_value, settings.fernet_secret)
    prompts.get_templates(db, user.id)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="agent.config.save", detail={"model": cfg.model, "base_url": cfg.base_url, "context_tokens": cfg.context_tokens}))
    db.commit()
    return get_agent_config(request, user, db)


@router.get("/me/agent-presets")
def agent_presets(user: User = Depends(get_current_user)):
    from app.providers.presets import PRESETS

    return {"presets": PRESETS}


@router.post("/me/agent-config/test")
def test_agent_config(
    request: Request,
    body: AgentTestBody | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.services import agent as agent_svc

    payload = body or AgentTestBody()
    if payload.thinking_mode is not None and payload.thinking_mode not in ("default", "on", "off"):
        raise HTTPException(status_code=422, detail="思考模式取值应为 default / on / off")
    return agent_svc.test_connection(
        db,
        user,
        request.app.state.settings,
        base_url=payload.base_url,
        model=payload.model,
        api_key=payload.api_key,
        thinking_mode=payload.thinking_mode,
        transport=getattr(request.app.state, "llm_transport", None),
    )


@router.get("/me/prompts")
def get_prompts(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    templates = prompts.get_templates(db, user.id)
    db.commit()
    return {"roles": prompts.ROLES, "templates": templates, "defaults": prompts.DEFAULTS, "shared_rule": prompts.SHARED_RULE}


@router.put("/me/prompts")
def put_prompts(body: PromptsBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    templates = prompts.get_templates(db, user.id)
    if body.role is not None:
        if body.role < 0 or body.role >= len(prompts.ROLES) or body.content is None:
            raise HTTPException(status_code=422, detail="场景编号或内容不合法")
        templates[body.role] = body.content
        new_templates = templates
    elif body.templates is not None:
        new_templates = body.templates
    else:
        raise HTTPException(status_code=422, detail="需提供 templates 或 role/content")
    try:
        saved = prompts.save_templates(db, user.id, new_templates)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    db.commit()
    return {"roles": prompts.ROLES, "templates": saved, "defaults": prompts.DEFAULTS}


@router.post("/me/prompts/{role}/reset")
def reset_prompt(role: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if role < 0 or role >= len(prompts.ROLES):
        raise HTTPException(status_code=422, detail="场景编号不合法")
    saved = prompts.reset_role(db, user.id, role)
    db.commit()
    return {"roles": prompts.ROLES, "templates": saved, "defaults": prompts.DEFAULTS}


@router.post("/me/prompts/preview")
def preview_prompt(body: PreviewBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if body.role < 0 or body.role >= len(prompts.ROLES):
        raise HTTPException(status_code=422, detail="场景编号不合法")
    return prompts.preview_prompt(db, user.id, body.role, body.system_prompt, body.template)


# ---------- personal MCP servers（个人 Agent 设置 → MCP 接入） ----------
def _mcp_headers(raw) -> list[dict] | None:
    if raw is None:
        return None
    return [{"name": h.name, "value": h.value or ""} for h in raw]


def _mcp_env(raw) -> list[dict] | None:
    if raw is None:
        return None
    return [{"name": e.name, "value": "" if e.value is None else e.value} for e in raw]


def _mcp_merge_secret_items(incoming: list[dict], existing: list[dict], case_insensitive_names: bool) -> list[dict]:
    """编辑时前端把未改动的旧项以空值回传：同名且值为空的项保留原值，避免误清空凭据。"""
    def _key(name: str) -> str:
        text = str(name or "").strip()
        return text.lower() if case_insensitive_names else text

    old_by_name = {_key(h.get("name")): str(h.get("value") or "") for h in existing if isinstance(h, dict)}
    merged: list[dict] = []
    for item in incoming:
        entry = dict(item)
        key = _key(entry.get("name"))
        if (entry.get("value") is None or entry.get("value") == "") and key in old_by_name:
            entry["value"] = old_by_name[key]
        merged.append(entry)
    return merged


def _mcp_get_or_404(db: Session, user: User, server_id: int):
    from app.models import MCPServer

    server = db.get(MCPServer, server_id)
    if server is None or server.user_id != user.id:
        raise HTTPException(status_code=404, detail="MCP 服务器不存在")
    return server


@router.get("/me/mcp-servers")
def list_mcp_servers(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """列出当前用户的 MCP 服务器（不返回任何 header / env 值，只返回 header_names 与 env_names）。"""
    from app.models import MCPServer
    from app.services import mcp as mcp_svc

    secret = request.app.state.settings.fernet_secret
    rows = db.scalars(select(MCPServer).where(MCPServer.user_id == user.id).order_by(MCPServer.id)).all()
    return {"servers": [mcp_svc.server_dto(row, secret) for row in rows]}


@router.post("/me/mcp-servers")
def create_mcp_server(body: MCPServerBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.models import MCPServer
    from app.services import mcp as mcp_svc

    settings = request.app.state.settings
    try:
        name = mcp_svc.validate_name(body.name)
        config = mcp_svc.validate_server_config(
            body.transport, body.url, _mcp_headers(body.headers), body.command, body.args, _mcp_env(body.env),
        )
        timeout_seconds = mcp_svc.validate_timeout(body.timeout_seconds)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    transport = config["transport"]
    server = MCPServer(
        user_id=user.id, name=name, transport=transport, url=config["url"],
        headers_enc=mcp_svc.encrypt_headers(config["headers"], settings.fernet_secret),
        command=config["command"],
        args=config["args"] if transport == "stdio" else None,
        env_enc=mcp_svc.encrypt_env(config["env"], settings.fernet_secret),
        enabled=bool(body.enabled) if body.enabled is not None else True,
        timeout_seconds=timeout_seconds,
    )
    db.add(server)
    db.flush()
    # 审计只记录名称 / transport / URL / command / 凭据名称，不记录 args 与 env / header 值
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="mcp.server.create",
                    detail={"server_id": server.id, "name": name, "transport": transport,
                            "url": config["url"], "command": config["command"],
                            "header_names": [h["name"] for h in config["headers"]],
                            "env_names": [e["name"] for e in config["env"]]}))
    db.commit()
    mcp_svc.invalidate(server_id=server.id)
    return mcp_svc.server_dto(server, settings.fernet_secret)


@router.put("/me/mcp-servers/{server_id}")
def update_mcp_server(server_id: int, body: MCPServerUpdateBody, request: Request,
                      user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import mcp as mcp_svc

    settings = request.app.state.settings
    server = _mcp_get_or_404(db, user, server_id)
    try:
        if body.name is not None:
            server.name = mcp_svc.validate_name(body.name)
        if body.timeout_seconds is not None:
            server.timeout_seconds = mcp_svc.validate_timeout(body.timeout_seconds)
        old_transport = server.transport or "http"
        new_transport = mcp_svc.validate_transport(body.transport) if body.transport is not None else old_transport
        # 切换传输类型时清空另一类传输的凭据与配置：
        #   http/sse → stdio：清空 headers_enc、url 置空；stdio → http/sse：清空 env_enc / command / args。
        switched = new_transport != old_transport
        if new_transport == "stdio":
            # headers 在 stdio 下始终清空（切换时直接丢弃旧值）
            merged_headers = None
            merged_url = ""
            # stdio 字段：None/省略 保留原值；新值替换
            merged_command = body.command if body.command is not None else (None if switched else server.command)
            incoming_args = None if switched else list(server.args or [])
            merged_args = body.args if body.args is not None else incoming_args
            existing_env = [] if switched else mcp_svc.decrypt_env(server.env_enc, settings.fernet_secret)
            if body.env is not None:
                merged_env_src = _mcp_merge_secret_items(
                    _mcp_env(body.env) or [], existing_env, case_insensitive_names=False,
                )
            else:
                merged_env_src = existing_env
        else:
            # http / sse：必须有 URL；从 stdio 切过来时旧 url 是空串，本次必须提供 url
            merged_url = body.url if body.url is not None else ("" if switched else server.url)
            # http ↔ sse 共用 headers，切换时保留；仅从 stdio 切回来时清空
            existing_headers = (
                [] if old_transport == "stdio"
                else mcp_svc.decrypt_headers(server.headers_enc, settings.fernet_secret)
            )
            if body.headers is not None:
                merged_headers = _mcp_merge_secret_items(
                    _mcp_headers(body.headers) or [], existing_headers, case_insensitive_names=True,
                )
            else:
                merged_headers = existing_headers
            merged_command = None
            merged_args = []
            merged_env_src = []
        config = mcp_svc.validate_server_config(
            new_transport, merged_url, merged_headers, merged_command, merged_args, merged_env_src,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc))
    server.transport = config["transport"]
    server.url = config["url"]
    server.headers_enc = mcp_svc.encrypt_headers(config["headers"], settings.fernet_secret)
    server.command = config["command"]
    server.args = config["args"] if config["transport"] == "stdio" else None
    server.env_enc = mcp_svc.encrypt_env(config["env"], settings.fernet_secret)
    if body.enabled is not None:
        server.enabled = bool(body.enabled)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="mcp.server.update",
                    detail={"server_id": server.id, "name": server.name, "enabled": bool(server.enabled),
                            "transport": server.transport, "url": server.url, "command": server.command,
                            "header_names": mcp_svc.header_names_of(server, settings.fernet_secret),
                            "env_names": mcp_svc.env_names_of(server, settings.fernet_secret)}))
    db.commit()
    mcp_svc.invalidate(server_id=server.id)
    return mcp_svc.server_dto(server, settings.fernet_secret)


@router.delete("/me/mcp-servers/{server_id}")
def delete_mcp_server(server_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import mcp as mcp_svc

    server = _mcp_get_or_404(db, user, server_id)
    sid = server.id
    db.delete(server)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="mcp.server.delete",
                    detail={"server_id": sid, "name": server.name}))
    db.commit()
    mcp_svc.invalidate(server_id=sid)
    return {"ok": True}


@router.post("/me/mcp-servers/{server_id}/test")
def test_mcp_server(server_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """用已保存配置（按 transport 选择 http / sse / stdio 客户端）执行 initialize + tools/list；
    连接失败也返回 200 + ok=False，方便前端展示。"""
    from app.services import mcp as mcp_svc

    server = _mcp_get_or_404(db, user, server_id)
    result = mcp_svc.test_server(
        server, request.app.state.settings.fernet_secret,
        transport=getattr(request.app.state, "mcp_transport", None),
    )
    mcp_svc.invalidate(server_id=server.id)
    return result


@router.post("/me/mcp-servers/probe")
def probe_mcp_server(body: MCPProbeBody, request: Request, user: User = Depends(get_current_user)):
    """用临时（未保存）配置测试连接：按 transport（默认 http）校验并执行 initialize + tools/list。"""
    from app.services import mcp as mcp_svc

    return mcp_svc.probe(
        body.name or "probe", body.url or "", headers=_mcp_headers(body.headers),
        timeout_seconds=body.timeout_seconds, secret=request.app.state.settings.fernet_secret,
        transport=body.transport or "http", command=body.command, args=body.args, env=_mcp_env(body.env),
    )


# ---------- personal intranet sites（个人 Agent 设置 → 内网网页 / Wiki 搜索与抓取） ----------
def _intranet_headers(raw) -> list[dict] | None:
    if raw is None:
        return None
    return [{"name": h.name, "value": h.value if h.value is not None else ""} for h in raw]


def _intranet_site_get_or_404(db: Session, user: User, site_id: int):
    from app.models import IntranetSite

    site = db.get(IntranetSite, site_id)
    if site is None or site.user_id != user.id:
        raise HTTPException(status_code=404, detail="内网站点不存在")
    return site


@router.get("/me/intranet-sites")
def list_intranet_sites(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """列出当前用户的内网站点（只返回 header_names 与 auth_summary，永不返回凭据值）。"""
    from app.models import IntranetSite
    from app.services import web_search as web_search_svc

    secret = getattr(request.app.state.settings, "fernet_secret", None)
    rows = db.scalars(select(IntranetSite).where(IntranetSite.user_id == user.id).order_by(IntranetSite.id)).all()
    return {"sites": [web_search_svc.site_dto(row, secret) for row in rows]}


@router.post("/me/intranet-sites")
def create_intranet_site(body: IntranetSiteBody, request: Request,
                         user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.models import IntranetSite
    from app.services import web_search as web_search_svc

    settings = request.app.state.settings
    secret = getattr(settings, "fernet_secret", None)
    try:
        config = web_search_svc.validate_site_config(
            body.name, body.base_url, body.kind, body.auth_type, _intranet_headers(body.headers),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    site = IntranetSite(
        user_id=user.id, name=config["name"], base_url=config["base_url"],
        kind=config["kind"], auth_type=config["auth_type"],
        headers_enc=web_search_svc.encrypt_site_headers(config["headers"], secret),
        enabled=bool(body.enabled) if body.enabled is not None else True,
    )
    db.add(site)
    db.flush()
    # 审计只记录名称 / 地址 / 类型 / 鉴权类型 / 凭据名称，不记录凭据值
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="intranet_site.create",
                    detail={"site_id": site.id, "name": site.name, "base_url": site.base_url,
                            "kind": site.kind, "auth_type": site.auth_type,
                            "header_names": [h["name"] for h in config["headers"]]}))
    db.commit()
    return web_search_svc.site_dto(site, secret)


@router.put("/me/intranet-sites/{site_id}")
def update_intranet_site(site_id: int, body: IntranetSiteUpdateBody, request: Request,
                         user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import web_search as web_search_svc

    settings = request.app.state.settings
    secret = getattr(settings, "fernet_secret", None)
    site = _intranet_site_get_or_404(db, user, site_id)
    try:
        existing_headers = web_search_svc.decrypt_site_headers(site.headers_enc, secret)
        if body.headers is not None:
            # headers 契约同 MCP：省略 / None = 保留原值；[] = 清空；新数组 = 替换（同名空值保留旧值）
            merged_headers = _mcp_merge_secret_items(
                _intranet_headers(body.headers) or [], existing_headers, case_insensitive_names=True,
            )
        else:
            merged_headers = existing_headers
        config = web_search_svc.validate_site_config(
            body.name if body.name is not None else site.name,
            body.base_url if body.base_url is not None else site.base_url,
            body.kind if body.kind is not None else site.kind,
            body.auth_type if body.auth_type is not None else site.auth_type,
            merged_headers,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc))
    site.name = config["name"]
    site.base_url = config["base_url"]
    site.kind = config["kind"]
    site.auth_type = config["auth_type"]
    site.headers_enc = web_search_svc.encrypt_site_headers(config["headers"], secret)
    if body.enabled is not None:
        site.enabled = bool(body.enabled)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="intranet_site.update",
                    detail={"site_id": site.id, "name": site.name, "base_url": site.base_url, "kind": site.kind,
                            "auth_type": site.auth_type, "enabled": bool(site.enabled),
                            "header_names": [h["name"] for h in config["headers"]]}))
    db.commit()
    return web_search_svc.site_dto(site, secret)


@router.delete("/me/intranet-sites/{site_id}")
def delete_intranet_site(site_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    site = _intranet_site_get_or_404(db, user, site_id)
    sid, name = site.id, site.name
    db.delete(site)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="intranet_site.delete",
                    detail={"site_id": sid, "name": name}))
    db.commit()
    return {"ok": True}


@router.post("/me/intranet-sites/probe")
def probe_intranet_site(body: IntranetSiteProbeBody, request: Request,
                        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """用临时（未保存）配置测试连接；传 site_id 时用已保存配置（headers 省略保留已保存凭据）。

    连接失败也返回 200 + ok=False，消息不含凭据值。
    """
    from app.models import IntranetSite
    from app.services import web_search as web_search_svc

    settings = request.app.state.settings
    secret = getattr(settings, "fernet_secret", None)
    saved = None
    if body.site_id is not None:
        saved = _intranet_site_get_or_404(db, user, body.site_id)
    existing = web_search_svc.decrypt_site_headers(saved.headers_enc, secret) if saved is not None else []
    incoming = _intranet_headers(body.headers)
    if saved is not None:
        # 带上已保存站点探测：只覆盖本次提交的凭据（同名空值保留已保存值）；headers 省略或 [] 时沿用已保存凭据
        # （前端对话框编辑时"测试连接"可能发 headers=[] 表示改回无需鉴权，探测不保存，不应因此丢掉已保存凭据）
        if incoming:
            merged = _mcp_merge_secret_items(incoming, existing, case_insensitive_names=True)
        else:
            merged = existing
    else:
        merged = incoming if incoming is not None else []
    try:
        config = web_search_svc.validate_site_config(
            body.name if body.name is not None else (saved.name if saved is not None else None),
            body.base_url if body.base_url is not None else (saved.base_url if saved is not None else None),
            body.kind if body.kind is not None else (saved.kind if saved is not None else "web"),
            body.auth_type if body.auth_type is not None else (saved.auth_type if saved is not None else "none"),
            merged,
        )
    except ValueError as exc:
        return {"ok": False, "message": f"配置不合法：{exc}"}
    tmp = IntranetSite(
        user_id=user.id, name=config["name"], base_url=config["base_url"], kind=config["kind"],
        auth_type=config["auth_type"], headers_enc=web_search_svc.encrypt_site_headers(config["headers"], secret),
        enabled=True,
    )
    return web_search_svc.test_site(tmp, settings, secret=secret, transport=getattr(request.app.state, "web_transport", None))


@router.post("/me/intranet-sites/{site_id}/test")
def test_intranet_site(site_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """用已保存配置测试连接（失败也返回 200 + ok=False，消息不含凭据值）。"""
    from app.services import web_search as web_search_svc

    settings = request.app.state.settings
    site = _intranet_site_get_or_404(db, user, site_id)
    return web_search_svc.test_site(
        site, settings, secret=getattr(settings, "fernet_secret", None),
        transport=getattr(request.app.state, "web_transport", None),
    )


# ---------- pending questions ----------
@router.get("/pending-questions")
def get_pending_questions(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """当前用户的待回答问题全局提醒：草稿待答 + 目标协调者待答，按提问时间倒序（最多 50 条）。"""
    from app.services import pending_questions as pending_svc

    return pending_svc.pending_questions(db, user)


# ---------- user notifications ----------
class NotificationsReadBody(BaseModel):
    ids: list[int] | None = None
    all: bool = False


@router.get("/notifications")
def list_notifications(
    limit: int = 50,
    before_id: int | None = None,
    unread_only: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """当前用户的站内通知：按 id 倒序，支持 before_id 翻页与只看未读。"""
    from app.services import user_notifications as notify_svc

    items = notify_svc.list_for_user(db, user, limit=limit, before_id=before_id, unread_only=unread_only)
    return {"items": items, "unread": notify_svc.unread_count(db, user)}


@router.get("/notifications/unread-count")
def get_notifications_unread_count(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """顶部铃铛角标：当前用户未读通知数。"""
    from app.services import user_notifications as notify_svc

    return {"unread": notify_svc.unread_count(db, user)}


@router.post("/notifications/read")
def mark_notifications_read(
    body: NotificationsReadBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """把指定 id（或全部）的本人未读通知标记为已读。"""
    from app.services import user_notifications as notify_svc

    updated = notify_svc.mark_read(db, user, ids=body.ids, all_=body.all)
    db.commit()
    return {"updated": updated}


@router.post("/notifications/{notification_id}/dismiss")
def dismiss_notification(
    notification_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """忽略本人的某条通知；不属于当前用户时返回 ok=False。"""
    from app.services import user_notifications as notify_svc

    ok = notify_svc.dismiss(db, user, notification_id)
    db.commit()
    return {"ok": ok}


# ---------- notify webhook（接入文档页） ----------
@router.get("/notify-webhook/status")
def notify_webhook_status(request: Request, user: User = Depends(get_current_user)):
    """Webhook 是否启用、阈值、脱敏 host 与进程内最近一次成功外发时间。"""
    from app.services import notification_webhook as webhook_svc

    return webhook_svc.status(getattr(request.app.state, "settings", None))


@router.post("/notify-webhook/test")
def notify_webhook_test(
    request: Request,
    user: User = Depends(require_firm_admin),
    db: Session = Depends(get_db),
):
    """企业管理员：写一条 webhook_test 站内通知并立即尝试外发，便于验证链路。"""
    from app.services import notification_webhook as webhook_svc
    from app.services import user_notifications as notify_svc

    stamp = local_str(utcnow())
    notify_svc.emit(
        db,
        firm_id=user.firm_id,
        user_id=user.id,
        kind="webhook_test",
        title="Webhook 测试通知",
        body=f"发起人：{user.name}（{user.email}）\n时间：{stamp}",
        severity="critical",
        target_type="system",
        link_path="",
    )
    # 先提交站内通知：即使外发失败也不回滚，用户仍可在铃铛里确认站内链路。
    db.commit()
    current = webhook_svc.status(getattr(request.app.state, "settings", None))
    if not current["enabled"]:
        return {"ok": False, "enabled": False, "sent": 0, "error": "未配置 ORBIT_NOTIFY_WEBHOOK_URL"}
    try:
        sent = webhook_svc.dispatch_pending(
            session_factory=request.app.state.session_factory,
            settings=getattr(request.app.state, "settings", None),
        )
    except Exception as exc:  # noqa: BLE001 测试接口只返回摘要，不向上抛出
        detail = str(exc).strip() or exc.__class__.__name__
        return {"ok": False, "enabled": True, "sent": 0, "error": detail[:300]}
    if sent <= 0:
        return {"ok": False, "enabled": True, "sent": 0, "error": "Webhook 请求失败，请检查地址、网络与接收端日志"}
    return {"ok": True, "enabled": True, "sent": sent, "error": ""}


# ---------- projects & drafts ----------
@router.get("/projects")
def list_projects(scope: str = "all", user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.firm_id is None:
        return {"projects": [], "drafts": []}
    projects = proj_svc.visible_projects(db, user)
    if scope == "mine":
        projects = [p for p in projects if p.owner_id == user.id]
    elif scope == "shared":
        projects = [p for p in projects if p.share]
    draft_rows = proj_svc.list_drafts(db, user)
    recovered = False
    for d in draft_rows:
        recovered = proj_svc.recover_stale_confirm(db, d, commit=False) or recovered
    if recovered:
        db.commit()
    drafts = [{
        "id": d.id, "kind": d.kind, "project_id": d.project_id, "values": d.values,
        "ready": proj_svc.draft_dto(d, None, None, None)["ready"] if d.kind == "new" else False,
    } for d in draft_rows]
    return {"projects": [proj_svc.project_dto(db, p, user, with_messages=False) for p in projects], "drafts": drafts}


@router.post("/projects/chat-drafts")
def create_draft(body: DraftCreateBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    d = proj_svc.create_draft(db, user, body.kind, body.project_id)
    db.commit()
    return _draft_response(db, user, d, request.app.state.settings)


@router.get("/projects/chat-drafts/{draft_id}")
def get_draft(draft_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    d = _get_draft(db, user, draft_id)
    return _draft_response(db, user, d, request.app.state.settings)


@router.get("/projects/chat-drafts/{draft_id}/export")
def draft_chat_export(
    draft_id: int, format: str = "markdown",
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """导出项目草稿对话为 Markdown（仅草稿所有者可导出）。"""
    from app.services import chat_export

    return chat_export.export_draft_chat(db, user, draft_id, export_format=format)


@router.get("/projects/chat-drafts/{draft_id}/llm-requests")
def draft_llm_requests(
    draft_id: int,
    message_id: int | None = None,
    latest: int = 0,
    kind: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """查询项目草稿对话（对话式项目草稿 / 配置对话）的 LLM 请求日志（提示词出处、请求体、响应、重试与耗时）。

    草稿消息保存在 ConversationDraft.messages JSON 列表中（没有数据库主键），
    message_id 即该列表中消息的 0 基下标（与 GET 草稿返回的 messages 数组下标一致）。
    仅草稿所有者可查询，他人草稿或越界下标返回 404。

    - kind 指定时（如 compaction）按类型返回该草稿全部日志；
    - message_id 指定时：用户消息（role=user，或用户对 ask_user 的回答 tool 消息）按其下标取
      message_id 等于该下标的日志；助手 / 其他消息按它之前最近一条用户输入所属轮次
      （ChatTurn.user_message_id == 前一条用户输入下标的最新草稿轮次）取日志；
    - 否则返回最新一轮草稿对话（latest / 默认）的请求日志。
    """
    from app.services import llm_trace

    d = _get_draft(db, user, draft_id)
    hub_active = chat_runtime.hub.is_active(("draft", d.id))
    if kind:
        requests = llm_trace.list_requests(db, scope_type="draft", scope_id=d.id, kind=kind)
        active = hub_active or any(r.get("status") == "running" for r in requests)
        return {"requests": requests, "turn_id": None, "message_id": None, "active": active}
    msgs = d.messages if isinstance(d.messages, list) else []
    if message_id is not None:
        if message_id < 0 or message_id >= len(msgs) or not isinstance(msgs[message_id], dict):
            raise HTTPException(status_code=404, detail="消息不存在")
        msg = msgs[message_id]
        requests: list[dict] = []
        turn_id = None
        if llm_trace.draft_is_user_input(msg):
            requests = llm_trace.list_requests(
                db, scope_type="draft", scope_id=d.id, kind="chat", message_id=message_id,
            )
            turn_id = next((r.get("turn_id") for r in requests if r.get("turn_id") is not None), None)
            if turn_id is None:
                turn = db.scalar(
                    select(ChatTurn).where(
                        ChatTurn.kind == "draft", ChatTurn.target_id == d.id,
                        ChatTurn.user_message_id == message_id,
                    ).order_by(ChatTurn.id.desc()).limit(1)
                )
                if turn is not None:
                    turn_id = turn.id
                    requests = llm_trace.list_requests(
                        db, scope_type="draft", scope_id=d.id, kind="chat", turn_id=turn.id,
                    )
        else:
            prev_idx = llm_trace.draft_last_user_input_index(msgs, before=message_id)
            if prev_idx is not None:
                turn = db.scalar(
                    select(ChatTurn).where(
                        ChatTurn.kind == "draft", ChatTurn.target_id == d.id,
                        ChatTurn.user_message_id == prev_idx,
                    ).order_by(ChatTurn.id.desc()).limit(1)
                )
                if turn is not None:
                    turn_id = turn.id
                    requests = llm_trace.list_requests(
                        db, scope_type="draft", scope_id=d.id, kind="chat", turn_id=turn.id,
                    )
                else:
                    requests = llm_trace.list_requests(
                        db, scope_type="draft", scope_id=d.id, kind="chat", message_id=prev_idx,
                    )
                    turn_id = next((r.get("turn_id") for r in requests if r.get("turn_id") is not None), None)
        active = hub_active or any(r.get("status") == "running" for r in requests)
        return {"requests": requests, "turn_id": turn_id, "message_id": message_id, "active": active}
    data = llm_trace.latest_turn_requests(db, scope_type="draft", scope_id=d.id, kind="chat")
    requests = data.get("requests") or []
    active = hub_active or any(r.get("status") == "running" for r in requests)
    return {
        "requests": requests, "turn_id": data.get("turn_id"),
        "message_id": data.get("message_id"), "active": active,
    }


@router.post("/projects/chat-drafts/{draft_id}/contract/validate")
def validate_draft_contract(draft_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """按草稿绑定的训练 / 测试环境校验训练契约，结果落库到 draft.contract 并返回逐项结果。"""
    from app.services import agent as agent_svc

    d = _get_draft(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    _ok, _summary, payload = agent_svc.validate_draft_contract(db, d, request.app.state.settings)
    d.contract = payload
    db.add(AuditLog(
        firm_id=user.firm_id, user_id=user.id, action="draft.contract.validate",
        detail={"draft_id": d.id, "ok": payload.get("ok"), "env_id": d.env_id, "test_env_id": d.test_env_id},
    ))
    db.commit()
    return payload


@router.post("/projects/chat-drafts/{draft_id}/compact")
def compact_draft(draft_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """手动压缩较早的对话消息：把 summary_upto 之前的消息折叠进 context_summary，原文仍保留在 draft.messages。"""
    from app.providers.llm import LLMError
    from app.services import agent as agent_svc

    d = _get_draft(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    if chat_runtime.hub.is_active(("draft", d.id)):
        raise HTTPException(status_code=409, detail="正在生成中，请稍后压缩")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    client = agent_svc.get_agent_client(db, user.id, settings, transport, timeout=20.0, max_retries=0, role="compaction")
    if not client:
        raise HTTPException(status_code=409, detail="未配置可用的模型，无法压缩对话上下文")
    _llm, _cfg, opts = client
    keep = max(2, int(opts["compact_keep_messages"]))
    from app.services import llm_trace

    log_session_factory = llm_trace.session_factory_for(db)

    def _compact_observer(compaction_llm, prompt, folded_lines, prev_summary, pending_lines):
        segs = llm_trace.build_draft_compaction_segments(
            prompt=prompt, system_text=agent_svc.COMPACT_SYSTEM, prev_summary=prev_summary,
            pending_lines=pending_lines, folded_lines=folded_lines, draft_kind=str(d.kind or ""),
        )
        c_base = str(getattr(compaction_llm, "base_url", "") or getattr(_cfg, "base_url", "") or "")
        rec = llm_trace.RequestRecorder(
            log_session_factory, None, firm_id=d.firm_id, scope_type=llm_trace.DRAFT_SCOPE,
            scope_id=d.id, kind="compaction", message_id=None, turn_id=None, round_no=1,
            prompt_segments=segs, user_id=user.id,
            model=str(getattr(compaction_llm, "model", "") or getattr(_cfg, "model", "") or ""),
            provider=agent_svc.provider_name(c_base), base_url=c_base,
        )
        return rec.observer

    try:
        summary = agent_svc._compact_draft_history(
            db, user, d, settings, transport,
            keep_recent=keep,
            client=client,
            max_summary_tokens=min(700, max(200, int(opts["max_output_tokens"]) // 2)),
            observer_factory=_compact_observer,
        )
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=f"对话压缩失败：{exc.message}") from exc
    if summary is None:
        raise HTTPException(status_code=409, detail=f"没有可压缩的较早消息（至少保留最近 {keep} 条）")
    db.add(AuditLog(
        firm_id=user.firm_id, user_id=user.id, action="draft.compact",
        detail={"draft_id": d.id, "summary_upto": int(d.summary_upto or 0)},
    ))
    db.commit()
    res = _draft_response(db, user, d, settings)
    res["compacted"] = True
    return res


@router.post("/projects/chat-drafts/{draft_id}/messages")
def draft_message(draft_id: int, body: MessageBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    d = _get_draft(db, user, draft_id)
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    res = proj_svc.send_message(
        db, user, d.id, body.text,
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
        attachments=attachments,
    )
    db.commit()
    return res


@router.post("/projects/chat-drafts/{draft_id}/messages/stream")
def draft_message_stream(draft_id: int, body: StreamMessageBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """流式对话：SSE 逐段推送 text / tool_call / tool_result / compaction / user_message / question / done / error。
    生成在后台线程中执行，与 HTTP 连接解耦（刷新/断开后继续并落库）；回合进行中再发送文本消息会排队，
    在下一次模型请求前作为用户消息带上。"""
    from app.services import agent as agent_svc

    d = _get_draft(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    text = (body.text or "").strip()
    answer = body.answer
    question_id = body.question_id
    if answer is None and not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    if attachments and answer is not None:
        raise HTTPException(status_code=422, detail="回答提问时不能附带附件")
    key = ("draft", d.id)
    existing = chat_runtime.hub.get(key)
    if existing is not None and not existing.is_closed():
        if text:
            try:
                # 先在草稿消息里登记「排队中」占位（刷新后可见，可撤回），再放入内存队列
                msgs = list(d.messages or [])
                placeholder: dict = {"role": "user", "content": text, "status": "queued"}
                if attachments:
                    placeholder["attachments"] = attachments
                msgs.append(placeholder)
                d.messages = msgs
                db.commit()
            except Exception:  # noqa: BLE001 占位登记失败不阻断排队，内存队列仍生效
                db.rollback()
            chat_turns.queue_message(
                request.app.state.session_factory, "draft", d.id, text, attachments=attachments or None,
            )
            ok, _queued = existing.enqueue(text, attachments=attachments or None)
            if ok:
                return chat_runtime.sse_response(existing)
        else:
            raise HTTPException(status_code=409, detail="正在生成中，请稍候再回答")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if agent_svc.agent_roles_enabled(settings):
        # 流式响应开始前先校验配置，未配置时直接返回 409 JSON 而不是 SSE 错误
        cfg = agent_svc._cfg(db, user.id)
        missing = agent_svc.missing_config_detail(cfg, agent_svc.resolve_options(cfg, settings))
        if missing:
            raise HTTPException(status_code=409, detail=missing)
    ctx = {
        "app_state": request.app.state, "user_id": user.id, "draft_id": d.id,
        "settings": settings, "transport": transport,
    }
    rt, action = chat_runtime.hub.submit_or_enqueue(
        key, chat_runtime.draft_turn, ctx,
        lambda: {"text": text, "answer": answer, "question_id": question_id,
                 "attachments": attachments or None},
        enqueue_text=text if text else None,
    )
    if action == "busy":
        raise HTTPException(status_code=409, detail="正在生成中，请稍候再回答")
    return chat_runtime.sse_response(rt)


@router.post("/projects/chat-drafts/{draft_id}/stop")
def draft_stop(
    draft_id: int, request: Request, body: SimpleStopBody | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """停止进行中的草稿对话回合（幂等：无进行中回合返回 200 + active=false）。

    与协调者 stop 同构：记录停止原因并写审计；回合收尾时落 ``ChatTurn.status=stopped``、
    SSE 发 ``stopped`` 事件。停止时队列里尚未取用的消息被保留（不自动继续，用户可撤回或重新发送）。
    """
    d = _get_draft(db, user, draft_id)
    db.commit()
    info = _stop_info(body)
    active = chat_runtime.hub.request_stop(("draft", d.id), info)
    if active:
        db.add(AuditLog(
            firm_id=user.firm_id, user_id=user.id, action="draft.chat.stop",
            detail={"draft_id": d.id, **info},
        ))
        try:
            from app.services import quality as quality_svc
            quality_svc.record_event(
                db, kind="stop", firm_id=user.firm_id, user_id=user.id,
                target_type="draft", target_id=d.id,
                detail={"surface": "draft", **info},
            )
        except Exception:  # noqa: BLE001
            pass
        db.commit()
    return {"ok": True, "active": bool(active), "stopping": bool(active), **info}


@router.delete("/projects/chat-drafts/{draft_id}/messages/{message_id}/queue")
def draft_message_queue_cancel(
    draft_id: int, message_id: int, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """撤回尚在内存队列里的草稿排队消息。message_id 为草稿消息下标（0 基）。

    仅当该消息仍在队列中（未被 drain 进当前 LLM 请求）时可撤回：从队列与 draft.messages 移除并返回
    ``{"cancelled": true}``；已被消费返回 409，消息不存在返回 404。
    """
    d = _get_draft(db, user, draft_id)
    rt = chat_runtime.hub.get(("draft", d.id))
    msgs = d.messages if isinstance(d.messages, list) else []
    if message_id < 0 or message_id >= len(msgs) or not isinstance(msgs[message_id], dict):
        raise HTTPException(status_code=404, detail="消息不存在")
    msg = msgs[message_id]
    if str(msg.get("role") or "") != "user":
        raise HTTPException(status_code=422, detail="仅支持撤回用户消息")
    text = str(msg.get("content") or "")
    if rt is None or rt.is_closed():
        raise HTTPException(status_code=409, detail="消息已进入本轮请求，无法撤回")
    if not rt.cancel_queued(text=text):
        # 再确认一次该消息是否仍在内存队列里（已 drain 进当前请求 / 已发送）
        if any(str(e.get("text") or "").strip() == text.strip() for e in rt.pending_entries_snapshot()):
            raise HTTPException(status_code=409, detail="消息已进入本轮请求，无法撤回")
        raise HTTPException(status_code=409, detail="消息已进入本轮请求，无法撤回")
    # 落库状态置为 cancelled（保留记录便于前端回显「已撤回」），并从 draft.messages 移除未发送占位
    msgs = list(msgs)
    msgs.pop(message_id)
    d.messages = msgs
    chat_turns.cancel_queued_event(request.app.state.session_factory, "draft", d.id, text)
    db.commit()
    return {"ok": True, "cancelled": True, "id": message_id, "status": "cancelled"}


@router.post("/projects/chat-drafts/{draft_id}/messages/{message_id}/edit-resend")
def draft_message_edit_resend(
    draft_id: int, message_id: int, body: MessageBody, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """编辑最后一条用户消息并重新生成：更新内容、删除其后的消息与旧请求日志，再启动新一轮草稿回合。

    message_id 为 draft.messages 的 0 基下标；仅 role=user 且之后没有更新用户消息时可编辑。
    新轮次复用该消息（不重复插入用户消息），返回与 messages/stream 相同格式的 SSE。
    """
    from app.services import agent as agent_svc

    d = _get_draft(db, user, draft_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    msgs = list(d.messages or [])
    if message_id < 0 or message_id >= len(msgs) or not isinstance(msgs[message_id], dict):
        raise HTTPException(status_code=404, detail="消息不存在")
    msg = msgs[message_id]
    if str(msg.get("role") or "") != "user":
        raise HTTPException(status_code=422, detail="仅支持编辑用户消息")
    active_rt = chat_runtime.hub.get(("draft", d.id))
    if active_rt is not None and not active_rt.is_closed():
        raise HTTPException(status_code=409, detail="正在生成中，无法编辑")
    if any(isinstance(m, dict) and m.get("role") == "user" for m in msgs[message_id + 1:]):
        raise HTTPException(status_code=409, detail="仅支持编辑最后一条用户消息")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if agent_svc.agent_roles_enabled(settings):
        cfg = agent_svc._cfg(db, user.id)
        missing = agent_svc.missing_config_detail(cfg, agent_svc.resolve_options(cfg, settings))
        if missing:
            raise HTTPException(status_code=409, detail=missing)
    edit_attachments = _resolve_attachments(db, user, body.attachments) if body.attachments is not None else None
    edited = dict(msg)
    edited["content"] = text
    edited.pop("status", None)
    if edit_attachments is not None:
        if edit_attachments:
            edited["attachments"] = edit_attachments
        else:
            edited.pop("attachments", None)
    # 更新该用户消息内容，删除其后的助手回复 / 工具调用与结果，并清掉基于旧回复的待回答问题
    d.messages = [dict(m) if isinstance(m, dict) else m for m in msgs[:message_id]] + [edited]
    d.pending_question = None
    turn_ids = list(db.scalars(
        select(ChatTurn.id).where(
            ChatTurn.kind == "draft", ChatTurn.target_id == d.id,
            ChatTurn.user_message_id == message_id,
        )
    ).all())
    log_filters = [LLMRequestLog.message_id == message_id]
    if turn_ids:
        log_filters.append(LLMRequestLog.turn_id.in_(turn_ids))
    db.execute(
        delete(LLMRequestLog).where(
            LLMRequestLog.scope_type == "draft", LLMRequestLog.scope_id == d.id,
            or_(*log_filters),
        )
    )
    try:
        from app.services import quality as quality_svc
        quality_svc.record_event(
            db, kind="edit_resend", firm_id=d.firm_id, user_id=user.id,
            project_id=d.project_id, target_type="draft_message", target_id=message_id,
            detail={"surface": "draft"},
        )
    except Exception:  # noqa: BLE001 质量信号失败不影响对话
        pass
    db.commit()
    ctx = {
        "app_state": request.app.state, "user_id": user.id, "draft_id": d.id,
        "settings": settings, "transport": transport,
    }
    rt, action = chat_runtime.hub.submit_or_enqueue(
        ("draft", d.id), chat_runtime.draft_turn, ctx,
        lambda: {
            "text": text, "answer": None, "question_id": None, "edit_message_id": message_id,
            "edit_attachments": edit_attachments,
        },
    )
    if action == "busy":
        raise HTTPException(status_code=409, detail="正在生成中，请稍候再回答")
    return chat_runtime.sse_response(rt)


@router.post("/projects/chat-drafts/{draft_id}/messages/queue")
def draft_message_queue(draft_id: int, body: MessageBody, request: Request,
                        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """回合进行中排队一条用户消息；没有进行中的回合时不排队并返回 active=false（前端回退到普通流式请求）。"""
    d = _get_draft(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    rt = chat_runtime.hub.get(("draft", d.id))
    if rt is None or rt.is_closed():
        return {"ok": True, "active": False, "queued": 0}
    # 先在草稿消息里登记「排队中」占位（刷新后可见，可撤回），再放入内存队列
    msgs = list(d.messages or [])
    placeholder: dict = {"role": "user", "content": text, "status": "queued"}
    if attachments:
        placeholder["attachments"] = attachments
    msgs.append(placeholder)
    d.messages = msgs
    db.commit()
    index = len(msgs) - 1
    chat_turns.queue_message(
        request.app.state.session_factory, "draft", d.id, text, attachments=attachments or None,
    )
    active, queued = rt.enqueue(text, attachments=attachments or None)
    if not active:
        # 回合刚好结束：撤掉未发送占位；排队事件保留为中断轮次的可恢复排队消息
        msgs = list(d.messages or [])
        if index < len(msgs) and isinstance(msgs[index], dict) and msgs[index].get("status") == "queued":
            msgs.pop(index)
            d.messages = msgs
            db.commit()
    return {"ok": True, "active": active, "queued": queued}


@router.get("/projects/chat-drafts/{draft_id}/stream")
def draft_stream_reconnect(draft_id: int, request: Request, user: User = Depends(get_current_user),
                           db: Session = Depends(get_db)):
    """重新连接后台回合：进程重启后回放数据库事件并接续；空闲时返回单个 idle 事件。"""
    d = _get_draft(db, user, draft_id)
    return chat_runtime.reconnect_response(request.app.state, "draft", d.id)


@router.delete("/projects/chat-drafts/{draft_id}")
def delete_draft(draft_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    res = proj_svc.delete_draft(db, user, draft_id)
    db.commit()
    return res


@router.put("/projects/chat-drafts/{draft_id}/rows")
def draft_rows(draft_id: int, body: RowsBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    res = proj_svc.update_draft_rows(db, user, draft_id, body.rows)
    db.commit()
    return res


@router.post("/projects/chat-drafts/{draft_id}/tests")
def draft_tests(draft_id: int, body: TestBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    res = proj_svc.add_draft_test(db, user, draft_id, body.name, body.path, body.description, body.kind)
    db.commit()
    return res


@router.post("/projects/chat-drafts/{draft_id}/confirm")
def draft_confirm(
    draft_id: int, body: ConfirmBody, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    d = _get_draft(db, user, draft_id)
    if d.status == "confirmed":
        return {"status": "confirmed", "draft_id": draft_id, "confirm_project_id": d.project_id}
    if not all(d.values):
        raise HTTPException(status_code=422, detail="项目档案尚未补齐")
    ctx = {"档案": d.values, "目录": d.rows, "测试": d.tests, "消息": "确认创建/修改项目"}
    brief = body.brief or prompts.build_prompt(db, user.id, 1 if d.kind == "modify" else 0, ctx)
    return proj_svc.start_confirm_draft(
        request.app.state, user, draft_id, brief=brief, settings=request.app.state.settings,
    )


@router.post("/projects/{project_id}/modify-drafts")
def create_modify_draft(project_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    proj_svc.get_owned_project(db, user, project_id)
    # 同一项目已有未完成的修改草稿时直接复用，避免重复点击产生多条草稿
    existing = db.scalar(
        select(ConversationDraft)
        .where(
            ConversationDraft.user_id == user.id,
            ConversationDraft.kind == "modify",
            ConversationDraft.project_id == project_id,
            ConversationDraft.status.in_(("draft", "confirming")),
        )
        .order_by(ConversationDraft.id.desc())
    )
    if existing is not None:
        return _draft_response(db, user, existing, request.app.state.settings)
    d = proj_svc.create_draft(db, user, "modify", project_id)
    db.commit()
    return _draft_response(db, user, d, request.app.state.settings)


@router.get("/projects/{project_id}")
def get_project(project_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    p = proj_svc.get_project_or_404(db, user, project_id)
    return proj_svc.project_dto(db, p, user)


@router.get("/projects/{project_id}/strategy")
def get_project_strategy(
    project_id: int, goal_id: int,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """目标研究战略总览（最新战略、历史与该目标停滞统计）；共享项目成员可读。goal_id 必填。"""
    from app.services import research_director

    return research_director.project_strategy_overview(db, user, project_id, goal_id=goal_id)


@router.post("/projects/{project_id}/strategy/generate")
def generate_project_strategy(
    project_id: int, request: Request, body: StrategyGenerateBody,
    user: User = Depends(get_current_user),
):
    """异步生成目标研究战略：立即返回任务状态，前端轮询 /strategy/status。请求体需提供 goal_id。"""
    from app.services import research_director

    return research_director.start_strategy_async(
        request.app.state,
        user,
        project_id,
        request.app.state.settings,
        goal_id=body.goal_id,
        transport=getattr(request.app.state, "llm_transport", None),
    )


@router.get("/projects/{project_id}/strategy/status")
def project_strategy_status(
    project_id: int, goal_id: int,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    from app.services import research_director

    project = proj_svc.get_project_or_404(db, user, project_id)
    research_director.get_project_goal_or_404(db, project, goal_id)
    return research_director.strategy_job_status(project_id, goal_id)


@router.get("/projects/{project_id}/director/messages")
def director_messages(
    project_id: int, request: Request, goal_id: int | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """项目级模型训练专家对话记录与状态；共享项目成员可读，仅所有者可发送。"""
    from app.services import research_director_chat as director_chat

    res = director_chat.list_messages(
        db, user, project_id, settings=request.app.state.settings, goal_id=goal_id,
    )
    res["generating"] = chat_runtime.hub.is_active(("director", project_id))
    return res


@router.get("/projects/{project_id}/director-chat/export")
def director_chat_export(
    project_id: int, format: str = "markdown",
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """导出项目模型训练专家对话为 Markdown（仅项目所有者可导出）。"""
    from app.services import chat_export

    return chat_export.export_director_chat(db, user, project_id, export_format=format)


@router.post("/projects/{project_id}/director-chat/compact")
def director_compact(project_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """手动压缩模型训练专家对话：强制折叠最近保留条数之外的较早消息并持久化滚动摘要。"""
    from app.providers.llm import LLMError
    from app.services import research_director_chat as director_chat

    project = proj_svc.get_owned_project(db, user, project_id)
    try:
        compression = director_chat.compact_chat(
            db, user, project.id, request.app.state.settings,
            getattr(request.app.state, "llm_transport", None),
        )
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=f"对话压缩失败：{exc.message}") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if compression.get("compacted"):
        db.add(AuditLog(
            firm_id=project.firm_id, user_id=user.id, action="project.director_chat.compact",
            detail={
                "project_id": project.id, "dropped_messages": compression.get("dropped_messages"),
                "kept_messages": compression.get("kept_messages"), "covered_id": compression.get("covered_id"),
                "mode": compression.get("mode"),
            },
        ))
        db.commit()
    return {"compression": compression}


@router.get("/projects/{project_id}/director-chat/summary")
def director_chat_summary(
    project_id: int,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """查看项目模型训练专家对话当前持久化的滚动摘要（仅项目所有者可查看）。"""
    from app.services import history_compaction

    project = proj_svc.get_owned_project(db, user, project_id)
    return history_compaction.summary_view(db, "director", project.id)


@router.post("/projects/{project_id}/director/messages/queue")
def director_message_queue(project_id: int, body: MessageBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """回合进行中排队一条用户消息；没有进行中的回合时不排队并返回 active=false。"""
    project = proj_svc.get_owned_project(db, user, project_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    rt = chat_runtime.hub.get(("director", project.id))
    if rt is None or rt.is_closed():
        return {"ok": True, "active": False, "queued": 0}
    msg = ProjectDirectorMessage(
        firm_id=project.firm_id, project_id=project.id, user_id=user.id,
        role="user", content=text, status="queued", attachments=attachments or None,
    )
    db.add(msg)
    db.commit()
    active, queued = rt.enqueue(text, msg.id, attachments=attachments or None)
    if not active:
        msg.status = ""
        db.commit()
    return {"ok": True, "active": active, "queued": queued}


@router.post("/projects/{project_id}/director-chat/stop")
def director_chat_stop(
    project_id: int, request: Request, body: SimpleStopBody | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """停止进行中的项目级模型训练专家回合（幂等：无进行中回合返回 200 + active=false）。"""
    project = proj_svc.get_owned_project(db, user, project_id)
    db.commit()
    info = _stop_info(body)
    active = chat_runtime.hub.request_stop(("director", project.id), info)
    if active:
        db.add(AuditLog(
            firm_id=project.firm_id, user_id=user.id, action="project.director_chat.stop",
            detail={"project_id": project.id, **info},
        ))
        try:
            from app.services import quality as quality_svc
            quality_svc.record_event(
                db, kind="stop", firm_id=project.firm_id, user_id=user.id,
                project_id=project.id, target_type="director", target_id=project.id,
                detail={"surface": "director", **info},
            )
        except Exception:  # noqa: BLE001
            pass
        db.commit()
    return {"ok": True, "active": bool(active), "stopping": bool(active), **info}


@router.delete("/projects/{project_id}/director/messages/{message_id}/queue")
def director_message_queue_cancel(
    project_id: int, message_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """撤回尚在内存队列里的模型训练专家对话排队消息（仅 status=queued 且未被取用的消息可撤回）。"""
    project = proj_svc.get_owned_project(db, user, project_id)
    msg = db.get(ProjectDirectorMessage, message_id)
    if msg is None or msg.project_id != project.id:
        raise HTTPException(status_code=404, detail="消息不存在")
    if msg.role != "user":
        raise HTTPException(status_code=422, detail="仅支持撤回用户消息")
    current = str(msg.status or "")
    if current != "queued":
        status = f"（当前状态：{current}）" if current else ""
        raise HTTPException(status_code=409, detail=f"消息已进入本轮请求，无法撤回{status}")
    rt = chat_runtime.hub.get(("director", project.id))
    if rt is None or rt.is_closed() or not rt.cancel_queued(msg_id=msg.id):
        raise HTTPException(status_code=409, detail="消息已进入本轮请求，无法撤回")
    msg.status = "cancelled"
    db.commit()
    return {"ok": True, "cancelled": True, "id": msg.id, "status": "cancelled"}


@router.get("/projects/{project_id}/director/stream")
def director_stream_reconnect(project_id: int, request: Request, user: User = Depends(get_current_user),
                              db: Session = Depends(get_db)):
    """重新连接模型训练专家回合：进程重启后回放数据库事件并接续；空闲时返回 idle。"""
    project = proj_svc.get_owned_project(db, user, project_id)
    return chat_runtime.reconnect_response(request.app.state, "director", project.id)


@router.post("/projects/{project_id}/director/messages/stream")
def director_message_stream(project_id: int, body: MessageBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """与项目级模型训练专家对话：SSE 逐段推送 text / tool_call / tool_result / user_message / done / error。
    生成在后台线程中执行（刷新/断开后继续），回合进行中再发送的消息会排队并在下一次模型请求前带上。"""
    from app.services import agent as agent_svc

    project = proj_svc.get_owned_project(db, user, project_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if not agent_svc.agent_roles_enabled(settings):
        raise HTTPException(status_code=409, detail="AGENT_NOT_CONFIGURED: 未启用 Agent 模型")
    cfg = agent_svc._cfg(db, project.owner_id)
    missing = agent_svc.missing_config_detail(cfg, agent_svc.resolve_options(cfg, settings))
    if missing:
        raise HTTPException(status_code=409, detail=missing)
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    ctx = {
        "app_state": request.app.state, "user_id": user.id, "project_id": project.id,
        "goal_id": body.goal_id, "settings": settings, "transport": transport,
    }
    active_rt = chat_runtime.hub.get(("director", project.id))
    if active_rt is not None and not active_rt.is_closed():
        msg = ProjectDirectorMessage(
            firm_id=project.firm_id, project_id=project.id, user_id=user.id,
            role="user", content=text, status="queued", attachments=attachments or None,
        )
        db.add(msg)
        db.commit()
        ok, _queued = active_rt.enqueue(text, msg.id, attachments=attachments or None)
        if ok:
            return chat_runtime.sse_response(active_rt)
    rt, _action = chat_runtime.hub.submit_or_enqueue(
        ("director", project.id), chat_runtime.director_turn, ctx,
        lambda: chat_runtime.director_initial_params(project.id, text, body.goal_id, attachments=attachments or None),
        enqueue_text=text,
    )
    return chat_runtime.sse_response(rt)


@router.post("/projects/{project_id}/director/messages/{message_id}/edit-resend")
def director_message_edit_resend(
    project_id: int, message_id: int, body: MessageBody, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """编辑最后一条用户消息并重新生成：更新内容、删除其后的助手回复与旧请求日志，再启动新一轮。

    项目级对话中的消息不按目标归属（goal_id 只表示当前查看目标），因此「最后一条用户消息」
    在整个项目范围内判断；body.goal_id 仅作为新一轮的当前查看目标传入。
    """
    from app.services import agent as agent_svc

    project = proj_svc.get_owned_project(db, user, project_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    msg = db.get(ProjectDirectorMessage, message_id)
    if msg is None or msg.project_id != project.id:
        raise HTTPException(status_code=404, detail="消息不存在")
    if msg.role != "user":
        raise HTTPException(status_code=422, detail="仅支持编辑用户消息")
    active_rt = chat_runtime.hub.get(("director", project.id))
    if active_rt is not None and not active_rt.is_closed():
        raise HTTPException(status_code=409, detail="正在生成中，无法编辑")
    later_user = db.scalar(
        select(ProjectDirectorMessage.id).where(
            ProjectDirectorMessage.project_id == project.id, ProjectDirectorMessage.role == "user",
            ProjectDirectorMessage.id > msg.id,
        ).limit(1)
    )
    if later_user is not None:
        raise HTTPException(status_code=409, detail="仅支持编辑最后一条用户消息")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if not agent_svc.agent_roles_enabled(settings):
        raise HTTPException(status_code=409, detail="AGENT_NOT_CONFIGURED: 未启用 Agent 模型")
    cfg = agent_svc._cfg(db, project.owner_id)
    missing = agent_svc.missing_config_detail(cfg, agent_svc.resolve_options(cfg, settings))
    if missing:
        raise HTTPException(status_code=409, detail=missing)
    edit_attachments = _resolve_attachments(db, user, body.attachments) if body.attachments is not None else None
    msg.content = text
    msg.status = "running"
    if edit_attachments is not None:
        msg.attachments = edit_attachments or None
    effective_attachments = list(msg.attachments or []) or None
    db.execute(
        delete(ProjectDirectorMessage).where(
            ProjectDirectorMessage.project_id == project.id, ProjectDirectorMessage.id > msg.id,
            ProjectDirectorMessage.role != "user",
        )
    )
    turn_ids = list(db.scalars(
        select(ChatTurn.id).where(
            ChatTurn.kind == "director", ChatTurn.target_id == project.id,
            ChatTurn.user_message_id == msg.id,
        )
    ).all())
    log_filters = [LLMRequestLog.message_id == msg.id]
    if turn_ids:
        log_filters.append(LLMRequestLog.turn_id.in_(turn_ids))
    db.execute(
        delete(LLMRequestLog).where(
            LLMRequestLog.scope_type == "director", LLMRequestLog.scope_id == project.id,
            or_(*log_filters),
        )
    )
    try:
        from app.services import quality as quality_svc
        quality_svc.record_event(
            db, kind="edit_resend", firm_id=project.firm_id, user_id=user.id,
            project_id=project.id, target_type="director_message", target_id=msg.id,
            detail={"surface": "director"},
        )
    except Exception:  # noqa: BLE001 质量信号失败不影响对话
        pass
    db.commit()
    ctx = {
        "app_state": request.app.state, "user_id": user.id, "project_id": project.id,
        "goal_id": body.goal_id, "settings": settings, "transport": transport,
    }
    rt, _action = chat_runtime.hub.submit_or_enqueue(
        ("director", project.id), chat_runtime.director_turn, ctx,
        lambda: {
            "text": text, "tokens": [], "edit_message_id": msg.id, "goal_id": body.goal_id,
            "attachments": effective_attachments,
        },
    )
    return chat_runtime.sse_response(rt)


@router.get("/projects/{project_id}/director/llm-requests")
def director_llm_requests(
    project_id: int,
    message_id: int | None = None,
    latest: int = 0,
    kind: str | None = None,
    goal_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """查询项目模型训练专家对话的 LLM 请求日志（提示词出处、请求体、响应、重试与耗时）。

    项目级对话的消息与请求日志不按目标归属：``goal_id`` 仅为与前端调用保持参数兼容而接受，
    不参与过滤（当前查看目标只影响该轮提示词上下文，不改变日志归属）。

    - kind 指定时（如 chat / compaction）按类型返回该项目的全部日志。
    - message_id 指定时：用户消息按其 id（或所属轮次）取日志；助手消息按其 turn_id（或上一条
      用户消息所属轮次）取日志。
    - 否则返回最新一轮对话（latest / 默认）的请求日志。
    """
    from app.services import llm_trace

    project = proj_svc.get_owned_project(db, user, project_id)
    hub_active = chat_runtime.hub.is_active(("director", project.id))
    if kind:
        requests = llm_trace.list_requests(db, scope_type="director", scope_id=project.id, kind=kind)
        return {"requests": requests, "turn_id": None, "message_id": None, "active": False}
    if message_id is not None:
        msg = db.get(ProjectDirectorMessage, message_id)
        if msg is None or msg.project_id != project.id:
            raise HTTPException(status_code=404, detail="消息不存在")
        turn_id = None
        requests: list[dict] = []
        if msg.role == "user":
            requests = llm_trace.list_requests(
                db, scope_type="director", scope_id=project.id, kind="chat", message_id=msg.id,
            )
            if requests:
                turn_id = next((r.get("turn_id") for r in requests if r.get("turn_id")), None)
            else:
                turn = db.scalar(
                    select(ChatTurn).where(
                        ChatTurn.kind == "director", ChatTurn.target_id == project.id,
                        ChatTurn.user_message_id == msg.id,
                    ).order_by(ChatTurn.id.desc()).limit(1)
                )
                if turn is not None:
                    turn_id = turn.id
                    requests = llm_trace.list_requests(
                        db, scope_type="director", scope_id=project.id, kind="chat", turn_id=turn.id,
                    )
        else:
            turn_id = msg.turn_id
            if turn_id is None:
                prev_user_id = db.scalar(
                    select(func.max(ProjectDirectorMessage.id)).where(
                        ProjectDirectorMessage.project_id == project.id,
                        ProjectDirectorMessage.role == "user", ProjectDirectorMessage.id < msg.id,
                    )
                )
                if prev_user_id is not None:
                    turn = db.scalar(
                        select(ChatTurn).where(
                            ChatTurn.kind == "director", ChatTurn.target_id == project.id,
                            ChatTurn.user_message_id == prev_user_id,
                        ).order_by(ChatTurn.id.desc()).limit(1)
                    )
                    turn_id = turn.id if turn is not None else None
            if turn_id is not None:
                requests = llm_trace.list_requests(
                    db, scope_type="director", scope_id=project.id, kind="chat", turn_id=turn_id,
                )
        active = hub_active or any(r.get("status") == "running" for r in requests)
        return {"requests": requests, "turn_id": turn_id, "message_id": msg.id, "active": active}
    data = llm_trace.latest_turn_requests(db, scope_type="director", scope_id=project.id, kind="chat")
    requests = data.get("requests") or []
    active = hub_active or any(r.get("status") == "running" for r in requests)
    return {
        "requests": requests, "turn_id": data.get("turn_id"),
        "message_id": data.get("message_id"), "active": active,
    }


@router.put("/projects/{project_id}/run-command")
def set_project_run_command(project_id: int, body: RunCommandBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return proj_svc.set_project_run_command(db, user, project_id, body.command)


@router.patch("/projects/{project_id}/share")
def share_project(project_id: int, body: ShareBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return proj_svc.set_share(db, user, project_id, body.share)


@router.put("/projects/{project_id}/datasets")
def update_dataset(
    project_id: int, body: RowsBody, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    return proj_svc.update_dataset(db, user, project_id, body.rows, settings=request.app.state.settings)


@router.put("/projects/{project_id}/profile")
def update_profile(project_id: int, body: ProfileBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return proj_svc.update_profile(db, user, project_id, body.values, brief=body.brief)


@router.post("/projects/{project_id}/contract/validate")
def validate_project_contract(project_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """按项目绑定的训练 / 测试环境校验训练契约，返回逐项结果并落库到 project.contract（仅项目属主）。"""
    project = proj_svc.get_owned_project(db, user, project_id)
    result = contract_svc.validate_project_contract(db, project, request.app.state.settings)
    db.add(AuditLog(
        firm_id=user.firm_id, user_id=user.id, action="project.contract.validate",
        detail={"project_id": project.id, "ok": bool(result.get("ok")), "env_id": result.get("env_id")},
    ))
    db.commit()
    return result


@router.post("/projects/{project_id}/tests/check")
def check_project_tests(project_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return proj_svc.check_project_tests(db, user, project_id, request.app.state.settings)


@router.post("/projects/{project_id}/tests")
def append_test(project_id: int, body: TestBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return proj_svc.append_test(db, user, project_id, body.name, body.path, body.description, body.kind)


@router.put("/projects/{project_id}/tests/{index}/kind")
def update_test_kind(project_id: int, index: int, body: TestKindBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return proj_svc.update_test_kind(db, user, project_id, index, body.kind)


@router.delete("/projects/{project_id}/tests")
def delete_test(project_id: int, body: TestDeleteBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return proj_svc.delete_test(db, user, project_id, body.name, body.path)


@router.put("/projects/{project_id}/task-type")
def update_task_type(project_id: int, body: TaskTypeBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return proj_svc.update_task_type(db, user, project_id, body.task_type)


@router.post("/projects/{project_id}/messages")
def project_message(project_id: int, body: MessageBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return proj_svc.project_message(db, user, project_id, body.text)


# ---------- data breeding（数据繁衍） ----------
@router.get("/projects/{project_id}/breeding")
def get_breeding(project_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    project = proj_svc.get_project_or_404(db, user, project_id)
    return breeding_svc.breeding_view(db, project, user)


@router.put("/projects/{project_id}/breeding/config")
def put_breeding_config(
    project_id: int, body: BreedingConfigBody,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    cfg = breeding_svc.save_config(db, user, project_id, body.model_dump(exclude_unset=True))
    return {"config": cfg}


@router.post("/projects/{project_id}/breeding/tasks", status_code=201)
def start_breeding_task(
    project_id: int, body: BreedingTaskBody, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    payload = body.model_dump(exclude_unset=True)
    return breeding_svc.start_task(
        db, user, project_id, payload, settings=getattr(request.app.state, "settings", None),
    )


@router.get("/projects/{project_id}/breeding/tasks/{task_id}")
def get_breeding_task(project_id: int, task_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    task = breeding_svc.get_task(db, user, project_id, task_id)
    return breeding_svc.task_dto_for(db, task)


@router.post("/projects/{project_id}/breeding/tasks/{task_id}/cancel")
def cancel_breeding_task(
    project_id: int, task_id: int, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    return breeding_svc.cancel_task(
        db, user, project_id, task_id, settings=getattr(request.app.state, "settings", None),
    )


# ---------- goals & research ----------
def _goal_create_response(db: Session, user: User, goal) -> dict:
    """建目标 / 修订的响应：返回目标详情。"""
    return goal_svc.goal_detail(db, user, goal.id)


@router.post("/goals")
def create_goal(body: GoalBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal = goal_svc.create_goal(
        db, user, body.model_dump(),
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
    )
    return _goal_create_response(db, user, goal)


@router.post("/goals/{goal_id}/revise")
def revise_goal(goal_id: int, body: GoalBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal = goal_svc.create_goal(
        db, user, body.model_dump(), from_goal_id=goal_id,
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
    )
    return _goal_create_response(db, user, goal)


@router.get("/goals/{goal_id}")
def get_goal(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return goal_svc.goal_detail(db, user, goal_id)


@router.patch("/goals/{goal_id}")
def update_goal(goal_id: int, body: GoalUpdateBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """修改目标名称 / 指标值 / 条件；测试集选择锁定，与现状不一致时 422。"""
    return goal_svc.update_goal_meta(db, user, goal_id, body.model_dump(exclude_unset=True))


@router.post("/goals/{goal_id}/start")
def start_goal(goal_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal_svc.start_goal(
        db, user, goal_id,
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
    )
    return goal_svc.goal_detail(db, user, goal_id)


def _fresh_goal_detail(db: Session, user: User, goal_id: int) -> dict:
    """异步控制操作登记后返回详情：结束只读事务并重新读取，避免返回旧快照。"""
    db.rollback()
    db.expire_all()
    return goal_svc.goal_detail(db, user, goal_id)


@router.post("/goals/{goal_id}/pause")
def pause_goal(goal_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal_svc.pause_goal(
        db, user, goal_id,
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
        runtime=request.app.state,
    )
    return _fresh_goal_detail(db, user, goal_id)


@router.post("/goals/{goal_id}/resume")
def resume_goal(goal_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal_svc.resume_goal(
        db, user, goal_id,
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
        runtime=request.app.state,
    )
    return _fresh_goal_detail(db, user, goal_id)


@router.post("/goals/{goal_id}/terminate")
def terminate_goal(goal_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal_svc.terminate_goal(db, user, goal_id, runtime=request.app.state)
    return _fresh_goal_detail(db, user, goal_id)


@router.delete("/goals/{goal_id}")
def delete_goal(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return goal_svc.delete_goal(db, user, goal_id)


@router.post("/goals/{goal_id}/archive")
def archive_goal(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return goal_svc.archive_goal(db, user, goal_id)


class AskTimeoutBody(BaseModel):
    minutes: int | None = None


@router.put("/goals/{goal_id}/selfcheck")
def set_goal_selfcheck(goal_id: int, body: SelfcheckBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """开启/关闭目标的协调者 30 分钟自动自检。"""
    return goal_svc.set_selfcheck(db, user, goal_id, body.enabled)


@router.get("/goals/{goal_id}/ask-timeout/preview")
def preview_goal_ask_timeout(goal_id: int, minutes: int | None = None, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """预览提问超时后发给协调者的 Prompt（示例问题；不传 minutes 用目标当前生效值）。"""
    from app.services import ask_timeout

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    m = ask_timeout.effective_minutes(goal) if minutes is None else max(0, min(ask_timeout.ASK_TIMEOUT_MAX_MINUTES, int(minutes)))
    return {
        "minutes": m,
        "enabled": m > 0,
        "text": ask_timeout.preview_text(m) if m > 0 else "",
    }


@router.put("/goals/{goal_id}/ask-timeout")
def set_goal_ask_timeout(goal_id: int, body: AskTimeoutBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """设置协调者提问（ask_user）超时自动继续的分钟数：0 关闭，null 恢复默认 10。"""
    return goal_svc.set_ask_timeout(db, user, goal_id, body.minutes)


@router.get("/goals/{goal_id}/subagent-settings")
def get_subagent_settings(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """读取目标子 Agent 并发上限（生效值）与当前活跃子 Agent 数。"""
    return subagent_svc.settings_for_goal(db, user, goal_id)


@router.put("/goals/{goal_id}/subagent-settings")
def put_subagent_settings(goal_id: int, body: SubagentSettingsBody, user: User = Depends(get_current_user),
                          db: Session = Depends(get_db)):
    """设置目标子 Agent 并发上限：1–10 或 null（使用默认 3）。"""
    if "max_parallel" not in body.model_fields_set:
        raise HTTPException(status_code=422, detail="请提供 max_parallel（1 至 10 的整数或 null）")
    return subagent_svc.set_settings(db, user, goal_id, body.max_parallel)


@router.get("/goals/{goal_id}/subagents")
def list_goal_subagents(goal_id: int, limit: int = 50, user: User = Depends(get_current_user),
                        db: Session = Depends(get_db)):
    """列出目标的子 Agent（创建倒序）。"""
    return subagent_svc.list_for_goal(db, user, goal_id, limit)


@router.get("/goals/{goal_id}/subagents/{subagent_id}")
def get_goal_subagent(goal_id: int, subagent_id: int, user: User = Depends(get_current_user),
                      db: Session = Depends(get_db)):
    """子 Agent 详情（状态、摘要、错误、事件计数与最近事件时间）。"""
    return subagent_svc.detail_for_goal(db, user, goal_id, subagent_id)


@router.get("/goals/{goal_id}/subagents/{subagent_id}/events")
def get_goal_subagent_events(goal_id: int, subagent_id: int, after_seq: int = 0,
                             user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """增量查询子 Agent 事件（前端轮询用）。"""
    return subagent_svc.events_for_goal(db, user, goal_id, subagent_id, after_seq=after_seq)


@router.get("/goals/{goal_id}/subagents/{subagent_id}/export")
def export_goal_subagent(goal_id: int, subagent_id: int, format: str = "markdown",
                         user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """导出子 Agent 会话为 Markdown（权限口径与子 Agent 详情/事件接口一致）。"""
    from app.services import chat_export

    return chat_export.export_subagent_markdown(
        db, user, goal_id, subagent_id, export_format=format,
    )


@router.post("/goals/{goal_id}/subagents/{subagent_id}/stop")
def stop_goal_subagent(goal_id: int, subagent_id: int, user: User = Depends(get_current_user),
                       db: Session = Depends(get_db)):
    """单独停止子 Agent；已结束的幂等返回。停止后不会再写完成通知。"""
    return subagent_svc.stop_for_goal(db, user, goal_id, subagent_id)


@router.get("/goals/{goal_id}/subagents/{subagent_id}/llm-requests")
def get_goal_subagent_llm_requests(goal_id: int, subagent_id: int, message_id: int | None = None,
                                   latest: int = 0, kind: str | None = None,
                                   user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """查询子 Agent 的 LLM 请求日志（提示词出处、请求体、响应、重试与耗时）。

    权限口径与 /events、/export 一致（他人或不存在返回 404）。
    - kind 指定时按类型返回该子 Agent 全部日志；
    - message_id 指定时（子 Agent 事件 seq）：每轮请求归属到本轮首个输出事件（reasoning /
      text / tool_call）的 seq；其他事件回退到包含它的轮次（不大于该 seq 的最近请求目标，
      早于全部目标时取最早一轮）；
    - 否则（latest / 默认）返回最后一轮（round_no 最大）的日志。
    子 Agent 的任务由协调者派发（seq=1 的 user 事件），对话框没有用户输入消息，因此不提供编辑重发。
    """
    return subagent_svc.llm_requests_for_goal(
        db, user, goal_id, subagent_id, message_id=message_id, latest=latest, kind=kind,
    )


@router.patch("/goals/{goal_id}/concurrency")
def concurrency(goal_id: int, body: ConcurrencyBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    payload = {}
    if body.n is not None:
        payload["n"] = body.n
    elif body.delta is not None:
        payload["delta"] = body.delta
    else:
        raise HTTPException(status_code=422, detail="需提供 n 或 delta")
    if body.device is not None:
        payload["device"] = body.device
    goal_svc.adjust_concurrency(
        db, user, goal_id, payload,
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
    )
    return goal_svc.goal_detail(db, user, goal_id)


@router.put("/goals/{goal_id}/gpus-per-experiment")
def set_gpus_per_experiment(goal_id: int, body: GpusPerExperimentBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal_svc.set_gpus_per_experiment(db, user, goal_id, body.gpus_per_experiment)
    return goal_svc.goal_detail(db, user, goal_id)


@router.put("/goals/{goal_id}/execution-mode")
def set_execution_mode(goal_id: int, body: ExecutionModeBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal_svc.set_execution_mode(db, user, goal_id, body.execution_mode)
    return goal_svc.goal_detail(db, user, goal_id)


@router.post("/goals/{goal_id}/interventions")
def intervention(goal_id: int, body: InterventionBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal_svc.intervene(
        db, user, goal_id, body.model_dump(),
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
        runtime=request.app.state,
    )
    return _fresh_goal_detail(db, user, goal_id)


class FreezeSlotBody(BaseModel):
    reason: str = ""


@router.post("/goals/{goal_id}/slots/{slot}/freeze")
def freeze_slot(goal_id: int, slot: int, body: FreezeSlotBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """手动冻结单个槽位（只停止后续派发，不停止正在运行的实验）。"""
    goal_svc.freeze_slot(db, user, goal_id, slot, reason=body.reason)
    return _fresh_goal_detail(db, user, goal_id)


@router.post("/goals/{goal_id}/slots/{slot}/unfreeze")
def unfreeze_slot(goal_id: int, slot: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """手动解冻单个槽位（只释放冻结，不停止实验）。"""
    goal_svc.unfreeze_slot(db, user, goal_id, slot)
    return _fresh_goal_detail(db, user, goal_id)


@router.post("/goals/{goal_id}/coordinator/compact/stream")
def coordinator_compact_stream(goal_id: int, request: Request, session_id: int | None = None,
                               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """手动压缩协调者对话（流式）：SSE 推送 compaction_delta / compaction / compaction_done。

    压缩在后台回合运行时执行；压缩期间新发的消息进入排队，压缩完成后自动请求模型。按会话。
    """
    from app.services import agent as agent_svc
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    session = coord_svc.get_session_or_404(db, goal, session_id)
    if session.is_default:
        coord_svc._register_legacy_hub(goal.id, session.id)
    sid = session.id
    db.commit()
    if chat_runtime.hub.is_active(coord_svc.get_hub_key(goal.id, session)):
        raise HTTPException(status_code=409, detail="协调者对话正在生成中，请稍后再试")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    found = agent_svc.get_agent_client(
        db, goal.project.owner_id, settings, transport, timeout=20.0, max_retries=0, role="compaction",
    )
    if not found:
        raise HTTPException(status_code=409, detail="未配置可用的模型，无法压缩对话上下文")
    ctx = {
        "app_state": request.app.state, "user_id": user.id, "goal_id": goal.id, "session_id": sid,
        "settings": settings, "transport": transport,
    }
    rt, action = chat_runtime.hub.submit_or_enqueue(
        coord_svc.get_hub_key(goal.id, session), chat_runtime.coordinator_compact_then_turn, ctx,
        lambda: {"compact": True},
    )
    if action == "busy":
        raise HTTPException(status_code=409, detail="协调者对话正在生成中，请稍后再试")
    return chat_runtime.sse_response(rt)


@router.post("/goals/{goal_id}/coordinator/compact")
def coordinator_compact(goal_id: int, request: Request, session_id: int | None = None,
                        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """手动压缩协调者对话：强制折叠最近保留条数之外的较早消息并持久化滚动摘要。"""
    from app.providers.llm import LLMError
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    try:
        compression = coord_svc.compact_chat(
            db, user, goal.id, request.app.state.settings,
            getattr(request.app.state, "llm_transport", None), session_id=session_id,
        )
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=f"对话压缩失败：{exc.message}") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if compression.get("compacted"):
        db.add(AuditLog(
            firm_id=goal.firm_id, user_id=user.id, action="goal.coordinator.compact",
            detail={
                "goal_id": goal.id, "session_id": session_id,
                "dropped_messages": compression.get("dropped_messages"),
                "kept_messages": compression.get("kept_messages"), "covered_id": compression.get("covered_id"),
                "mode": compression.get("mode"),
            },
        ))
        db.commit()
    return {"compression": compression}


@router.get("/goals/{goal_id}/coordinator/summary")
def coordinator_summary(
    goal_id: int, session_id: int | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """查看目标协调者对话当前持久化的滚动摘要（仅项目所有者可查看；按会话，缺省默认会话）。"""
    from app.services import coordinator as coord_svc
    from app.services import history_compaction

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    db.commit()
    session = coord_svc.get_session_or_404(db, goal, session_id)
    scope_type, scope_id = coord_svc._coordinator_summary_scope(goal.id, session.id, default.id)
    return history_compaction.summary_view(db, scope_type, scope_id)


@router.get("/goals/{goal_id}/coordinator/todos")
def coordinator_todos(
    goal_id: int,
    status: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """目标协调者维护的待办清单（默认仅 pending；status 过滤/all 返回全部）；需登录且目标可见。"""
    from sqlalchemy import func as sa_func

    from app.db.base import local_str
    from app.models import CoordinatorTodo

    goal = goal_svc.get_goal_or_404(db, user, goal_id)
    if status is not None and status not in ("pending", "done", "cancelled", "all"):
        raise HTTPException(status_code=422, detail="status 仅支持 pending/done/cancelled/all")
    query = select(CoordinatorTodo).where(CoordinatorTodo.goal_id == goal.id)
    # 缺省仅返回 pending（与旧行为一致）；status=all 返回全部状态的待办
    if status != "all":
        query = query.where(CoordinatorTodo.status == (status or "pending"))
    rows = db.scalars(query.order_by(CoordinatorTodo.sort_id, CoordinatorTodo.id)).all()
    todos = [
        {
            "id": t.id,
            "content": t.content,
            "status": t.status,
            "created_at": local_str(t.created_at) or "",
            "updated_at": local_str(t.updated_at) or "",
        }
        for t in rows
    ]
    pending_count = db.scalar(
        select(sa_func.count()).select_from(CoordinatorTodo).where(
            CoordinatorTodo.goal_id == goal.id, CoordinatorTodo.status == "pending"
        )
    ) or 0
    done_count = db.scalar(
        select(sa_func.count()).select_from(CoordinatorTodo).where(
            CoordinatorTodo.goal_id == goal.id, CoordinatorTodo.status == "done"
        )
    ) or 0
    db.commit()
    return {"todos": todos, "pending_count": int(pending_count), "done_count": int(done_count)}


# ---------- sessions CRUD ----------
@router.get("/goals/{goal_id}/coordinator/sessions")
def coordinator_sessions(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """目标协调者对话的全部会话（默认会话在前，其余按更新时间倒序）。"""
    from app.services import coordinator as coord_svc

    return coord_svc.list_sessions(db, user, goal_id)


@router.post("/goals/{goal_id}/coordinator/sessions")
def coordinator_session_create(goal_id: int, body: SessionBody | None = None,
                               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """新建会话；标题为空时由服务端生成（如「会话 2」）。"""
    from app.services import coordinator as coord_svc

    return coord_svc.create_session(db, user, goal_id, body.title if body is not None else None)


@router.patch("/goals/{goal_id}/coordinator/sessions/{session_id}")
def coordinator_session_update(goal_id: int, session_id: int, body: SessionTitleBody,
                               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """重命名会话（去首尾空白，空标题 422，长度 ≤120）。"""
    from app.services import coordinator as coord_svc

    return coord_svc.update_session(db, user, goal_id, session_id, body.title)


@router.delete("/goals/{goal_id}/coordinator/sessions/{session_id}")
def coordinator_session_delete(goal_id: int, session_id: int,
                               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """删除非默认会话（连同其消息、轮次与摘要）；默认会话或生成中返回 409。"""
    from app.services import coordinator as coord_svc

    return coord_svc.delete_session(db, user, goal_id, session_id)


@router.get("/goals/{goal_id}/coordinator/llm-requests")
def coordinator_llm_requests(
    goal_id: int,
    message_id: int | None = None,
    latest: int = 0,
    kind: str | None = None,
    session_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """查询协调者对话的 LLM 请求日志（提示词出处、请求体、响应、重试与耗时）。

    - kind 指定时按类型返回该目标全部日志。
    - message_id 指定时：用户消息按其 id（或所属轮次）取日志；助手消息按其 turn_id（或上一条
      用户消息所属轮次）取日志。
    - 否则返回最新一轮对话（latest / 默认）的请求日志。
    """
    from app.services import coordinator as coord_svc
    from app.services import llm_trace

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    db.commit()
    session = coord_svc.get_session_or_404(db, goal, session_id)
    sid = session.id
    hub_active = chat_runtime.hub.is_active(coord_svc._hub_key(goal.id, sid))
    if kind and message_id is None:
        requests = llm_trace.list_requests(db, scope_type="coordinator", scope_id=goal.id, kind=kind)
        return {"requests": requests, "turn_id": None, "message_id": None, "active": False, "session_id": sid}
    turn_where = [ChatTurn.kind == "coordinator", ChatTurn.target_id == goal.id]
    if sid == default.id:
        turn_where.append(or_(ChatTurn.session_id == sid, ChatTurn.session_id.is_(None)))
    else:
        turn_where.append(ChatTurn.session_id == sid)
    if message_id is not None:
        msg = db.get(GoalChatMessage, message_id)
        if msg is None or msg.goal_id != goal.id:
            raise HTTPException(status_code=404, detail="消息不存在")
        msg_null_ok = sid == default.id and msg.session_id is None
        if msg.session_id != sid and not msg_null_ok:
            raise HTTPException(status_code=404, detail="消息不存在")
        turn_id = None
        requests: list[dict] = []
        if msg.role == "user":
            requests = llm_trace.list_requests(
                db, scope_type="coordinator", scope_id=goal.id, kind="chat", message_id=msg.id,
            )
            if requests:
                turn_id = next((r.get("turn_id") for r in requests if r.get("turn_id")), None)
            else:
                turn = db.scalar(
                    select(ChatTurn).where(*turn_where, ChatTurn.user_message_id == msg.id)
                    .order_by(ChatTurn.id.desc()).limit(1)
                )
                if turn is not None:
                    turn_id = turn.id
                    requests = llm_trace.list_requests(
                        db, scope_type="coordinator", scope_id=goal.id, kind="chat", turn_id=turn.id,
                    )
        else:
            turn_id = msg.turn_id
            if turn_id is None:
                prev_user_id = db.scalar(
                    select(func.max(GoalChatMessage.id)).where(
                        *coord_svc.session_messages_where(goal.id, sid, default.id),
                        GoalChatMessage.role == "user", GoalChatMessage.id < msg.id,
                    )
                )
                if prev_user_id is not None:
                    turn = db.scalar(
                        select(ChatTurn).where(*turn_where, ChatTurn.user_message_id == prev_user_id)
                        .order_by(ChatTurn.id.desc()).limit(1)
                    )
                    turn_id = turn.id if turn is not None else None
            if turn_id is not None:
                requests = llm_trace.list_requests(
                    db, scope_type="coordinator", scope_id=goal.id, kind="chat", turn_id=turn_id,
                )
        active = hub_active or any(r.get("status") == "running" for r in requests)
        return {"requests": requests, "turn_id": turn_id, "message_id": msg.id, "active": active}
    data = llm_trace.latest_turn_requests(db, scope_type="coordinator", scope_id=goal.id, kind="chat")
    requests = data.get("requests") or []
    active = hub_active or any(r.get("status") == "running" for r in requests)
    return {
        "requests": requests, "turn_id": data.get("turn_id"),
        "message_id": data.get("message_id"), "active": active,
    }


@router.get("/goals/{goal_id}/coordinator/messages")
def coordinator_messages(goal_id: int, request: Request, session_id: int | None = None,
                         user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import coordinator as coord_svc

    res = coord_svc.list_messages(db, user, goal_id, settings=request.app.state.settings, session_id=session_id)
    sid = res["session_id"]
    if sid is not None:
        res["generating"] = chat_runtime.hub.is_active(coord_svc._hub_key(goal_id, sid))
    res["sessions"] = coord_svc.list_sessions(db, user, goal_id)["sessions"]
    return res


@router.get("/goals/{goal_id}/coordinator/export")
def coordinator_export(
    goal_id: int, format: str = "markdown", session_id: int | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """导出目标协调者对话为 Markdown（仅项目所有者可导出；按会话）。"""
    from app.services import chat_export

    return chat_export.export_coordinator_chat(db, user, goal_id, export_format=format, session_id=session_id)


@router.get("/goals/{goal_id}/audit")
def goal_audit(
    goal_id: int,
    category: str | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """目标级后台活动审计：仅目标所有者可查看，返回该目标的后台事件（派发、契约、对话回合等）。"""
    goal = goal_svc.get_owned_goal(db, user, goal_id)
    return ops.list_events(
        db, user, goal_id=goal.id, category=category, status=status, q=q, limit=limit, offset=offset,
    )


@router.post("/goals/{goal_id}/coordinator/messages/queue")
def coordinator_message_queue(goal_id: int, body: MessageBody, session_id: int | None = None,
                              user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """回合进行中排队一条用户消息；没有进行中的回合时不排队并返回 active=false。按会话隔离。"""
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    session = coord_svc.get_session_or_404(db, goal, session_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    # 携带 question_id 回答提问：与默认会话当前待答不匹配 → 409（不写消息、不入队）
    coord_svc.validate_question_id_for_answer(goal, session.id == default.id, body.question_id)
    question_id = (body.question_id or "").strip() or None
    # 先结束请求事务：后续可能启动后台回合或由其它连接写库
    db.commit()
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    rt = chat_runtime.hub.get(coord_svc.get_hub_key(goal.id, session))
    if rt is None or rt.is_closed():
        return {"ok": True, "active": False, "queued": 0}
    msg = GoalChatMessage(
        firm_id=goal.firm_id, goal_id=goal.id, user_id=user.id,
        role="user", content=text, status="queued", session_id=session.id, attachments=attachments or None,
    )
    db.add(msg)
    db.commit()
    active, queued = rt.enqueue(text, msg.id, attachments=attachments or None, question_id=question_id)
    if not active:
        msg.status = ""
        db.commit()
    return {"ok": True, "active": active, "queued": queued}


@router.post("/goals/{goal_id}/coordinator/messages/steer")
def coordinator_message_steer(goal_id: int, body: MessageBody, session_id: int | None = None,
                              user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """插队发送运行中协调者的新消息：落库为 queued 并入队，同时置插队打断标记。

    协调者循环在流式每段 / 下一个工具调用前 / 每轮开始前检查该标记（stop 优先）：立即中止当前
    生成或剩余工具，保留已生成的部分正文，不发 stopped、不结束回合、不级联停子 Agent，清标记后
    立刻带着这条新消息开新一轮（轮首 drain 取走排队消息）。会话未在运行返回 409（不写消息）。
    返回 ``{ok, steered, active, message_id, session_id, queued}``。
    """
    from app.services import chat_runtime
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    session = coord_svc.get_session_or_404(db, goal, session_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    # 携带 question_id 回答提问：与默认会话当前待答不匹配 → 409（不写消息、不入队、不打断）
    coord_svc.validate_question_id_for_answer(goal, session.id == default.id, body.question_id)
    question_id = (body.question_id or "").strip() or None
    # 先结束请求事务：后续由其它连接写库 / 后台线程读取，避免 SQLite 写锁互等
    db.commit()
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    rt = chat_runtime.hub.get(coord_svc.get_hub_key(goal.id, session))
    if rt is None or rt.is_closed():
        raise HTTPException(status_code=409, detail="协调者当前未在运行，无法插队发送")
    msg = GoalChatMessage(
        firm_id=goal.firm_id, goal_id=goal.id, user_id=user.id,
        role="user", content=text, status="queued", session_id=session.id, attachments=attachments or None,
    )
    db.add(msg)
    db.commit()
    # 先入队再置插队标记：保证标记置位时队列里已有这条消息（队列为空=已被撤回，检查点不误打断）
    ok, _queued = rt.enqueue(text, msg.id, attachments=attachments or None, question_id=question_id)
    if not ok or not rt.request_steer():
        msg.status = ""
        db.commit()
        raise HTTPException(status_code=409, detail="协调者当前未在运行，无法插队发送")
    return {
        "ok": True, "steered": True, "active": True, "message_id": msg.id,
        "session_id": session.id, "queued": True,
    }


@router.delete("/goals/{goal_id}/coordinator/messages/{message_id}/queue")
def coordinator_message_queue_cancel(
    goal_id: int, message_id: int, session_id: int | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """撤回尚在内存队列里的协调者排队消息（仅 status=queued 且未被取用的消息可撤回）。"""
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    session = coord_svc.get_session_or_404(db, goal, session_id)
    msg = db.get(GoalChatMessage, message_id)
    if msg is None or msg.goal_id != goal.id:
        raise HTTPException(status_code=404, detail="消息不存在")
    null_ok = session.id == default.id and msg.session_id is None
    if msg.session_id != session.id and not null_ok:
        raise HTTPException(status_code=404, detail="消息不存在")
    if msg.role != "user":
        raise HTTPException(status_code=422, detail="仅支持撤回用户消息")
    current = str(msg.status or "")
    if current != "queued":
        status = f"（当前状态：{current}）" if current else ""
        raise HTTPException(status_code=409, detail=f"消息已进入本轮请求，无法撤回{status}")
    rt = chat_runtime.hub.get(coord_svc.get_hub_key(goal.id, session))
    if rt is None or rt.is_closed() or not rt.cancel_queued(msg_id=msg.id):
        raise HTTPException(status_code=409, detail="消息已进入本轮请求，无法撤回")
    msg.status = "cancelled"
    db.commit()
    return {"ok": True, "cancelled": True, "id": msg.id, "status": "cancelled"}


@router.post("/goals/{goal_id}/coordinator/stop")
def coordinator_stop(goal_id: int, body: StopBody, session_id: int | None = None,
                     user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """停止进行中的协调者回合，并记录原因（供下一轮判断是否需要重新派活）。

    active 按会话判断（只停止指定/默认会话的回合）；子 Agent 属于目标级资源，级联停止保持不变（跨会话影响）。
    """
    from app.services import chat_runtime
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    session = coord_svc.get_session_or_404(db, goal, session_id)
    # 先结束请求事务：子 Agent 级联停止会经独立连接写库，不能与本次 flush 的写锁互等
    db.commit()
    info = _stop_info(body)
    active = chat_runtime.hub.request_stop(coord_svc.get_hub_key(goal.id, session), info)
    if active:
        db.add(AuditLog(firm_id=goal.firm_id, user_id=user.id, action="goal.coordinator.stop",
                        detail={"goal_id": goal.id, "session_id": session.id, **info}))
        try:
            from app.services import quality as quality_svc
            quality_svc.record_event(
                db, kind="stop", firm_id=goal.firm_id, user_id=user.id,
                goal_id=goal.id, project_id=goal.project_id,
                target_type="coordinator", target_id=session.id,
                detail={"surface": "coordinator", "session_id": session.id, **info},
            )
        except Exception:  # noqa: BLE001
            pass
        db.commit()
    # 用户停止协调者/父对话：级联停止该目标下所有 running/interrupted 子 Agent（停止后不发完成通知）
    stopped_subagents = subagent_svc.stop_goal_subagents(db, goal.id, reason="用户停止协调者")
    return {"ok": True, "active": active, "stopped_subagents": stopped_subagents, **info}


@router.get("/goals/{goal_id}/coordinator/stream")
def coordinator_stream_reconnect(goal_id: int, request: Request, session_id: int | None = None,
                                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """重新连接协调者回合：进程重启后回放数据库事件并接续；空闲时返回 idle。按会话。"""
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    session = coord_svc.get_session_or_404(db, goal, session_id)
    db.commit()
    return chat_runtime.reconnect_response(request.app.state, "coordinator", goal.id, session_id=session.id)


@router.post("/goals/{goal_id}/coordinator/messages/stream")
def coordinator_message_stream(goal_id: int, body: MessageBody, request: Request, session_id: int | None = None,
                               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """与目标协调者对话：SSE 逐段推送 text / reasoning / tool_call / tool_result / user_message /
    steered / stopped / done / error。生成在后台线程中执行（刷新/断开后继续），回合进行中再发送的
    消息会排队并在下一次模型请求前带上；``/messages/steer`` 则立即插队打断当前生成开新一轮。按会话。"""
    from app.services import agent as agent_svc
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    session = coord_svc.get_session_or_404(db, goal, session_id)
    if session.is_default:
        coord_svc._register_legacy_hub(goal.id, session.id)
    sid = session.id
    key = coord_svc.get_hub_key(goal.id, session)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    # 携带 question_id 回答提问：与默认会话当前待答不匹配 → 409（不写消息、不启动回合）
    coord_svc.validate_question_id_for_answer(goal, sid == default.id, body.question_id)
    question_id = (body.question_id or "").strip() or None
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if agent_svc.agent_roles_enabled(settings):
        # 流式响应开始前先校验配置，未配置时直接返回 409 JSON 而不是 SSE 错误
        cfg = agent_svc._cfg(db, user.id)
        missing = agent_svc.missing_config_detail(cfg, agent_svc.resolve_options(cfg, settings))
        if missing:
            raise HTTPException(status_code=409, detail=missing)
    # 先结束请求事务（释放 SQLite 读锁），后台线程的写入才不会被本请求阻塞
    db.commit()
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    db.commit()
    ctx = {
        "app_state": request.app.state, "user_id": user.id, "goal_id": goal.id, "session_id": sid,
        "settings": settings, "transport": transport,
    }
    active_rt = chat_runtime.hub.get(key)
    if active_rt is not None and not active_rt.is_closed():
        msg = GoalChatMessage(
            firm_id=goal.firm_id, goal_id=goal.id, user_id=user.id,
            role="user", content=text, status="queued", session_id=sid, attachments=attachments or None,
        )
        db.add(msg)
        db.commit()
        ok, _queued = active_rt.enqueue(text, msg.id, attachments=attachments or None, question_id=question_id)
        if ok:
            return chat_runtime.sse_response(active_rt)
    initial_params = lambda: chat_runtime.coordinator_initial_params(  # noqa: E731
        goal.id, text, sid, attachments=attachments or None, question_id=question_id,
    )
    rt, _action = chat_runtime.hub.submit_or_enqueue(
        key, chat_runtime.coordinator_turn, ctx, initial_params,
        enqueue_text=text, enqueue_question_id=question_id,
    )
    return chat_runtime.sse_response(rt)


class BypassThreadBody(BaseModel):
    anchor_message_id: int
    text: str = ""
    session_id: int | None = None


class BypassMessageBody(BaseModel):
    text: str = ""


@router.get("/goals/{goal_id}/coordinator/bypass-threads")
def coordinator_bypass_anchor_thread(goal_id: int, anchor_message_id: int, session_id: int | None = None,
                                     user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """查询某条主对话消息锚点下最新的旁路会话（含旁路自身消息）；没有则为 thread=null。"""
    from app.services import coordinator_bypass as bypass_svc

    return bypass_svc.get_anchor_thread(db, user, goal_id, anchor_message_id, session_id=session_id)


@router.post("/goals/{goal_id}/coordinator/bypass-threads")
def coordinator_bypass_thread_create(goal_id: int, body: BypassThreadBody, request: Request,
                                     user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """基于截至锚点消息的主对话快照创建旁路会话并流式回答首轮（SSE）。"""
    from app.services import agent as agent_svc
    from app.services import coordinator_bypass as bypass_svc

    goal = bypass_svc._owned_goal(db, user, goal_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if agent_svc.require_agent_client(db, goal.project.owner_id, settings, transport, role="coordinator") is None:
        raise HTTPException(status_code=409, detail="Agent 未启用")
    thread, msg = bypass_svc.create_thread(db, user, goal_id, body.anchor_message_id, text)
    rt = bypass_svc.start_turn(
        request.app.state, user_id=user.id, goal_id=goal.id, thread=thread,
        message=msg, text=text, settings=settings, transport=transport,
    )
    return chat_runtime.sse_response(rt)


@router.get("/goals/{goal_id}/coordinator/bypass-threads/{thread_id}")
def coordinator_bypass_thread_get(goal_id: int, thread_id: int,
                                  user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import coordinator_bypass as bypass_svc

    return bypass_svc.get_thread(db, user, goal_id, thread_id)


@router.post("/goals/{goal_id}/coordinator/bypass-threads/{thread_id}/messages/stream")
def coordinator_bypass_message_stream(goal_id: int, thread_id: int, body: BypassMessageBody, request: Request,
                                      user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """向旁路会话追问（多轮）：SSE 逐段推送 reasoning / text / done / stopped / error。"""
    from app.services import agent as agent_svc
    from app.services import coordinator_bypass as bypass_svc

    goal = bypass_svc._owned_goal(db, user, goal_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if agent_svc.require_agent_client(db, goal.project.owner_id, settings, transport, role="coordinator") is None:
        raise HTTPException(status_code=409, detail="Agent 未启用")
    rt = bypass_svc.submit_message(
        db, user, goal_id, thread_id, text,
        app_state=request.app.state, settings=settings, transport=transport,
    )
    return chat_runtime.sse_response(rt)


@router.post("/goals/{goal_id}/coordinator/bypass-threads/{thread_id}/stop")
def coordinator_bypass_thread_stop(goal_id: int, thread_id: int, body: SimpleStopBody | None = None,
                                   user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import coordinator_bypass as bypass_svc

    info = {"reason": (body.reason if body is not None and body.reason else "user")}
    return bypass_svc.stop_thread(db, user, goal_id, thread_id, info)


@router.delete("/goals/{goal_id}/coordinator/bypass-threads/{thread_id}")
def coordinator_bypass_thread_delete(goal_id: int, thread_id: int,
                                     user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import coordinator_bypass as bypass_svc

    return bypass_svc.delete_thread(db, user, goal_id, thread_id)


@router.post("/goals/{goal_id}/coordinator/messages/{message_id}/edit-resend")
def coordinator_message_edit_resend(
    goal_id: int, message_id: int, body: MessageBody, request: Request, session_id: int | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """编辑最后一条用户消息并重新生成：更新内容、删除其后的助手回复与旧请求日志，再启动新一轮。按会话。"""
    from app.services import agent as agent_svc
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    db.commit()
    session = coord_svc.get_session_or_404(db, goal, session_id)
    if session.is_default:
        coord_svc._register_legacy_hub(goal.id, session.id)
    sid = session.id
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    msg = db.get(GoalChatMessage, message_id)
    if msg is None or msg.goal_id != goal.id:
        raise HTTPException(status_code=404, detail="消息不存在")
    null_ok = sid == default.id and msg.session_id is None
    if msg.session_id != sid and not null_ok:
        raise HTTPException(status_code=404, detail="消息不存在")
    if msg.role != "user":
        raise HTTPException(status_code=422, detail="仅支持编辑用户消息")
    active_rt = chat_runtime.hub.get(coord_svc.get_hub_key(goal.id, session))
    if active_rt is not None and not active_rt.is_closed():
        raise HTTPException(status_code=409, detail="正在生成中，无法编辑")
    scope_where = coord_svc.session_messages_where(goal.id, sid, default.id)
    later_user = db.scalar(
        select(GoalChatMessage.id).where(
            *scope_where, GoalChatMessage.role == "user",
            GoalChatMessage.id > msg.id,
        ).limit(1)
    )
    if later_user is not None:
        raise HTTPException(status_code=409, detail="仅支持编辑最后一条用户消息")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if agent_svc.agent_roles_enabled(settings):
        cfg = agent_svc._cfg(db, user.id)
        missing = agent_svc.missing_config_detail(cfg, agent_svc.resolve_options(cfg, settings))
        if missing:
            raise HTTPException(status_code=409, detail=missing)
    edit_attachments = _resolve_attachments(db, user, body.attachments) if body.attachments is not None else None
    msg.content = text
    msg.status = "running"
    if edit_attachments is not None:
        msg.attachments = edit_attachments or None
    effective_attachments = list(msg.attachments or []) or None
    if msg.session_id is None:
        msg.session_id = sid
    db.execute(
        delete(GoalChatMessage).where(
            *scope_where, GoalChatMessage.id > msg.id,
            GoalChatMessage.role != "user",
        )
    )
    turn_ids = list(db.scalars(
        select(ChatTurn.id).where(
            ChatTurn.kind == "coordinator", ChatTurn.target_id == goal.id,
            ChatTurn.user_message_id == msg.id,
        )
    ).all())
    log_filters = [LLMRequestLog.message_id == msg.id]
    if turn_ids:
        log_filters.append(LLMRequestLog.turn_id.in_(turn_ids))
    db.execute(
        delete(LLMRequestLog).where(
            LLMRequestLog.scope_type == "coordinator", LLMRequestLog.scope_id == goal.id,
            LLMRequestLog.kind == "chat", or_(*log_filters),
        )
    )
    key = coord_svc.get_hub_key(goal.id, session)
    try:
        from app.services import quality as quality_svc
        quality_svc.record_event(
            db, kind="edit_resend", firm_id=goal.firm_id, user_id=user.id,
            goal_id=goal.id, project_id=goal.project_id,
            target_type="coordinator_message", target_id=msg.id,
            detail={"surface": "coordinator", "session_id": sid},
        )
    except Exception:  # noqa: BLE001 质量信号失败不影响对话
        pass
    db.commit()
    ctx = {
        "app_state": request.app.state, "user_id": user.id, "goal_id": goal.id, "session_id": sid,
        "settings": settings, "transport": transport,
    }
    rt, _action = chat_runtime.hub.submit_or_enqueue(
        key, chat_runtime.coordinator_turn, ctx,
        lambda: {"text": text, "tokens": [], "edit_message_id": msg.id, "attachments": effective_attachments},
    )
    return chat_runtime.sse_response(rt)


@router.get("/goals/{goal_id}/graph")
def graph(goal_id: int, mode: str = "focus", user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if mode not in ("focus", "best", "recent"):
        raise HTTPException(status_code=422, detail="图谱模式不合法")
    return goal_svc.graph_data(db, user, goal_id, mode)


@router.get("/goals/{goal_id}/experience")
def experience(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return goal_svc.experience_data(db, user, goal_id)


@router.get("/goals/{goal_id}/experiments")
def experiments(goal_id: int, status: str | None = None, q: str | None = None, page: int = 1, page_size: int = 20,
                user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return goal_svc.experiments_list(db, user, goal_id, status, q, page, page_size)


@router.get("/goals/{goal_id}/logs")
def goal_logs(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    g = goal_svc.get_goal_or_404(db, user, goal_id)
    return {"logs": (g.log or [])[:200]}


class HypothesisConcludeBody(BaseModel):
    """人工裁断假设：status 为 supported / refuted / inconclusive / dropped，conclusion 必填。"""

    status: str
    conclusion: str = ""


@router.get("/goals/{goal_id}/hypotheses")
def goal_hypotheses(
    goal_id: int,
    status: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """目标研究假设账本列表（含关联实验与顶层 counts）；仅目标所有者可读写。"""
    from app.services import coordinator_tools

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    if status is not None and status not in coordinator_tools.HYPOTHESIS_STATUSES:
        raise HTTPException(
            status_code=422,
            detail="status 仅支持 open/testing/supported/refuted/inconclusive/dropped",
        )
    try:
        data = coordinator_tools.hypotheses_overview(db, goal, status=status)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    db.commit()
    return {"hypotheses": data["hypotheses"], "counts": data["counts"]}


@router.post("/goals/{goal_id}/hypotheses/{hypothesis_id}/conclude")
def goal_hypothesis_conclude(
    goal_id: int,
    hypothesis_id: int,
    body: HypothesisConcludeBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """人工裁断一条假设（写 AuditLog goal.hypothesis.conclude 与 goal.log，concluded_by=user:<id>）。"""
    from app.models import Hypothesis
    from app.services import coordinator_tools

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    exists = db.scalar(
        select(Hypothesis.id).where(Hypothesis.id == hypothesis_id, Hypothesis.goal_id == goal.id)
    )
    if exists is None:
        raise HTTPException(status_code=404, detail="假设不存在")
    try:
        hyp, evidence_warning = coordinator_tools.conclude_hypothesis_by_user(
            db, goal, hypothesis_id, body.status, body.conclusion, user,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    db.commit()
    goal_svc._publish(goal.firm_id, "goal.updated", goal.id)
    linked = coordinator_tools._hypothesis_experiment_rows(db, goal, [hyp.id]).get(hyp.id, [])
    dto = coordinator_tools._hypothesis_dto(hyp, linked)
    # 人工裁断不受证据门槛限制；证据不足时给前端 evidence_warning 提示
    dto["evidence_warning"] = evidence_warning
    return dto


@router.post("/goals/{goal_id}/agent-plan")
def goal_agent_plan(goal_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import agent as agent_svc

    return agent_svc.generate_plan(
        db,
        user,
        goal_id,
        request.app.state.settings,
        transport=getattr(request.app.state, "llm_transport", None),
    )


@router.post("/goals/{goal_id}/agent-plan/async")
def goal_agent_plan_async(goal_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """异步版 Agent 规划：立刻返回任务状态，前端轮询 /agent-plan/status。"""
    from app.services import agent as agent_svc

    return agent_svc.start_plan_async(
        request.app.state,
        user,
        goal_id,
        request.app.state.settings,
        transport=getattr(request.app.state, "llm_transport", None),
    )


@router.get("/goals/{goal_id}/agent-plan/status")
def goal_agent_plan_status(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import agent as agent_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    return agent_svc.plan_job_status(goal.id)


@router.get("/goals/{goal_id}/agent-runs")
def goal_agent_runs(goal_id: int, limit: int = 10, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import agent as agent_svc

    return agent_svc.list_runs(db, user, goal_id, limit)


def _get_exp(db: Session, user: User, exp_id: int):
    from app.models import Experiment

    exp = db.get(Experiment, exp_id)
    if not exp:
        raise HTTPException(status_code=404, detail="实验不存在")
    goal = goal_svc.get_goal_or_404(db, user, exp.goal_id)
    return goal, exp


@router.get("/experiments/compare")
def compare_experiments(ids: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """并排对比多个实验（逗号分隔的实验 ID，最多 8 个；仅返回当前用户有权访问的实验）。

    顺序与 ids 一致；每个实验带 goal_id / goal_name / project_name，供前端按列展示指标、
    测试集指标与条件核对结果。
    """
    id_list: list[int] = []
    for part in str(ids or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            value = int(part)
        except ValueError:
            raise HTTPException(status_code=422, detail="ids 需为逗号分隔的实验 ID")
        if value <= 0:
            raise HTTPException(status_code=422, detail="ids 需为逗号分隔的实验 ID")
        if value not in id_list:
            id_list.append(value)
    if not id_list:
        raise HTTPException(status_code=422, detail="请至少选择一个实验")
    if len(id_list) > 8:
        raise HTTPException(status_code=422, detail="最多同时对比 8 个实验")
    cache: dict[int, tuple[Goal, dict]] = {}
    items: list[dict] = []
    for exp_id in id_list:
        goal, exp = _get_exp(db, user, exp_id)
        if goal.id not in cache:
            exps = goal_svc._exps(db, goal)
            cache[goal.id] = (goal, {e.serial: e for e in exps})
        goal, by_serial = cache[goal.id]
        dto = experiment_to_dto(goal, exp, by_serial)
        dto["goal_id"] = goal.id
        dto["goal_name"] = goal.name
        dto["project_id"] = goal.project_id
        dto["project_name"] = goal.project.name
        items.append(dto)
    return {"items": items}


@router.get("/experiments/{exp_id}")
def get_experiment(exp_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal, exp = _get_exp(db, user, exp_id)
    exps = goal_svc._exps(db, goal)
    dto = experiment_to_dto(goal, exp, {e.serial: e for e in exps})
    dto["goal_id"] = goal.id
    dto["project_name"] = goal.project.name
    dto["goal_name"] = goal.name
    return dto


@router.get("/experiments/{exp_id}/progress-diagram")
def get_experiment_progress_diagram(
    exp_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """实验进度详情图：单实验生命周期阶段、角色泳道消息/事件与当前阶段标注（实时数据）。

    权限口径与 GET /experiments/{exp_id}/report 一致（他人实验返回 404）。
    """
    from app.services import experiment_progress

    goal, exp = _get_exp(db, user, exp_id)
    return experiment_progress.progress_dto(db, goal, exp, getattr(request.app.state, "settings", None))


@router.get("/experiments/{exp_id}/agent-trace")
def get_experiment_agent_trace(
    exp_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """执行者 Agent 执行过程 trace（权限口径与 GET /experiments/{exp_id} 一致）。"""
    from app.services import experiment_trace

    goal, exp = _get_exp(db, user, exp_id)
    return experiment_trace.trace_dto(db, goal, exp, getattr(request.app.state, "settings", None))


@router.get("/experiments/{exp_id}/agent-llm-requests")
def get_experiment_agent_llm_requests(
    exp_id: int,
    message_id: int | None = None,
    latest: int = 0,
    kind: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """查询执行者 Agent 的 LLM 请求日志（提示词出处、请求体、响应、重试与耗时）。

    权限口径与 GET /experiments/{exp_id}/agent-trace 一致（他人实验返回 404）。
    - kind 指定时按类型返回该实验全部日志（如 compaction）；
    - message_id 指定时：用户事件 seq 取该轮日志；助手/工具等事件取它之前最近一条用户事件的日志；
    - 否则返回最近一条有日志的用户消息（或当前运行中的最新用户消息）的日志。
    """
    from app.services import experiment_trace

    goal, exp = _get_exp(db, user, exp_id)
    return experiment_trace.agent_llm_requests(
        db, exp.id, message_id=message_id, kind=kind, latest=latest,
    )


@router.get("/experiments/{exp_id}/agent-export")
def get_experiment_agent_export(
    exp_id: int, request: Request, format: str = "markdown",
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """导出执行者 Agent 执行记录为 Markdown（权限口径与 GET /experiments/{exp_id} 一致）。"""
    from app.services import chat_export

    goal, exp = _get_exp(db, user, exp_id)
    return chat_export.export_experiment_agent_markdown(
        db, goal, exp, getattr(request.app.state, "settings", None), export_format=format,
    )


@router.get("/experiments/{exp_id}/ops")
def get_experiment_ops(exp_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """实验运维信息：阶段时间轴、工具调用耗时、资源占用。"""
    from app.services import experiment_ops

    goal, exp = _get_exp(db, user, exp_id)
    return experiment_ops.ops_dto(db, goal, exp, getattr(request.app.state, "settings", None))


@router.post("/experiments/{exp_id}/agent-messages")
def post_experiment_agent_message(
    exp_id: int, body: ExperimentAgentMessageBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """运行中的执行者 Agent 发送补充消息（入队，由 Agent 循环在下一轮注入）。"""
    from app.services import experiment_trace

    goal, exp = _get_exp(db, user, exp_id)
    text = (body.text or "").strip()
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    if not text and not attachments:
        raise HTTPException(status_code=422, detail="消息不能为空")
    return experiment_trace.post_message(db, exp.id, text, attachments=attachments or None)


@router.post("/experiments/{exp_id}/agent-messages/steer")
def steer_experiment_agent_message(
    exp_id: int, body: ExperimentAgentMessageBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """插队发送运行中的执行者 Agent 补充消息：立即入队并请求中止当前正在进行的生成 / 下一工具间隙。

    与 ``agent-messages`` 不同：不等当前轮自然结束，而是请求协作式打断当前轮（流式每段 / 下一个工具调用前
    检查），保留已生成的部分内容后立刻带着这条消息开新一轮。消息仍先以 ``status=queued`` 落库，返回
    ``{ok, steered, queued, seq}``；会话未运行时 409。远端长时间阻塞的单个工具调用无法中途打断（在工具
    结束时生效）。
    """
    from app.services import experiment_trace

    goal, exp = _get_exp(db, user, exp_id)
    text = (body.text or "").strip()
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    if not text and not attachments:
        raise HTTPException(status_code=422, detail="消息不能为空")
    return experiment_trace.steer_message(db, exp.id, text, attachments=attachments or None)


@router.post("/experiments/{exp_id}/agent-stop")
def stop_experiment_agent(
    exp_id: int, body: SimpleStopBody | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """请求停止运行中的执行者 Agent（协作式：在当前流式片段 / 工具轮次之间检查取消标记）。

    幂等：会话未运行时返回 200 + active=false。停止后落 ``status=stopped`` 状态事件与会话状态，
    已产生的正文 / 工具结果保留；队列里尚未发送的补充消息标记为 expired（不再自动继续）。
    """
    from app.services import experiment_trace

    goal, exp = _get_exp(db, user, exp_id)
    db.commit()
    info = _stop_info(body)
    res = experiment_trace.request_stop(
        db, exp.id, reason_code=info["reason_code"], reason_label=info["reason_label"], note=info["note"],
    )
    active = bool(res.get("requested"))
    if active:
        db.add(AuditLog(
            firm_id=goal.firm_id, user_id=user.id, action="experiment.agent.stop",
            detail={"goal_id": goal.id, "experiment_id": exp.id, **info},
        ))
        try:
            from app.services import quality as quality_svc
            quality_svc.record_event(
                db, kind="stop", firm_id=goal.firm_id, user_id=user.id,
                goal_id=goal.id, project_id=goal.project_id,
                target_type="experiment_agent", target_id=exp.id,
                detail={"surface": "experiment_agent", **info},
            )
        except Exception:  # noqa: BLE001
            pass
        db.commit()
    return {"ok": True, "active": active, "stopping": active, "stopped": False, "seq": res.get("seq"), **info}


@router.post("/experiments/{exp_id}/agent-messages/{seq}/cancel")
def cancel_experiment_agent_message(
    exp_id: int, seq: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """撤回一条尚在排队的补充消息（仅 status=queued 可撤回，由 _get_exp 做权限口径）。"""
    from app.services import experiment_trace

    goal, exp = _get_exp(db, user, exp_id)
    result = experiment_trace.cancel_queued_message(db, exp.id, seq)
    if result.get("ok"):
        return {"ok": True, "seq": result["seq"], "status": "cancelled"}
    reason = result.get("reason")
    if reason == "not_found":
        raise HTTPException(status_code=404, detail="消息不存在或已失效")
    if reason == "not_queued":
        status = str(result.get("status") or "")
        detail = "消息已发送或已结束，无法撤回"
        if status:
            detail = f"{detail}（当前状态：{status}）"
        raise HTTPException(status_code=409, detail=detail)
    raise HTTPException(status_code=409, detail="执行者 Agent 未在运行，无需撤回")


@router.post("/experiments/{exp_id}/agent-messages/{seq}/edit-resend")
def edit_resend_experiment_agent_message(
    exp_id: int, seq: int, body: ExperimentAgentMessageBody, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """编辑最后一条用户消息并重新运行执行者 Agent：更新内容、删除其后的旧事件与旧日志后重发。"""
    from app.services import experiment_trace

    goal, exp = _get_exp(db, user, exp_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    result = experiment_trace.edit_resend(
        db, goal, exp, seq, text,
        settings=getattr(request.app.state, "settings", None),
        transport=getattr(request.app.state, "llm_transport", None),
        attachments=attachments or None,
    )
    try:
        from app.services import quality as quality_svc
        quality_svc.record_event(
            db, kind="edit_resend", firm_id=goal.firm_id, user_id=user.id,
            goal_id=goal.id, project_id=goal.project_id,
            target_type="experiment_agent_message", target_id=exp.id,
            detail={"surface": "experiment_agent", "seq": seq},
        )
        db.commit()
    except Exception:  # noqa: BLE001
        pass
    return result


@router.post("/experiments/{exp_id}/agent-compact")
def request_experiment_agent_compact(
    exp_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """手动请求压缩运行中执行者 Agent 的上下文（下一轮模型请求前执行）。"""
    from app.services import experiment_trace

    goal, exp = _get_exp(db, user, exp_id)
    seq = experiment_trace.request_compact(db, exp.id)
    if seq is None:
        raise HTTPException(status_code=409, detail="执行者 Agent 未在运行，无法手动压缩")
    return {"ok": True, "queued": True, "seq": seq}


@router.post("/experiments/{exp_id}/redispatch")
def redispatch_experiment(exp_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """重派未启动 / 服务重启中断的实验（按目标当前配置补一个实验）。"""
    return goal_svc.redispatch_experiment(
        db, user, exp_id,
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
    )


@router.get("/experiments/{exp_id}/report")
def get_report(exp_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import report_export

    goal, exp = _get_exp(db, user, exp_id)
    return report_export.build_report_payload(db, goal, exp)


@router.get("/experiments/{exp_id}/report/export")
def export_report(
    exp_id: int, request: Request, format: str = "markdown",
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """导出实验报告为 Markdown（权限口径与 GET /experiments/{exp_id}/report 一致）。"""
    from app.services import report_export

    goal, exp = _get_exp(db, user, exp_id)
    return report_export.export_experiment_report(
        db, goal, exp, getattr(request.app.state, "settings", None), export_format=format,
    )


@router.get("/experiments/{exp_id}/review")
def get_review(exp_id: int, scope: str = "actual", q: str = "", file: int = 0, page: int = 1, page_size: int = 20,
               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal, exp = _get_exp(db, user, exp_id)
    return build_review(goal, exp, scope, q, file, page, page_size, db=db)


@router.get("/meta/build", include_in_schema=False)
def meta_build(request: Request):
    """前端构建标识 + 桌面端版本策略。

    前端每 30 秒比对 build，变化时提示刷新（不自动打断页面）；
    桌面端比对内置界面 build 与自身版本，决定回退服务器界面或提示升级。
    """
    from app.services.build_info import meta_payload

    settings = getattr(request.app.state, "settings", None)
    dist = getattr(settings, "frontend_dist", "") or None
    return meta_payload(dist, settings, base_url=str(request.base_url))


@router.post("/sim/tick")
def sim_tick(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.firm_id is None:
        return {"changed": []}
    from app.services.goals import run_tick

    changed = run_tick(
        db,
        user.firm_id,
        settings=request.app.state.settings,
        transport=getattr(request.app.state, "llm_transport", None),
    )
    return {"changed": changed}


@router.get("/monitor/health")
def monitor_health():
    """桌面端连接诊断用（无需登录）：服务可达性、版本与服务器时间。"""
    from app.db.base import local_str, utcnow
    from app.services.build_info import API_VERSION

    return {
        "ok": True,
        "service": "orbit-backend",
        "api_version": API_VERSION,
        "time": local_str(utcnow()),
        "server_time_utc": utcnow().isoformat() + "Z",
    }


@router.get("/monitor/active")
def monitor_active(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """桌面端实验监控小窗/托盘轮询：活跃目标、运行中实验、槽位占用与近期失败实验。"""
    from app.services import desktop_monitor

    return desktop_monitor.active_monitor(db, user)


@router.get("/overview")
def overview(scope: str = "all", user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.models import Experiment
    from app.services import controls

    if user.firm_id is None:
        return {"stats": {"live_experiments": 0, "goals": 0, "hist_experiments": 0, "achieved": 0}, "goals": []}
    projects = proj_svc.visible_projects(db, user)
    if scope == "mine":
        projects = [p for p in projects if p.owner_id == user.id]
    elif scope == "shared":
        projects = [p for p in projects if p.share]
    out = []
    totals = {"live_experiments": 0, "goals": 0, "hist_experiments": 0, "achieved": 0}

    def _chunks(items: list, size: int = 500):
        for i in range(0, len(items), size):
            yield items[i:i + size]

    # Batch-load goals and experiments to avoid N+1 queries; keep project order
    # (visible_projects order) and within each project Goal.id order.
    goals_by_project: dict[int, list[Goal]] = {}
    all_goals: list[Goal] = []
    for chunk in _chunks([p.id for p in projects]):
        for g in db.scalars(select(Goal).where(Goal.project_id.in_(chunk)).order_by(Goal.id)).all():
            goals_by_project.setdefault(g.project_id, []).append(g)
            all_goals.append(g)

    exps_by_goal: dict[int, list[Experiment]] = {}
    for chunk in _chunks([g.id for g in all_goals]):
        for e in db.scalars(
            select(Experiment).where(Experiment.goal_id.in_(chunk)).order_by(Experiment.goal_id, Experiment.serial)
        ).all():
            exps_by_goal.setdefault(e.goal_id, []).append(e)

    for p in projects:
        goals = goals_by_project.get(p.id, [])
        for g in goals:
            exps = exps_by_goal.get(g.id, [])
            by_serial = {e.serial: e for e in exps}
            live = [e for e in exps if e.state == "running"]
            hist = [e for e in exps if e.state != "running"]
            totals["live_experiments"] += len(live)
            totals["goals"] += 1
            totals["hist_experiments"] += len(hist)
            totals["achieved"] += 1 if g.state == "已达成" else 0
            out.append({
                "id": g.id, "name": g.name, "state": controls.effective_state(g.id, g.state), "project_id": p.id, "project_name": p.name,
                "domain": p.domain, "metric_names": metric_names(g), "target": g.target, "desc": desc(g),
                "conditions": g.conditions or [],
                "task_type": goal_task_type(g), "task_type_label": task_type_label(goal_task_type(g)),
                "best": g.best, "top": g.top, "version": g.version, "n": g.n, "slots": g.slots,
                "gpus_per_experiment": goal_gpu_count(g),
                "execution_mode": "executor" if str(getattr(g, "execution_mode", "") or "") == "executor" else "platform",
                "effective_concurrency": goal_effective_concurrency(g),
                "tests": g.tests, "guide": g.guide or "", "held": g.held or [], "from_goal_id": g.from_goal_id,
                "owner_id": p.owner_id, "owner_name": p.owner.name if p.owner else "", "mine": p.owner_id == user.id,
                "share": p.share, "firm_id": p.firm_id, "hist_count": len(hist), "live_count": len(live),
                "refresh_count": len([e for e in hist if e.result == "刷新最佳"]),
                "live": [experiment_to_dto(g, e, by_serial) for e in sorted(live, key=lambda e: e.slot)],
                "trend": [{
                    "serial": e.serial, "metrics": e.metrics, "test_metrics": e.test_metrics,
                    "mode": "real" if e.env_id else "sim", "env_id": e.env_id,
                } for e in hist if e.metrics][-60:],
            })
    return {"stats": totals, "goals": out}


# ---------- storage & admin ----------
@router.get("/storage")
def get_storage(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return storage.storage_view(db, user, getattr(request.app.state, "settings", None))


@router.get("/storage/history")
def storage_history(env_id: int = 0, hours: int = 24, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """存储历史趋势：默认本机（env_id=0）最近 24 小时。"""
    return storage.storage_history(db, user, env_id=env_id, hours=hours)


@router.post("/storage/actions")
def storage_action(body: StorageActionBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return storage.perform_action(db, user, body.action, getattr(request.app.state, "settings", None))


# ---------- ops platform（运维平台） ----------
@router.get("/ops/overview")
def ops_overview(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """运维平台总览：后台任务计数、24 小时事件统计、最近事件与错误、服务与后台任务状态。"""
    ops.require_ops_admin(user)
    return ops.ops_overview(db, user, getattr(request.app.state, "settings", None))


@router.get("/ops/events")
def ops_events(
    category: str | None = None,
    status: str | None = None,
    project_id: int | None = None,
    goal_id: int | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """运维事件审计列表：按租户隔离，支持类别 / 状态 / 项目 / 目标 / 关键字与分页。"""
    ops.require_ops_admin(user)
    return ops.list_events(
        db, user, category=category, status=status, project_id=project_id, goal_id=goal_id,
        q=q, limit=limit, offset=offset,
    )


# ---------- ops search config（运维平台 → 系统设置：网络搜索配置） ----------
def _ops_search_config_ret(request: Request, db: Session, user: User) -> dict:
    from app.services import web_search as web_search_svc

    settings = request.app.state.settings
    return web_search_svc.system_config_dto(db, settings, getattr(settings, "fernet_secret", None))


@router.get("/ops/search-config")
def ops_get_search_config(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """系统级网络搜索配置（生效值 = SystemSetting 覆盖优先，未设置回退环境变量）。绝不返回 api_key 明文。"""
    ops.require_ops_admin(user)
    return _ops_search_config_ret(request, db, user)


@router.put("/ops/search-config")
def ops_put_search_config(body: SearchConfigUpdateBody, request: Request,
                          user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """保存系统级网络搜索配置到 SystemSetting 并即时生效（清空结果缓存）。

    空 / 省略 api_key 保留原值；clear_api_key=true 清空；provider 只允许 "" / searxng / tavily / brave；
    searxng 需合法 http/https base_url；timeout_seconds 1–120。审计日志只记录字段摘要，不含密钥。
    """
    from app.services import web_search as web_search_svc

    ops.require_ops_admin(user)
    settings = request.app.state.settings
    secret = getattr(settings, "fernet_secret", None)
    payload = body.model_dump(exclude_unset=True)
    try:
        plan = web_search_svc.plan_search_config_update(db, payload, settings, secret)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc))
    patch = plan["patch"]
    for key, value in patch.items():
        web_search_svc.set_system_setting(db, key, value, user_id=user.id, secret=secret)
    db.add(AuditLog(
        firm_id=user.firm_id, user_id=user.id, action="ops.search_config.update",
        detail={
            "keys": sorted(patch.keys()),
            "provider": plan["effective"]["provider"],
            "base_url": plan["effective"]["base_url"],
            "timeout_seconds": plan["effective"]["timeout_seconds"],
            "allow_private": bool(plan["effective"]["allow_private"]),
            "api_key_changed": web_search_svc.KEY_SEARCH_API_KEY in patch,
            "api_key_cleared": patch.get(web_search_svc.KEY_SEARCH_API_KEY) == "" and web_search_svc.KEY_SEARCH_API_KEY in patch,
            "api_key_set": bool(plan["effective"]["api_key"]),
        },
    ))
    db.commit()
    web_search_svc.clear_cache()
    return _ops_search_config_ret(request, db, user)


@router.delete("/ops/search-config")
def ops_delete_search_config(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """清除系统搜索配置覆盖（回退环境变量 Settings），清空搜索缓存后返回生效结果。"""
    from app.services import web_search as web_search_svc

    ops.require_ops_admin(user)
    cleared = web_search_svc.clear_system_search_config(db)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="ops.search_config.reset",
                    detail={"cleared": cleared}))
    db.commit()
    web_search_svc.clear_cache()
    return _ops_search_config_ret(request, db, user)


@router.post("/ops/search-config/test")
def ops_test_search_config(request: Request, body: SearchConfigTestBody | None = None,
                           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """用当前生效配置（或本次临时填写的 provider / base_url / api_key）执行一次搜索测试，不落库、不写缓存。

    失败也返回 200 + ok=False，消息不含 api_key。
    """
    from app.services import web_search as web_search_svc

    ops.require_ops_admin(user)
    settings = request.app.state.settings
    payload = body.model_dump(exclude_unset=True) if body is not None else {}
    return web_search_svc.test_search_config(
        payload, db, settings,
        transport=getattr(request.app.state, "web_transport", None),
        secret=getattr(settings, "fernet_secret", None),
    )


@router.get("/ops/search-config/intranet-sites")
def ops_list_intranet_sites(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """只读列出全部用户配置的内网站点摘要（跨用户，不含任何凭据值）；不提供增删改。"""
    from app.services import web_search as web_search_svc

    ops.require_ops_admin(user)
    secret = getattr(request.app.state.settings, "fernet_secret", None)
    return {"sites": web_search_svc.admin_intranet_sites(db, secret)}


# ---------- quality（平台质量观测 / RSI Phase 0） ----------
@router.get("/quality/overview")
def quality_overview(
    hours: int = 24,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """平台质量健康度总览：指标卡 + 趋势 + 分目标问题明细（管理员可见）。"""
    from app.services import quality as quality_svc

    ops.require_ops_admin(user)
    return quality_svc.overview(db, user, hours=hours)


@router.get("/quality/events")
def quality_events(
    kind: str | None = None, goal_id: int | None = None, limit: int = 50,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """质量信号明细（编辑重发 / 停止 / 轮次失败 / 派发失败），按租户隔离。"""
    from app.services import quality as quality_svc

    ops.require_ops_admin(user)
    return quality_svc.events(db, user, kind=kind, goal_id=goal_id, limit=limit)


# ---------- evolution proposals（RSI P1/P2/P3：自进化提案与补丁验证） ----------
class ProposalCreateBody(BaseModel):
    layer: str = "code"
    target: str = ""
    title: str = ""
    hypothesis: str = ""
    patch: str = ""
    evidence: dict | None = None


class ProposalDecideBody(BaseModel):
    action: str


@router.get("/quality/proposals")
def quality_proposals(
    layer: str | None = None, status: str | None = None, limit: int = 100,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """自进化提案列表（提示词 / 工具 / 工作流 / 代码补丁），按租户隔离。"""
    from app.services import improvement as imp_svc

    ops.require_ops_admin(user)
    return imp_svc.list_proposals(db, user, layer=layer, status=status, limit=limit)


@router.post("/quality/proposals", status_code=201)
def quality_proposal_create(
    body: ProposalCreateBody,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """人工/Agent 提交一条候选提案（P1/P2 由生成器写入，P3 代码补丁也可由外部提交）。"""
    from app.services import improvement as imp_svc

    ops.require_ops_admin(user)
    if body.layer not in imp_svc.LAYER_LABELS:
        raise HTTPException(status_code=422, detail="未知提案层级")
    if not body.title.strip() or not body.patch.strip():
        raise HTTPException(status_code=422, detail="title 与 patch 不能为空")
    row = imp_svc.create_proposal(
        db, firm_id=getattr(user, "firm_id", None), user_id=user.id, layer=body.layer,
        target=body.target, title=body.title, hypothesis=body.hypothesis, patch=body.patch,
        evidence=body.evidence or {}, source="manual",
    )
    db.commit()
    return imp_svc.proposal_dto(row)


@router.post("/quality/proposals/generate")
def quality_proposals_generate(
    request: Request, layer: str = "prompt", hours: int = 168,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """从质量信号生成提案：layer=prompt 走 P1 提示词优化（LLM 优先，启发式兜底）；tool/workflow 走 P2。"""
    from app.services import improvement as imp_svc

    ops.require_ops_admin(user)
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if layer == "prompt":
        return imp_svc.generate_prompt_proposals(db, user, settings, transport=transport, hours=hours)
    if layer in ("tool", "workflow"):
        return imp_svc.generate_tool_proposals(db, user, settings=settings, transport=transport, hours=hours)
    raise HTTPException(status_code=422, detail="layer 只能是 prompt / tool / workflow")


@router.post("/quality/proposals/{proposal_id}/replay")
def quality_proposal_replay(
    proposal_id: int, request: Request, limit: int | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """P1：把提案补丁拼进历史真实请求做离线回放，与原始响应对比后写回提案 eval。"""
    from app.services import improvement as imp_svc

    ops.require_ops_admin(user)
    return imp_svc.replay_proposal(
        db, user, proposal_id, request.app.state.settings,
        transport=getattr(request.app.state, "llm_transport", None), limit=limit,
    )


@router.post("/quality/proposals/{proposal_id}/decide")
def quality_proposal_decide(
    proposal_id: int, body: ProposalDecideBody,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """人工审批门：accept / reject。"""
    from app.services import improvement as imp_svc

    ops.require_ops_admin(user)
    return imp_svc.decide_proposal(db, user, proposal_id, body.action)


@router.post("/quality/proposals/{proposal_id}/apply")
def quality_proposal_apply(
    proposal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """应用提示词提案：把补充规则追加到当前用户的个人 Agent 系统提示词（幂等）。"""
    from app.services import improvement as imp_svc

    ops.require_ops_admin(user)
    return imp_svc.apply_proposal(db, user, proposal_id)


@router.post("/quality/proposals/{proposal_id}/self-improve")
def quality_proposal_self_improve(
    proposal_id: int, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """P3：在隔离 worktree 中应用补丁、跑测试并提交到独立分支（不 push / 不合并）。"""
    from app.services import self_improve as si_svc

    ops.require_ops_admin(user)
    return si_svc.run_self_improve(db, user, proposal_id, request.app.state.settings)


@router.get("/quality/self-improve/jobs")
def quality_self_improve_jobs(
    limit: int = 50,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """P3：自改进补丁验证任务列表。"""
    from app.services import self_improve as si_svc

    ops.require_ops_admin(user)
    return si_svc.list_jobs(db, user, limit=limit)


@router.get("/ops/usage")
def ops_usage_stats(
    user_id: int | None = None,
    scope_type: str | None = None,
    scope_id: int | None = None,
    kind: str | None = None,
    model: str | None = None,
    goal_id: int | None = None,
    project_id: int | None = None,
    tool_name: str | None = None,
    status: str | None = None,
    since: str | None = None,
    until: str | None = None,
    group_by: str | None = None,
    time_bucket: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """多维 LLM token 用量与成本统计（运维/管理员）。

    可按 user/scope_type/kind/model/goal/project/tool_name/status 过滤，
    指定时间范围（since/until，ISO 格式），并用 group_by（逗号分隔，如
    "model,kind"）与 time_bucket（hour/day/week/month）做分组聚合。
    平台管理员可见全部；企业管理员仅见本企业数据。
    """
    ops.require_ops_admin(user)
    from datetime import datetime as dt

    from app.services import usage_ledger

    since_dt = dt.fromisoformat(since) if since else None
    until_dt = dt.fromisoformat(until) if until else None
    group_dims = [g.strip() for g in (group_by or "").split(",") if g.strip()]
    if user.role != "platform_admin" and not getattr(user, "is_platform_admin", False):
        # 企业管理员按本企业过滤
        return usage_ledger.aggregate_usage(
            db, firm_id=user.firm_id, user_id=user_id, scope_type=scope_type,
            scope_id=scope_id, kind=kind, model=model, goal_id=goal_id,
            project_id=project_id, tool_name=tool_name, status=status,
            since=since_dt, until=until_dt, group_by=group_dims, time_bucket=time_bucket,
        )
    return usage_ledger.aggregate_usage(
        db, user_id=user_id, scope_type=scope_type, scope_id=scope_id,
        kind=kind, model=model, goal_id=goal_id, project_id=project_id,
        tool_name=tool_name, status=status, since=since_dt, until=until_dt,
        group_by=group_dims, time_bucket=time_bucket,
    )


@router.get("/ops/gpu/live")
def ops_gpu_live(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """实时 GPU 利用率：平台管理员看全部训练环境，企业管理员看本企业。"""
    ops.require_ops_admin(user)
    from app.services import gpu_stats

    firm_id = None if ops._is_platform_admin(user) else user.firm_id
    return {"envs": gpu_stats.live_usage_for_firm(
        db, firm_id=firm_id, secret=request.app.state.settings.fernet_secret,
    )}


@router.get("/ops/gpu/hours")
def ops_gpu_hours(
    since: str | None = None,
    until: str | None = None,
    group_by: str = "day",
    project_id: int | None = None,
    goal_id: int | None = None,
    env_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """GPU·小时统计（按天 / 项目 / 目标 / 环境分组）。"""
    ops.require_ops_admin(user)
    from datetime import datetime as dt

    from app.services import gpu_stats

    since_dt = dt.fromisoformat(since) if since else None
    until_dt = dt.fromisoformat(until) if until else None
    firm_id = None if ops._is_platform_admin(user) else user.firm_id
    return gpu_stats.gpu_hours_stats(
        db, firm_id=firm_id, since=since_dt, until=until_dt, group_by=group_by,
        project_id=project_id, goal_id=goal_id, env_id=env_id,
    )


@router.get("/me/usage")
def me_usage_stats(
    scope_type: str | None = None,
    scope_id: int | None = None,
    kind: str | None = None,
    model: str | None = None,
    goal_id: int | None = None,
    project_id: int | None = None,
    since: str | None = None,
    until: str | None = None,
    group_by: str | None = None,
    time_bucket: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """当前用户自己的 LLM token 用量与成本统计（多维度过滤与分组）。"""
    from datetime import datetime as dt

    from app.services import usage_ledger

    since_dt = dt.fromisoformat(since) if since else None
    until_dt = dt.fromisoformat(until) if until else None
    group_dims = [g.strip() for g in (group_by or "").split(",") if g.strip()]
    return usage_ledger.aggregate_usage(
        db, user_id=user.id, scope_type=scope_type, scope_id=scope_id,
        kind=kind, model=model, goal_id=goal_id, project_id=project_id,
        since=since_dt, until=until_dt, group_by=group_dims, time_bucket=time_bucket,
    )


@router.get("/admin/firms")
def admin_firms(user: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    return {"firms": storage.list_firms(db, user)}


@router.post("/admin/firms")
def admin_create_firm(body: FirmBody, user: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    return storage.create_firm(db, user, body.model_dump())


@router.get("/admin/users")
def admin_users(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role not in ("platform_admin", "firm_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return {"users": storage.list_users(db, user)}


@router.post("/admin/users")
def admin_create_user(body: UserBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return storage.create_user(db, user, body.model_dump())


@router.patch("/admin/users/{user_id}")
def admin_update_user(user_id: int, body: AdminUserPatchBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """调整成员姓名 / 角色 / 启用状态（平台管理员可调角色；企业管理员仅本企业成员）。"""
    return storage.admin_update_user(db, user, user_id, body.model_dump(exclude_unset=True))


@router.post("/admin/users/{user_id}/reset-password")
def admin_reset_password(user_id: int, body: ResetPasswordBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """管理员重置成员密码；不传密码时生成临时密码并在响应中返回一次。"""
    return storage.reset_user_password(db, user, user_id, body.password)


@router.get("/admin/audit")
def admin_audit(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role not in ("platform_admin", "firm_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    q = select(AuditLog).order_by(AuditLog.id.desc()).limit(100)
    if user.role != "platform_admin":
        q = q.where(AuditLog.firm_id == user.firm_id)
    rows = db.scalars(q).all()
    return {"logs": [{"id": r.id, "action": r.action, "detail": r.detail, "created_at": local_str(r.created_at)} for r in rows]}


# ---------- SSE ----------
@router.get("/events/stream")
async def events_stream(request: Request, token: str):
    user = user_from_token(request, token)
    if not user:
        raise HTTPException(status_code=401, detail="SSE 需要有效的登录令牌")
    if user.firm_id is None:
        raise HTTPException(status_code=403, detail="平台管理员不订阅企业事件流")
    firm_id = user.firm_id
    q = bus.subscribe(firm_id)

    async def gen():
        try:
            yield {"event": "connected", "data": json.dumps({"ok": True, "firm_id": firm_id})}
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                    yield {"event": "message", "data": json.dumps(ev, ensure_ascii=False)}
                except asyncio.TimeoutError:
                    yield {"comment": "ping"}
        finally:
            bus.unsubscribe(firm_id, q)

    from sse_starlette.sse import EventSourceResponse

    return EventSourceResponse(gen(), ping=15)


# ---------- training environments (SSH remote) ----------
class TrainingEnvBody(BaseModel):
    name: str | None = None
    kind: str | None = None  # training | test | breeding
    host: str | None = None
    port: int | None = None
    username: str | None = None
    auth_type: str | None = None
    password: str | None = None
    private_key: str | None = None
    passphrase: str | None = None
    remote_root: str | None = None
    reference_dir: str | None = None
    activate_cmd: str | None = None
    workspace_mode: str | None = None
    seed_allowlist: list[str] | None = None
    max_parallel: int | None = None
    manifest_timeout_seconds: float | None = None
    note: str | None = None


class ProjectTrainingEnvBody(BaseModel):
    env_id: int | None = None


@router.get("/training-envs")
def list_training_envs(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"items": [training_env_svc.env_dto(e) for e in training_env_svc.list_envs(db, user.id)]}


@router.post("/training-envs")
def create_training_env(body: TrainingEnvBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    env = training_env_svc.create_env(
        db, user, body.model_dump(exclude_unset=True), secret=request.app.state.settings.fernet_secret,
    )
    db.commit()
    return training_env_svc.env_dto(env)


@router.get("/training-envs/{env_id}")
def get_training_env(env_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return training_env_svc.env_dto(training_env_svc.get_env(db, user.id, env_id))


@router.put("/training-envs/{env_id}")
def update_training_env(env_id: int, body: TrainingEnvBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    env = training_env_svc.update_env(
        db, user, env_id, body.model_dump(exclude_unset=True), secret=request.app.state.settings.fernet_secret,
    )
    db.commit()
    return training_env_svc.env_dto(env)


@router.delete("/training-envs/{env_id}")
def delete_training_env(env_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    training_env_svc.delete_env(db, user, env_id)
    db.commit()
    return {"ok": True}


@router.post("/training-envs/{env_id}/test")
def test_training_env(env_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    env = training_env_svc.get_env(db, user.id, env_id)
    return training_env_svc.test_connection(db, env, secret=request.app.state.settings.fernet_secret)


@router.get("/training-envs/{env_id}/gpu")
def training_env_gpu_usage(env_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """实时 GPU 利用率与显存占用（仅环境所有者；结果缓存 10 秒）。"""
    env = training_env_svc.get_env(db, user.id, env_id)
    from app.services import gpu_stats

    return gpu_stats.live_usage(env, secret=request.app.state.settings.fernet_secret)


class OverlayInstallBody(BaseModel):
    sudo_password: str | None = None


@router.post("/training-envs/{env_id}/overlay/check")
def check_training_env_overlay(env_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """探测远端 overlay 运行条件（不安装）；只允许环境所有者。"""
    env = training_env_svc.get_env(db, user.id, env_id)
    overlay = training_env_svc.probe_overlay(env, secret=request.app.state.settings.fernet_secret)
    db.commit()
    return {"ok": True, "overlay": overlay}


@router.post("/training-envs/{env_id}/overlay/install")
def install_training_env_overlay(env_id: int, body: OverlayInstallBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """安装 fuse-overlayfs（按需 sudo）；密码只用于本次安装，不落库、不写审计、不返回。"""
    env = training_env_svc.get_env(db, user.id, env_id)
    result = training_env_svc.install_overlay(
        db,
        env,
        sudo_password=body.sudo_password,
        secret=request.app.state.settings.fernet_secret,
    )
    sudo_used = bool(result.pop("_sudo_used", False))
    overlay = result.get("overlay") if isinstance(result.get("overlay"), dict) else {}
    db.add(AuditLog(
        firm_id=user.firm_id,
        user_id=user.id,
        action="env.overlay.install",
        detail={
            "env_id": env.id,
            "ok": bool(result.get("ok")),
            "installed": bool(result.get("installed")),
            "sudo_used": sudo_used,
            "status": overlay.get("status"),
        },
    ))
    db.commit()
    return result


@router.put("/projects/{project_id}/training-env")
def bind_project_training_env(project_id: int, body: ProjectTrainingEnvBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    project = proj_svc.get_owned_project(db, user, project_id)
    if body.env_id is not None:
        training_env_svc.ensure_kind(training_env_svc.get_env(db, user.id, body.env_id), "training")
    project.env_id = body.env_id
    db.commit()
    return {"ok": True, "env_id": project.env_id}


@router.put("/projects/{project_id}/test-env")
def bind_project_test_env(project_id: int, body: ProjectTrainingEnvBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    project = proj_svc.get_owned_project(db, user, project_id)
    if body.env_id is not None:
        training_env_svc.ensure_kind(training_env_svc.get_env(db, user.id, body.env_id), "test")
    project.test_env_id = body.env_id
    db.commit()
    return {"ok": True, "test_env_id": project.test_env_id}


@router.put("/projects/{project_id}/breeding-envs")
def bind_project_breeding_envs(project_id: int, body: BreedingEnvsBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """绑定/解绑项目繁衍环境（可多选，env_ids=[] 解绑全部）；返回去重并保持提交顺序的 id 列表。"""
    ids = proj_svc.set_project_breeding_envs(db, user, project_id, body.env_ids)
    return {"ok": True, "breed_env_ids": ids}


@router.put("/projects/chat-drafts/{draft_id}/training-env")
def bind_draft_training_env(draft_id: int, body: ProjectTrainingEnvBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """在草稿阶段绑定/切换/解绑运行环境（env_id=null 解绑）；返回与 GET 草稿一致的完整 DTO。"""
    draft = proj_svc.get_draft_for_user(db, user, draft_id)
    if draft.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    if body.env_id is not None:
        training_env_svc.ensure_kind(training_env_svc.get_env(db, user.id, body.env_id), "training")
    draft.env_id = body.env_id
    draft.contract = None
    db.commit()
    return _draft_response(db, user, draft, request.app.state.settings)


@router.put("/projects/chat-drafts/{draft_id}/test-env")
def bind_draft_test_env(draft_id: int, body: ProjectTrainingEnvBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """在草稿阶段绑定/切换/解绑测试环境（env_id=null 解绑）；返回与 GET 草稿一致的完整 DTO。"""
    draft = proj_svc.get_draft_for_user(db, user, draft_id)
    if draft.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    if body.env_id is not None:
        training_env_svc.ensure_kind(training_env_svc.get_env(db, user.id, body.env_id), "test")
    draft.test_env_id = body.env_id
    draft.contract = None
    db.commit()
    return _draft_response(db, user, draft, request.app.state.settings)


@router.put("/projects/chat-drafts/{draft_id}/breeding-envs")
def bind_draft_breeding_envs(draft_id: int, body: BreedingEnvsBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """在草稿阶段绑定/解绑繁衍环境（可多选，env_ids=[] 解绑全部）；返回与 GET 草稿一致的完整 DTO。"""
    draft = proj_svc.get_draft_for_user(db, user, draft_id)
    if draft.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    draft = proj_svc.set_draft_breeding_envs(db, user, draft_id, body.env_ids)
    return _draft_response(db, user, draft, request.app.state.settings)


# ---------- 评测集与基准管理 ----------
class EvalSetBody(BaseModel):
    name: str | None = None
    description: str | None = None
    kind: str | None = None
    tags: Any = None
    items: Any = None


class BenchmarkBody(BaseModel):
    eval_set_id: int | None = None
    name: str | None = None
    description: str | None = None
    metric: str | None = None
    baseline_value: Any = None
    target_value: Any = None
    higher_is_better: bool | None = None
    notes: str | None = None


@router.get("/eval-sets")
def list_eval_sets(
    q: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """当前用户的评测集列表（含用例数、基准数与标签）。"""
    from app.services import eval_sets as eval_svc

    return {"items": eval_svc.list_eval_sets(db, user, q=q)}


@router.post("/eval-sets")
def create_eval_set(body: EvalSetBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import eval_sets as eval_svc

    row = eval_svc.create_eval_set(db, user, body.model_dump(exclude_unset=True))
    db.commit()
    db.refresh(row)
    return eval_svc.eval_set_dto(db, row, detail=True)


@router.get("/eval-sets/{eval_set_id}")
def get_eval_set(eval_set_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import eval_sets as eval_svc

    row = eval_svc._owned_eval_set(db, user, eval_set_id)
    return eval_svc.eval_set_dto(db, row, detail=True)


@router.put("/eval-sets/{eval_set_id}")
def update_eval_set(eval_set_id: int, body: EvalSetBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import eval_sets as eval_svc

    row = eval_svc.update_eval_set(db, user, eval_set_id, body.model_dump(exclude_unset=True))
    db.commit()
    db.refresh(row)
    return eval_svc.eval_set_dto(db, row, detail=True)


@router.delete("/eval-sets/{eval_set_id}")
def delete_eval_set(eval_set_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import eval_sets as eval_svc

    eval_svc.delete_eval_set(db, user, eval_set_id)
    db.commit()
    return {"ok": True, "id": eval_set_id}


@router.get("/benchmarks")
def list_benchmarks(
    eval_set_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.services import eval_sets as eval_svc

    return {"items": [eval_svc.benchmark_dto(b) for b in eval_svc.list_benchmarks(db, user.id, eval_set_id=eval_set_id)]}


@router.post("/benchmarks")
def create_benchmark(body: BenchmarkBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import eval_sets as eval_svc

    row = eval_svc.create_benchmark(db, user, body.model_dump(exclude_unset=True))
    db.commit()
    db.refresh(row)
    return eval_svc.benchmark_dto(row)


@router.put("/benchmarks/{benchmark_id}")
def update_benchmark(benchmark_id: int, body: BenchmarkBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import eval_sets as eval_svc

    row = eval_svc.update_benchmark(db, user, benchmark_id, body.model_dump(exclude_unset=True))
    db.commit()
    db.refresh(row)
    return eval_svc.benchmark_dto(row)


@router.delete("/benchmarks/{benchmark_id}")
def delete_benchmark(benchmark_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import eval_sets as eval_svc

    eval_svc.delete_benchmark(db, user, benchmark_id)
    db.commit()
    return {"ok": True, "id": benchmark_id}
