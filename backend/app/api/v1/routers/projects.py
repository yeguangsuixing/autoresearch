"""项目列表与项目设置（/projects、/projects/{project_id}/*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    AuditLog,
    ConversationDraft,
    User,
)
from app.services import contract as contract_svc
from app.services import projects as proj_svc

from ._common import _draft_response
from ._models import MessageBody, RowsBody, TestBody

router = APIRouter()


class TestKindBody(BaseModel):
    kind: str = ""


class TestDeleteBody(BaseModel):
    name: str
    path: str = ""  # 可选：同时给出时按「名称 + 路径」精确匹配


class TaskTypeBody(BaseModel):
    task_type: str


class ShareBody(BaseModel):
    share: bool


class ProfileBody(BaseModel):
    values: list[str]
    brief: str = ""


class RunCommandBody(BaseModel):
    command: str = ""


class ModifyDraftBody(BaseModel):
    # 让项目草稿 Agent 自动修复训练契约：按项目当前契约校验结果生成修复指令并预置到修改草稿
    auto_fix_contract: bool = False
    # 可选初始指令（非契约修复的通用入口）；与 auto_fix_contract 同时给出时作为补充说明拼在修复指令末尾
    message: str = ""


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


@router.post("/projects/{project_id}/modify-drafts")
def create_modify_draft(
    project_id: int, request: Request, body: ModifyDraftBody | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    project = proj_svc.get_owned_project(db, user, project_id)
    auto_fix = bool(body and body.auto_fix_contract)
    extra = str((body.message if body else "") or "").strip()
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
        if (auto_fix or extra) and existing.status == "draft":
            instruction = ""
            if auto_fix:
                instruction = contract_svc.contract_fix_instruction(getattr(project, "contract", None))
                if extra:
                    instruction += "\n\n补充说明：" + extra
            elif extra:
                instruction = extra
            if instruction and not proj_svc.contract_fix_pending(existing, project):
                # 复用未完成的修改草稿：追加一条新的初始指令（契约修复或消息），已有且尚未被 Agent 消费时不重复追加
                existing.contract_fix_prompt = instruction if auto_fix else None
                proj_svc.prepare_initial_message(db, user, project, existing, instruction)
                db.commit()
        return _draft_response(db, user, existing, request.app.state.settings)
    d = proj_svc.create_draft(db, user, "modify", project_id, auto_fix_contract=auto_fix, message=extra)
    db.commit()
    return _draft_response(db, user, d, request.app.state.settings)


@router.get("/projects/{project_id}")
def get_project(project_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    p = proj_svc.get_project_or_404(db, user, project_id)
    return proj_svc.project_dto(db, p, user)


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
    return proj_svc.append_test(db, user, project_id, body.name, body.path, body.description, body.kind, body.meta)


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
