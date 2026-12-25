"""对话附件（图片 / 文本）上传、存储、权限校验与多模态内容块构造。

- 存储：``<upload_dir>/<firm_id>/<uuid><ext>``，默认 ``backend/uploads/``（已加入 .gitignore）；
  数据库 ``uploaded_files`` 只记录相对路径，不对外暴露。
- 权限：上传需登录；下载 / 作为消息附件仅上传者或同 firm 用户可见（否则 404，不泄露存在性）。
- 送模型：图片读取本地文件以 ``data:<mime>;base64,...`` 内联为 OpenAI 内容块；
  文本附件带文件名拼进 user 文本并截断（``MAX_TEXT_ATTACHMENT_CHARS``）。
  仅文本 / 无附件时仍输出纯字符串，保持与所有 OpenAI 兼容上游的兼容性。
"""

from __future__ import annotations

import base64
import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.models import UploadedFile, User

MAX_UPLOAD_BYTES_DEFAULT = 10 * 1024 * 1024
MAX_ATTACHMENTS_PER_MESSAGE = 8
MAX_TEXT_ATTACHMENT_CHARS = 8000
MAX_IMAGE_INLINE_BYTES = 10 * 1024 * 1024

# 扩展名 -> 规范化 MIME（按扩展名判定类型，避免客户端伪造 content-type）
EXT_MIME: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".json": "application/json",
    ".csv": "text/csv",
    ".log": "text/plain",
    ".ini": "text/plain",
    ".cfg": "text/plain",
    ".yaml": "text/yaml",
    ".yml": "text/yaml",
    ".toml": "text/x-toml",
    ".py": "text/x-python",
    ".js": "text/javascript",
    ".jsx": "text/javascript",
    ".ts": "text/typescript",
    ".tsx": "text/typescript",
    ".css": "text/css",
    ".html": "text/html",
    ".sh": "text/x-shellscript",
    ".sql": "text/plain",
    ".c": "text/x-c",
    ".h": "text/x-c",
    ".cpp": "text/x-c++",
    ".java": "text/x-java",
    ".go": "text/x-go",
    ".rs": "text/x-rust",
}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
TEXT_EXTS = set(EXT_MIME) - IMAGE_EXTS
ALLOWED_MIMES = set(EXT_MIME.values())


def upload_root(settings) -> Path:
    """附件存储根目录：优先 ``settings.upload_dir``，否则 ``backend/uploads``。"""
    configured = str(getattr(settings, "upload_dir", "") or "").strip()
    if configured:
        return Path(configured)
    # app/services/uploads.py -> parents[2] == backend/
    return Path(__file__).resolve().parents[2] / "uploads"


def max_upload_bytes(settings) -> int:
    try:
        value = int(getattr(settings, "upload_max_bytes", 0) or 0)
    except (TypeError, ValueError):
        value = 0
    return value if value > 0 else MAX_UPLOAD_BYTES_DEFAULT


def file_kind(mime: str | None) -> str:
    return "image" if str(mime or "").lower().startswith("image/") else "text"


def file_dto(row: UploadedFile) -> dict:
    mime = str(row.mime or "")
    return {
        "id": int(row.id),
        "filename": str(row.filename or ""),
        "mime": mime,
        "size": int(row.size or 0),
        "url": f"/api/v1/uploads/{int(row.id)}",
        "kind": file_kind(mime),
    }


def _resolve_type(filename: str, content_type: str | None) -> tuple[str, str, str]:
    """返回 (规范化扩展名, 规范化 MIME, kind)；不在白名单时抛 415。"""
    name = Path(str(filename or "")).name
    ext = Path(name).suffix.lower()
    if ext in EXT_MIME:
        mime = EXT_MIME[ext]
        return ext, mime, file_kind(mime)
    declared = str(content_type or "").split(";")[0].strip().lower()
    if declared in ALLOWED_MIMES:
        for candidate_ext, candidate_mime in EXT_MIME.items():
            if candidate_mime == declared:
                return candidate_ext, declared, file_kind(declared)
    raise HTTPException(
        status_code=415,
        detail=(
            "不支持的文件类型：仅支持图片（png/jpeg/webp/gif）与文本 / 代码文件"
            "（txt/md/json 及常见代码扩展名）"
        ),
    )


def _clean_filename(filename: str | None) -> str:
    name = Path(str(filename or "")).name.strip()
    name = name.replace("\x00", "")
    return (name or "upload")[:200]


def save_upload(db: Session, user: User, file: UploadFile, settings) -> UploadedFile:
    """校验并保存一个上传文件；返回已 flush 的 UploadedFile 行（调用方 commit）。"""
    if user.firm_id is None:
        raise HTTPException(status_code=403, detail="平台管理员不能上传对话附件")
    filename = _clean_filename(file.filename)
    ext, mime, _kind = _resolve_type(filename, getattr(file, "content_type", None))
    limit = max_upload_bytes(settings)
    buf = bytearray()
    chunk_size = 256 * 1024
    while True:
        chunk = file.file.read(chunk_size)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > limit:
            raise HTTPException(
                status_code=413,
                detail=f"文件过大：单个附件不能超过 {limit // (1024 * 1024)} MB（{limit} 字节）",
            )
    data = bytes(buf)
    if not data:
        raise HTTPException(status_code=422, detail="文件内容为空")
    root = upload_root(settings)
    relative = f"{int(user.firm_id)}/{uuid.uuid4().hex}{ext}"
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    row = UploadedFile(
        firm_id=int(user.firm_id), user_id=int(user.id), filename=filename, mime=mime,
        size=len(data), path=relative,
    )
    db.add(row)
    db.flush()
    return row


def get_accessible_upload(db: Session, user: User, upload_id: int) -> UploadedFile:
    """下载 / 使用附件：仅上传者或同 firm 用户可见，其余一律 404（不泄露是否存在）。"""
    row = db.get(UploadedFile, int(upload_id))
    if row is None:
        raise HTTPException(status_code=404, detail="附件不存在或不可用")
    same_firm = user.firm_id is not None and int(row.firm_id) == int(user.firm_id)
    if not same_firm and int(row.user_id) != int(user.id or 0):
        raise HTTPException(status_code=404, detail="附件不存在或不可用")
    return row


def resolve_attachment_descriptors(db: Session, user: User, attachment_ids) -> list[dict]:
    """把消息提交里的 ``attachments: [upload_id, ...]`` 解析为持久化描述列表。

    仅允许同一 firm 且属于当前用户的上传（越权或不存在统一 404，不泄露存在性）。
    """
    if attachment_ids is None:
        return []
    if not isinstance(attachment_ids, (list, tuple)):
        raise HTTPException(status_code=422, detail="attachments 必须是附件 id 数组")
    if len(attachment_ids) > MAX_ATTACHMENTS_PER_MESSAGE:
        raise HTTPException(status_code=422, detail=f"单条消息最多 {MAX_ATTACHMENTS_PER_MESSAGE} 个附件")
    out: list[dict] = []
    seen: set[int] = set()
    for raw in attachment_ids:
        if isinstance(raw, bool) or not isinstance(raw, (int, str)):
            raise HTTPException(status_code=422, detail="attachments 仅支持附件 id（整数）")
        try:
            upload_id = int(raw)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="attachments 仅支持附件 id（整数）") from exc
        if upload_id in seen:
            continue
        seen.add(upload_id)
        row = db.get(UploadedFile, upload_id)
        if (
            row is None
            or user.firm_id is None
            or int(row.firm_id) != int(user.firm_id)
            or int(row.user_id) != int(user.id)
        ):
            raise HTTPException(status_code=404, detail="附件不存在或不可用")
        out.append(file_dto(row))
    return out


def normalize_descriptors(raw) -> list[dict]:
    """把持久化 / 事件数据里的 attachments 归一化成描述列表（保持兼容旧数据）。"""
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            upload_id = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        mime = str(item.get("mime") or "")
        out.append({
            "id": upload_id,
            "filename": str(item.get("filename") or ""),
            "mime": mime,
            "size": int(item.get("size") or 0),
            "url": str(item.get("url") or f"/api/v1/uploads/{upload_id}"),
            "kind": str(item.get("kind") or file_kind(mime)),
        })
    return out


def attachment_ids(raw) -> list[int]:
    """从持久化描述里取出附件 id 列表（按上传记录重新读取最新信息时使用）。"""
    return [item["id"] for item in normalize_descriptors(raw)]


def row_path(settings, row: UploadedFile, root: Path | None = None) -> Path | None:
    """按存储根目录解析上传记录的绝对路径；越界（路径穿越）返回 None。"""
    base_root = (root if root is not None else upload_root(settings)).resolve()
    relative = str(row.path or "").replace("\\", "/").lstrip("/")
    target = (base_root / relative).resolve()
    try:
        target.relative_to(base_root)
    except ValueError:
        return None
    return target


def _read_text(path: Path, limit: int = MAX_TEXT_ATTACHMENT_CHARS) -> str:
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    if len(text) > limit:
        return text[:limit] + "\n…（附件内容过长，已截断）…"
    return text


def _image_data_url(path: Path, mime: str, size: int | None = None) -> str:
    if size is not None and size > MAX_IMAGE_INLINE_BYTES:
        return ""
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    if not data or len(data) > MAX_IMAGE_INLINE_BYTES:
        return ""
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{mime or 'image/png'};base64,{encoded}"


def build_user_content(db: Session | None, text: str, attachments, settings=None, *, root: Path | None = None):
    """构造送模型的 user 消息 content。

    - 无图片附件：返回纯字符串（原文 + 文本附件内容，带文件名并按上限截断）；
    - 有图片附件：返回 OpenAI 内容块数组 ``[text, image_url, ...]``（图片以 data URL 内联）；
    - 附件记录缺失 / 文件不可读时优雅降级为文字说明，不影响本轮对话。
    ``root`` 为存储根目录（由各对话链路从 ``app_state`` / ``settings`` 解析后传入，缺省 ``backend/uploads``）。
    """
    base = str(text or "")
    descriptors = normalize_descriptors(attachments)
    if not descriptors:
        return base
    notes: list[str] = []
    images: list[dict] = []
    for desc in descriptors:
        filename = desc.get("filename") or f"附件#{desc['id']}"
        row = db.get(UploadedFile, int(desc["id"])) if db is not None else None
        mime = str((getattr(row, "mime", "") if row is not None else "") or desc.get("mime") or "")
        kind = file_kind(mime) if mime else str(desc.get("kind") or "text")
        if row is None:
            notes.append(f"\n\n【附件：{filename}（已失效，未读取）】")
            continue
        target = row_path(settings, row, root)
        if target is None or not target.exists():
            notes.append(f"\n\n【附件：{filename}（文件不可读，未读取）】")
            continue
        if kind == "image":
            url = _image_data_url(target, mime, int(row.size or 0))
            if url:
                images.append({"url": url})
            else:
                notes.append(f"\n\n【图片：{filename}（过大或不可读，未内联）】")
        else:
            body = _read_text(target)
            if body.strip():
                notes.append(f"\n\n【附件：{filename}】\n{body}")
            else:
                notes.append(f"\n\n【附件：{filename}（空文件）】")
    combined = base + "".join(notes)
    if images:
        text_block = combined if combined.strip() else "用户发送了图片附件，请结合图片内容回答。"
        return [
            {"type": "text", "text": text_block},
            *[{"type": "image_url", "image_url": {"url": image["url"]}} for image in images],
        ]
    return combined
