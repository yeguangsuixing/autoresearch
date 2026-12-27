"""对话附件上传 / 下载（/uploads*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    User,
)
from app.services import uploads as uploads_svc

router = APIRouter()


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
