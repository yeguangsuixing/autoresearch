"""跨 router 共用的辅助函数（由 routes.py 拆分而来，routes.py 仍 re-export 以保持兼容）。"""

from sqlalchemy.orm import Session

from app.models import (
    Project,
    TrainingEnv,
    User,
)
from app.services import chat_runtime
from app.services import projects as proj_svc
from app.services import training_env as training_env_svc
from app.services import uploads as uploads_svc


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
