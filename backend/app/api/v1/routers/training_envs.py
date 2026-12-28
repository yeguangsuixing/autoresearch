"""训练 / 测试 / 繁衍环境与绑定（/training-envs*、项目与草稿的环境绑定）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    AuditLog,
    User,
)
from app.services import projects as proj_svc
from app.services import training_env as training_env_svc

from ._common import _draft_response

router = APIRouter()


class BreedingEnvsBody(BaseModel):
    # 用 Any 接收，由服务层严格校验每项必须是整数（拒绝 bool / 字符串）；缺失或非数组由 Pydantic 返回 422
    env_ids: list[Any]


class GeneralEnvsBody(BaseModel):
    # 通用环境绑定请求体，结构同 BreedingEnvsBody：每项由服务层严格校验为整数环境 id
    env_ids: list[Any]


class TrainingEnvBody(BaseModel):
    name: str | None = None
    kind: str | None = None  # training | test | breeding | general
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


# ---------- training environments (SSH remote) ----------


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


@router.put("/projects/{project_id}/general-envs")
def bind_project_general_envs(project_id: int, body: GeneralEnvsBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """绑定/解绑项目通用环境（可多选，env_ids=[] 解绑全部）；返回去重并保持提交顺序的 id 列表。"""
    ids = proj_svc.set_project_general_envs(db, user, project_id, body.env_ids)
    return {"ok": True, "general_env_ids": ids}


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


@router.put("/projects/chat-drafts/{draft_id}/general-envs")
def bind_draft_general_envs(draft_id: int, body: GeneralEnvsBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """在草稿阶段绑定/解绑通用环境（可多选，env_ids=[] 解绑全部）；返回与 GET 草稿一致的完整 DTO。"""
    draft = proj_svc.get_draft_for_user(db, user, draft_id)
    if draft.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    draft = proj_svc.set_draft_general_envs(db, user, draft_id, body.env_ids)
    return _draft_response(db, user, draft, request.app.state.settings)
