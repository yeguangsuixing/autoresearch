"""训练环境（SSH 远端裸机）服务层：凭据加密存储、DTO、CRUD 与连接测试。

凭据（密码 / 私钥 / 私钥口令）复用 ``core/security.py`` 的 Fernet 加解密，只存密文；
任何 DTO 都不返回密文或明文，仅返回 has_password / has_private_key 布尔标记。
"""

from __future__ import annotations

import re
import shlex

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import decrypt_secret, encrypt_secret
from app.db.base import local_str, utcnow
from app.models import ConversationDraft, Project, TrainingEnv, User
from app.services import remote_ssh

AUTH_TYPES = ("password", "key")
DEFAULT_REMOTE_ROOT = "/tmp/orbit"
WORKSPACE_MODES = ("auto", "overlay", "worktree", "copy")
# 数据目录指纹校验每个目录的超时范围（秒）
MANIFEST_TIMEOUT_MIN_SECONDS = 1.0
MANIFEST_TIMEOUT_MAX_SECONDS = 120.0


# ---------------------------------------------------------------- 凭据工具
def _secret(secret: str | None) -> str:
    return secret or get_settings().fernet_secret


def _decrypt_credential(value: str | None, secret: str) -> str | None:
    if not value:
        return None
    try:
        return decrypt_secret(value, secret)
    except Exception as exc:
        raise ValueError("凭据解密失败，请重新填写密码或私钥") from exc


def target_for(env: TrainingEnv, *, secret: str | None = None) -> remote_ssh.RemoteTarget:
    """把 TrainingEnv 转成 RemoteTarget（解密凭据；返回值含敏感信息，切勿写日志或返回给前端）。"""
    key = _secret(secret)
    auth_type = (env.auth_type or "password").strip().lower()
    password = _decrypt_credential(env.password_enc, key) if auth_type == "password" else None
    private_key = _decrypt_credential(env.private_key_enc, key) if auth_type == "key" else None
    passphrase = _decrypt_credential(env.passphrase_enc, key) if auth_type == "key" else None
    return remote_ssh.RemoteTarget(
        host=env.host or "",
        port=int(env.port or 22),
        username=env.username or "",
        auth_type=auth_type,
        password=password,
        private_key=private_key,
        passphrase=passphrase,
        host_key_fp=env.host_key_fp or None,
        cache_key=f"env:{env.id}" if env.id else None,
    )


# ---------------------------------------------------------------- DTO
def _dt(value):
    return local_str(value)


ENV_KINDS = {"training": "训练环境", "test": "测试环境", "breeding": "繁衍环境", "general": "通用环境"}
ENV_KIND_DEFAULT = "training"


def env_kind(env: TrainingEnv | None) -> str:
    """环境类型；历史数据为空时视为 training。"""
    kind = str(getattr(env, "kind", "") or "").strip()
    return kind if kind in ENV_KINDS else ENV_KIND_DEFAULT


def _validate_kind(value, default: str = ENV_KIND_DEFAULT) -> str:
    kind = str(value or "").strip()
    if not kind:
        return default
    if kind not in ENV_KINDS:
        raise HTTPException(status_code=422, detail="环境类型只能是 training / test / breeding / general")
    return kind


def ensure_kind(env: TrainingEnv, expected: str) -> None:
    """绑定校验：项目训练/测试/繁衍/通用槽位只能选对应类型的环境。"""
    actual = env_kind(env)
    if actual != expected:
        raise HTTPException(
            status_code=422,
            detail=f"该操作需要{ENV_KINDS[expected]}，而「{env.name}」是{ENV_KINDS.get(actual, actual)}",
        )


def env_dto(env: TrainingEnv) -> dict:
    """前端用 DTO：只暴露是否已设置凭据，不含任何密文/明文。"""
    return {
        "id": env.id,
        "name": env.name,
        "host": env.host,
        "port": env.port,
        "username": env.username,
        "auth_type": env.auth_type,
        "has_password": bool(env.password_enc),
        "has_private_key": bool(env.private_key_enc),
        "host_key_fp": env.host_key_fp,
        "remote_root": env.remote_root,
        "reference_dir": env.reference_dir or "",
        "activate_cmd": env.activate_cmd,
        "max_parallel": env.max_parallel,
        "manifest_timeout_seconds": env.manifest_timeout_seconds,
        "workspace_mode": env.workspace_mode or "auto",
        "seed_allowlist": env.seed_allowlist or [],
        "kind": env_kind(env),
        "kind_label": ENV_KINDS[env_kind(env)],
        "note": env.note,
        "last_status": env.last_status,
        "last_error": env.last_error,
        "last_check_at": _dt(env.last_check_at),
        "last_probe": env.last_probe,
        "overlay": env.overlay or overlay_default(),
        "env_lock": env.env_lock or "",
        "created_at": _dt(env.created_at),
        "updated_at": _dt(env.updated_at),
    }


def env_summary(env: TrainingEnv | None) -> dict | None:
    """草稿/项目响应里展示用的精简摘要（不含凭据）。"""
    if env is None:
        return None
    return {
        "id": env.id,
        "name": env.name,
        "host": env.host,
        "port": env.port,
        "username": env.username,
        "remote_root": env.remote_root,
        "reference_dir": env.reference_dir or "",
    }


def parse_probe_gpus(lines) -> list[dict]:
    """把 last_probe.gpus（nvidia-smi -L 行）解析成 [{index, name, label}]。"""
    out: list[dict] = []
    for raw in lines if isinstance(lines, list) else []:
        line = str(raw or "").strip()
        if not line:
            continue
        text = line
        head = text.split(":", 1)
        if len(head) == 2 and head[0].strip().upper().startswith("GPU"):
            text = head[1].strip()
        text = re.sub(r"\s*\(UUID:[^)]*\)\s*$", "", text, flags=re.I).strip()
        idx = len(out)
        out.append({"index": idx, "name": text, "label": f"GPU {idx} · {text}"})
    return out


def _clamp(value: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(value)))


def resource_options(env: TrainingEnv | None) -> dict:
    """目标创建弹窗使用的计算资源选项：未绑定环境为模拟模式；绑定环境时按探测结果给出 GPU / CPU 上限。"""
    if env is None:
        return {
            "mode": "sim", "env_id": None, "env_name": "", "max_parallel": None, "probed": False,
            "cpu_count": None, "gpus": [], "has_gpu": False, "cpu_max": 50, "slot_max": 50,
        }
    probe = env.last_probe if isinstance(env.last_probe, dict) else {}
    probed = bool(env.last_probe)
    raw_cpu = probe.get("cpu_count")
    cpu_count = 0
    if isinstance(raw_cpu, (int, float)) and not isinstance(raw_cpu, bool) and raw_cpu > 0:
        cpu_count = int(raw_cpu)
    gpus = parse_probe_gpus(probe.get("gpus") if isinstance(probe.get("gpus"), list) else [])
    max_parallel = env.max_parallel if isinstance(env.max_parallel, int) and env.max_parallel > 0 else None
    cpu_max = _clamp(max_parallel or (cpu_count or 50), 1, 50)
    slot_max = _clamp(max_parallel or 50, 1, 50)
    return {
        "mode": "ssh", "env_id": env.id, "env_name": env.name, "max_parallel": env.max_parallel,
        "probed": probed, "cpu_count": cpu_count or None, "gpus": gpus, "has_gpu": bool(gpus),
        "cpu_max": cpu_max, "slot_max": slot_max,
    }


# ---------------------------------------------------------------- 校验
def _clean_optional(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _validate_name(value) -> str:
    name = str(value).strip() if value is not None else ""
    if not name:
        raise HTTPException(status_code=422, detail="请填写训练环境名称")
    if len(name) > 120:
        raise HTTPException(status_code=422, detail="训练环境名称不能超过 120 个字符")
    return name


def _validate_host(value) -> str:
    host = str(value).strip() if value is not None else ""
    if not host:
        raise HTTPException(status_code=422, detail="请填写 SSH 主机地址")
    if any(ch.isspace() for ch in host):
        raise HTTPException(status_code=422, detail="SSH 主机地址不能包含空白字符")
    if len(host) > 255:
        raise HTTPException(status_code=422, detail="SSH 主机地址不能超过 255 个字符")
    return host


def _validate_port(value) -> int:
    if value is None or value == "":
        return 22
    try:
        port = int(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="SSH 端口必须是整数") from exc
    if not 1 <= port <= 65535:
        raise HTTPException(status_code=422, detail="SSH 端口必须在 1-65535 之间")
    return port


def _validate_username(value) -> str:
    username = str(value).strip() if value is not None else ""
    if not username:
        raise HTTPException(status_code=422, detail="请填写 SSH 用户名")
    if any(ch.isspace() for ch in username):
        raise HTTPException(status_code=422, detail="SSH 用户名不能包含空白字符")
    if len(username) > 120:
        raise HTTPException(status_code=422, detail="SSH 用户名不能超过 120 个字符")
    return username


def _validate_auth_type(value) -> str:
    auth_type = str(value).strip().lower() if value is not None else "password"
    if auth_type not in AUTH_TYPES:
        raise HTTPException(status_code=422, detail="认证方式只能是 password（密码）或 key（私钥）")
    return auth_type


def _validate_remote_root(value, default: str) -> str:
    root = str(value).strip() if value is not None else ""
    if not root:
        root = default or DEFAULT_REMOTE_ROOT
    if len(root) > 500:
        raise HTTPException(status_code=422, detail="远端工作根目录不能超过 500 个字符")
    return root


def _validate_reference_dir(value) -> str:
    ref = str(value).strip() if value is not None else ""
    if len(ref) > 500:
        raise HTTPException(status_code=422, detail="参考训练工程目录不能超过 500 个字符")
    return ref


def _validate_activate_cmd(value) -> str | None:
    cmd = _clean_optional(value)
    if cmd is not None and len(cmd) > 500:
        raise HTTPException(status_code=422, detail="环境激活命令不能超过 500 个字符")
    return cmd


def _validate_workspace_mode(value, default: str = "auto") -> str:
    raw = str(value).strip().lower() if value is not None else default
    if not raw:
        raw = default
    if raw not in WORKSPACE_MODES:
        raise HTTPException(status_code=422, detail="工作目录模式仅支持 auto / overlay / worktree / copy")
    return raw


def _validate_seed_allowlist(value) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise HTTPException(status_code=422, detail="白名单必须是字符串数组")
    out: list[str] = []
    for raw in value:
        if not isinstance(raw, str):
            raise HTTPException(status_code=422, detail="白名单必须是字符串数组")
        item = raw.strip().replace("\\", "/")
        while item.startswith("./"):
            item = item[2:]
        item = item.lstrip("/")
        if not item:
            continue
        if ".." in item.split("/"):
            raise HTTPException(status_code=422, detail="白名单不能包含 .. 路径")
        if len(item) > 200:
            raise HTTPException(status_code=422, detail="白名单单条不能超过 200 字符")
        if item not in out:
            out.append(item)
    if len(out) > 20:
        raise HTTPException(status_code=422, detail="白名单最多 20 条")
    return out


def _validate_max_parallel(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        n = int(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="并发实验上限必须是正整数或留空") from exc
    if n < 1:
        raise HTTPException(status_code=422, detail="并发实验上限必须为正整数（留空表示不额外限制）")
    return n


def _validate_manifest_timeout(value) -> float | None:
    """数据目录指纹校验每个目录的超时（秒）；空值回退默认 3 秒，合法范围 1–120。"""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise HTTPException(status_code=422, detail="数据目录校验超时需在 1–120 秒之间")
    try:
        seconds = float(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="数据目录校验超时需在 1–120 秒之间") from exc
    if not (MANIFEST_TIMEOUT_MIN_SECONDS <= seconds <= MANIFEST_TIMEOUT_MAX_SECONDS):  # NaN 也在此被拒绝
        raise HTTPException(status_code=422, detail="数据目录校验超时需在 1–120 秒之间")
    return seconds


# ---------------------------------------------------------------- CRUD
def list_envs(db: Session, user_id: int) -> list[TrainingEnv]:
    return list(
        db.scalars(select(TrainingEnv).where(TrainingEnv.owner_id == user_id).order_by(TrainingEnv.id)).all()
    )


def get_env(db: Session, user_id: int, env_id: int) -> TrainingEnv:
    """取当前用户自己的训练环境；他人的环境视为不存在（404）。"""
    env = db.get(TrainingEnv, env_id)
    if env is None or env.owner_id != user_id:
        raise HTTPException(status_code=404, detail="训练环境不存在或无权访问")
    return env


# ---------------------------------------------------------------- 繁衍环境 id 列表工具
def normalize_env_ids(raw) -> list[int]:
    """规范环境 id 列表：只保留正整数，去重并保持原顺序（读取旧数据 / JSON 时容错，不抛异常）。"""
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[int] = []
    seen: set[int] = set()
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
            continue
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def valid_envs_for_owner(db: Session, owner_id: int, raw_ids) -> list[TrainingEnv]:
    """按 raw_ids 顺序返回有效环境（存在且 owner_id 匹配），自动忽略无效 / 他人 / 重复 id。"""
    ids = normalize_env_ids(raw_ids)
    if not ids:
        return []
    rows = db.scalars(
        select(TrainingEnv).where(TrainingEnv.id.in_(ids), TrainingEnv.owner_id == owner_id)
    ).all()
    by_id = {e.id: e for e in rows}
    return [by_id[i] for i in ids if i in by_id]


def clean_submitted_env_ids(db: Session, user_id: int, raw_ids, expected_kind: str | None = None) -> list[int]:
    """校验并规范用户提交的 env id 列表：类型错误 422，不存在或他人的环境 404；去重并保持提交顺序。

    expected_kind 非空时要求每个环境都是该类型（训练 / 测试 / 繁衍 / 通用）。
    """
    if not isinstance(raw_ids, (list, tuple)):
        raise HTTPException(status_code=422, detail="env_ids 必须是环境 id 数组")
    out: list[int] = []
    seen: set[int] = set()
    for item in raw_ids:
        if isinstance(item, bool) or not isinstance(item, int):
            raise HTTPException(status_code=422, detail="env_ids 必须是环境 id 数组")
        if item in seen:
            continue
        seen.add(item)
        env = get_env(db, user_id, item)  # 不存在或属于他人 -> 404
        if expected_kind:
            ensure_kind(env, expected_kind)
        out.append(item)
    return out


def create_env(db: Session, user: User, payload: dict, *, secret: str | None = None) -> TrainingEnv:
    key = _secret(secret)
    payload = payload or {}
    name = _validate_name(payload.get("name"))
    host = _validate_host(payload.get("host"))
    port = _validate_port(payload.get("port", 22))
    username = _validate_username(payload.get("username"))
    auth_type = _validate_auth_type(payload.get("auth_type", "password"))
    password = str(payload.get("password") or "")
    private_key = str(payload.get("private_key") or "").strip()
    passphrase = str(payload.get("passphrase") or "")
    if auth_type == "password" and not password:
        raise HTTPException(status_code=422, detail="密码认证需要填写 SSH 密码")
    if auth_type == "key" and not private_key:
        raise HTTPException(status_code=422, detail="密钥认证需要填写 SSH 私钥")
    remote_root = _validate_remote_root(payload.get("remote_root"), DEFAULT_REMOTE_ROOT)
    reference_dir = _validate_reference_dir(payload.get("reference_dir"))
    activate_cmd = _validate_activate_cmd(payload.get("activate_cmd"))
    kind = _validate_kind(payload.get("kind"))
    max_parallel = _validate_max_parallel(payload.get("max_parallel"))
    manifest_timeout_seconds = _validate_manifest_timeout(payload.get("manifest_timeout_seconds"))
    workspace_mode = _validate_workspace_mode(payload.get("workspace_mode"))
    seed_allowlist = _validate_seed_allowlist(payload.get("seed_allowlist"))
    note = _clean_optional(payload.get("note"))
    env = TrainingEnv(
        kind=kind,
        owner_id=user.id,
        name=name,
        host=host,
        port=port,
        username=username,
        auth_type=auth_type,
        password_enc=encrypt_secret(password, key) if auth_type == "password" else None,
        private_key_enc=encrypt_secret(private_key, key) if auth_type == "key" else None,
        passphrase_enc=encrypt_secret(passphrase, key) if (auth_type == "key" and passphrase) else None,
        remote_root=remote_root,
        workspace_mode=workspace_mode,
        seed_allowlist=seed_allowlist,
        reference_dir=reference_dir,
        activate_cmd=activate_cmd,
        max_parallel=max_parallel,
        manifest_timeout_seconds=manifest_timeout_seconds,
        note=note,
    )
    db.add(env)
    db.flush()
    return env


def update_env(db: Session, user: User, env_id: int, payload: dict, *, secret: str | None = None) -> TrainingEnv:
    """更新训练环境。凭据字段为空字符串或 None 时保持原值；切换 auth_type 时清理无关凭据字段。"""
    key = _secret(secret)
    env = get_env(db, user.id, env_id)
    payload = payload or {}

    old_host, old_port = env.host, env.port
    old_username, old_auth_type = env.username, env.auth_type
    if "name" in payload:
        env.name = _validate_name(payload.get("name"))
    if "host" in payload:
        env.host = _validate_host(payload.get("host"))
    if "port" in payload:
        env.port = _validate_port(payload.get("port"))
    if "username" in payload:
        env.username = _validate_username(payload.get("username"))
    if "auth_type" in payload and payload.get("auth_type") is not None:
        env.auth_type = _validate_auth_type(payload.get("auth_type"))
    if "remote_root" in payload:
        env.remote_root = _validate_remote_root(payload.get("remote_root"), env.remote_root or DEFAULT_REMOTE_ROOT)
    if "reference_dir" in payload:
        env.reference_dir = _validate_reference_dir(payload.get("reference_dir"))
    if "activate_cmd" in payload:
        env.activate_cmd = _validate_activate_cmd(payload.get("activate_cmd"))
    if "max_parallel" in payload:
        env.max_parallel = _validate_max_parallel(payload.get("max_parallel"))
    if "manifest_timeout_seconds" in payload:
        env.manifest_timeout_seconds = _validate_manifest_timeout(payload.get("manifest_timeout_seconds"))
    if "kind" in payload and payload.get("kind") is not None:
        env.kind = _validate_kind(payload.get("kind"), default=env_kind(env))
    if "workspace_mode" in payload:
        env.workspace_mode = _validate_workspace_mode(payload.get("workspace_mode"), env.workspace_mode or "auto")
    if "seed_allowlist" in payload:
        env.seed_allowlist = _validate_seed_allowlist(payload.get("seed_allowlist"))
    if "note" in payload:
        env.note = _clean_optional(payload.get("note"))

    auth_type = (env.auth_type or "password").strip().lower()
    password = payload.get("password")
    private_key = payload.get("private_key")
    passphrase = payload.get("passphrase")
    if auth_type == "password":
        if password:
            env.password_enc = encrypt_secret(str(password), key)
        env.private_key_enc = None
        env.passphrase_enc = None
        if not env.password_enc:
            raise HTTPException(status_code=422, detail="密码认证需要填写 SSH 密码")
    else:
        if private_key and str(private_key).strip():
            env.private_key_enc = encrypt_secret(str(private_key).strip(), key)
        if passphrase:
            env.passphrase_enc = encrypt_secret(str(passphrase), key)
        env.password_enc = None
        if not env.private_key_enc:
            raise HTTPException(status_code=422, detail="密钥认证需要填写 SSH 私钥")

    target_changed = (
        env.host != old_host
        or env.port != old_port
        or env.username != old_username
        or (env.auth_type or "").strip().lower() != (old_auth_type or "").strip().lower()
    )
    credentials_changed = bool(password) or bool(private_key) or bool(passphrase)
    if env.host != old_host or env.port != old_port:
        # 换了主机，旧主机指纹与探测结果不再可信，清空后下次测试连接重新记录
        env.host_key_fp = None
        env.last_status = None
        env.last_error = None
        env.last_check_at = None
        env.last_probe = None
    if target_changed or credentials_changed:
        # 连接目标或凭据变了，旧的 overlay 探测结果失效
        env.overlay = None
    db.flush()
    return env


def delete_env(db: Session, user: User, env_id: int) -> None:
    """删除训练环境：解绑所有引用它的项目与草稿，并关闭缓存的 SSH 连接。"""
    env = get_env(db, user.id, env_id)
    env_key = env.id
    for project in db.scalars(select(Project).where(Project.env_id == env.id)).all():
        project.env_id = None
    for project in db.scalars(select(Project).where(Project.test_env_id == env.id)).all():
        project.test_env_id = None
    for draft in db.scalars(select(ConversationDraft).where(ConversationDraft.env_id == env.id)).all():
        draft.env_id = None
        draft.contract = None
    for draft in db.scalars(select(ConversationDraft).where(ConversationDraft.test_env_id == env.id)).all():
        draft.test_env_id = None
        draft.contract = None
    # 繁衍环境是多选 JSON 列表：移除该环境 id 并保留其余绑定顺序（赋新 list 以触发 JSON 列变更检测）
    for project in db.scalars(select(Project).where(Project.breed_env_ids.is_not(None))).all():
        ids = normalize_env_ids(project.breed_env_ids)
        if env.id in ids:
            project.breed_env_ids = [i for i in ids if i != env.id]
    for draft in db.scalars(select(ConversationDraft).where(ConversationDraft.breed_env_ids.is_not(None))).all():
        ids = normalize_env_ids(draft.breed_env_ids)
        if env.id in ids:
            draft.breed_env_ids = [i for i in ids if i != env.id]
    # 通用环境同样是多选 JSON 列表：移除该环境 id 并保留其余绑定顺序
    for project in db.scalars(select(Project).where(Project.general_env_ids.is_not(None))).all():
        ids = normalize_env_ids(project.general_env_ids)
        if env.id in ids:
            project.general_env_ids = [i for i in ids if i != env.id]
    for draft in db.scalars(select(ConversationDraft).where(ConversationDraft.general_env_ids.is_not(None))).all():
        ids = normalize_env_ids(draft.general_env_ids)
        if env.id in ids:
            draft.general_env_ids = [i for i in ids if i != env.id]
    db.flush()
    db.delete(env)
    db.flush()
    try:
        remote_ssh.close(f"env:{env_key}")
    except Exception:
        pass


# ---------------------------------------------------------------- 连接测试
def _fail(db: Session, env: TrainingEnv, message: str, now) -> dict:
    env.last_status = "error"
    env.last_error = message
    env.last_check_at = now
    try:
        from app.services import ops_notifications

        ops_notifications.note_env_failure(db, env, message)
    except Exception:  # noqa: BLE001 通知失败不影响连接测试结果
        pass
    db.commit()
    return {
        "ok": False,
        "message": message,
        "fingerprint": env.host_key_fp,
        "probe": env.last_probe,
        "env": env_dto(env),
    }


ENV_LOCK_COMMAND = (
    "echo '== pip freeze =='; (pip freeze 2>/dev/null || true) | head -n 200; "
    "echo '== conda list =='; (conda list 2>/dev/null || true) | head -n 200"
)
ENV_LOCK_MAX_BYTES = 20 * 1024


def collect_env_lock(target) -> str | None:
    """采集远端依赖快照（pip freeze / conda list），失败返回 None。"""
    try:
        res = remote_ssh.run(target, ENV_LOCK_COMMAND, timeout=8.0, max_output=40000)
    except Exception:  # noqa: BLE001 快照失败不影响连接结论
        return None
    text = (getattr(res, "stdout", "") or "").strip()
    if not text:
        return None
    return text[:ENV_LOCK_MAX_BYTES]


def test_connection(db: Session, env: TrainingEnv, *, secret: str | None = None) -> dict:
    """探测远端并更新 env 的检查状态；任何异常都转为 ok:false 结果，不抛 500。

    - 首次成功且 env.host_key_fp 为空时写回 probe 返回的 fingerprint；
    - 之后连接使用已保存指纹校验，不匹配时 probe 抛 RemoteHostKeyError（或 probe 返回的指纹
      不一致），记为失败且不覆盖原指纹。
    """
    key = _secret(secret)
    now = utcnow()
    try:
        target = target_for(env, secret=key)
    except Exception as exc:
        return _fail(db, env, str(exc) or "读取训练环境凭据失败", now)
    try:
        result = remote_ssh.probe(
            target,
            remote_root=env.remote_root or DEFAULT_REMOTE_ROOT,
            reference_dir=env.reference_dir or "",
            activate_cmd=env.activate_cmd or None,
        )
    except remote_ssh.RemoteError as exc:
        return _fail(db, env, str(exc).strip() or "SSH 连接失败", now)
    except Exception as exc:
        return _fail(db, env, f"测试连接失败：{exc}", now)

    probe_result = result if isinstance(result, dict) else {}
    reported_fp = str(probe_result.get("fingerprint") or "").strip()
    if env.host_key_fp and reported_fp and not remote_ssh.fingerprints_match(env.host_key_fp, reported_fp):
        return _fail(
            db,
            env,
            f"远端主机指纹已变化：期望 {env.host_key_fp}，实际 {reported_fp}，已拒绝连接。",
            now,
        )
    if not env.host_key_fp and reported_fp:
        env.host_key_fp = reported_fp
    try:
        from app.services import ops_notifications

        ops_notifications.note_env_success(db, env)
    except Exception:  # noqa: BLE001 通知失败不影响连接测试结果
        pass
    env.last_status = "ok"
    env.last_error = None
    env.last_check_at = now
    env.last_probe = probe_result
    # 顺带记录依赖快照，便于复现（失败不影响连接成功）
    lock = collect_env_lock(target)
    if lock:
        env.env_lock = lock
    db.commit()
    return {
        "ok": True,
        "message": "连接成功",
        "fingerprint": env.host_key_fp or reported_fp or None,
        "probe": probe_result,
        "env": env_dto(env),
    }


def env_dir_exists(env: TrainingEnv, path: str, *, secret: str | None = None) -> bool:
    """检查远端目录是否存在（供草稿/项目校验使用）；连接失败时抛 RemoteError 子类。"""
    if not (path or "").strip():
        return False
    target = target_for(env, secret=secret)
    info = remote_ssh.stat(target, path)
    return bool(info and info.get("is_dir"))
# ---------------------------------------------------------------- overlay 依赖
OVERLAY_STATUSES = ("unknown", "ready", "missing", "need_sudo", "unsupported", "error")


def overlay_default() -> dict:
    """overlay 状态缺省值（环境从未检测过时返回给前端）。"""
    return {
        "status": "unknown",
        "detail": "尚未检测",
        "fuse_installed": False,
        "fuse_path": "",
        "fusermount3": False,
        "is_root": False,
        "sudo": False,
        "sudo_nopass": False,
        "package_manager": "",
        "mount_ok": False,
        "fallback_mount": "",
        "checked_at": "",
    }


# 远端探测脚本：只用 set -u（不能 set -e，否则单项命令失败会中断后续探测）。
OVERLAY_PROBE_SCRIPT = r"""set -u
printf 'ORBIT_OS=%s\n' "$(uname -s 2>/dev/null || echo unknown)"
uid=$(id -u 2>/dev/null || echo -1)
printf 'ORBIT_UID=%s\n' "$uid"
fuse_path=$(command -v fuse-overlayfs 2>/dev/null || true)
if [ -n "$fuse_path" ]; then
  printf 'ORBIT_FUSE=1\n'
  printf 'ORBIT_FUSE_PATH=%s\n' "$fuse_path"
else
  printf 'ORBIT_FUSE=0\n'
  printf 'ORBIT_FUSE_PATH=\n'
fi
if command -v fusermount3 >/dev/null 2>&1; then printf 'ORBIT_FUSERMOUNT3=1\n'; else printf 'ORBIT_FUSERMOUNT3=0\n'; fi
if command -v sudo >/dev/null 2>&1; then
  printf 'ORBIT_SUDO=1\n'
  if sudo -n true >/dev/null 2>&1; then printf 'ORBIT_SUDO_NOPASS=1\n'; else printf 'ORBIT_SUDO_NOPASS=0\n'; fi
else
  printf 'ORBIT_SUDO=0\n'
  printf 'ORBIT_SUDO_NOPASS=0\n'
fi
pkg=''
for candidate in apt-get dnf yum apk pacman; do
  if command -v "$candidate" >/dev/null 2>&1; then pkg="$candidate"; break; fi
done
printf 'ORBIT_PKGMGR=%s\n' "$pkg"
printf 'ORBIT_MOUNT=0\n'
if [ -n "$fuse_path" ]; then
  td=$(mktemp -d 2>/dev/null || true)
  if [ -n "$td" ]; then
    mkdir -p "$td/lower" "$td/upper" "$td/work" "$td/merged" 2>/dev/null || true
    opts="lowerdir=$td/lower,upperdir=$td/upper,workdir=$td/work"
    if "$fuse_path" -o "$opts" "$td/merged" >/dev/null 2>&1; then
      printf 'ORBIT_MOUNT=1\n'
      if command -v fusermount3 >/dev/null 2>&1; then
        fusermount3 -u "$td/merged" >/dev/null 2>&1 || true
      elif command -v fusermount >/dev/null 2>&1; then
        fusermount -u "$td/merged" >/dev/null 2>&1 || true
      else
        umount "$td/merged" >/dev/null 2>&1 || true
      fi
    fi
    rm -rf "$td" 2>/dev/null || true
  fi
fi
printf 'ORBIT_ROOT_MOUNT=0\n'
if [ "$uid" = "0" ]; then
  td=$(mktemp -d 2>/dev/null || true)
  if [ -n "$td" ]; then
    mkdir -p "$td/lower" "$td/upper" "$td/work" "$td/merged" 2>/dev/null || true
    opts="lowerdir=$td/lower,upperdir=$td/upper,workdir=$td/work"
    if mount -t overlay overlay -o "$opts" "$td/merged" >/dev/null 2>&1; then
      printf 'ORBIT_ROOT_MOUNT=1\n'
      umount "$td/merged" >/dev/null 2>&1 || true
    fi
    rm -rf "$td" 2>/dev/null || true
  fi
fi
printf 'ORBIT_SUDO_MOUNT=0\n'
if [ "$uid" != "0" ] && command -v sudo >/dev/null 2>&1 && sudo -n true >/dev/null 2>&1; then
  td=$(mktemp -d 2>/dev/null || true)
  if [ -n "$td" ]; then
    mkdir -p "$td/lower" "$td/upper" "$td/work" "$td/merged" 2>/dev/null || true
    opts="lowerdir=$td/lower,upperdir=$td/upper,workdir=$td/work"
    if sudo -n mount -t overlay overlay -o "$opts" "$td/merged" >/dev/null 2>&1; then
      printf 'ORBIT_SUDO_MOUNT=1\n'
      sudo -n umount "$td/merged" >/dev/null 2>&1 || true
    fi
    rm -rf "$td" 2>/dev/null || true
  fi
fi
exit 0
"""


def _parse_overlay_output(stdout: str) -> dict:
    values: dict = {}
    for raw in (stdout or "").splitlines():
        line = raw.strip()
        if not line.startswith("ORBIT_") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key] = value.strip()
    return values


def _overlay_tail(text: str, limit: int = 2000) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return "…" + text[-limit:]


def probe_overlay(env: TrainingEnv, secret: str | None = None) -> dict:
    """探测远端 overlay 运行条件，写入并返回 env.overlay；任何失败都转结构化结果，不抛 500。"""
    result = overlay_default()
    result["checked_at"] = local_str(utcnow()) or ""
    try:
        target = target_for(env, secret=secret)
        res = remote_ssh.run(target, OVERLAY_PROBE_SCRIPT, timeout=90.0, max_output=20000)
    except Exception as exc:  # noqa: BLE001 网络/认证错误也返回结构化失败
        detail = str(exc).strip() or exc.__class__.__name__
        result["status"] = "error"
        result["detail"] = f"overlay 探测失败：{detail}"
        env.overlay = result
        return result

    values = _parse_overlay_output(getattr(res, "stdout", "") or "")
    if not values and getattr(res, "exit_code", -1) != 0:
        stderr = (getattr(res, "stderr", "") or "").strip()
        result["status"] = "error"
        result["detail"] = "overlay 探测脚本执行失败" + (f"：{_overlay_tail(stderr, 300)}" if stderr else "")
        env.overlay = result
        return result

    result.update(
        {
            "fuse_installed": values.get("ORBIT_FUSE") == "1",
            "fuse_path": values.get("ORBIT_FUSE_PATH", ""),
            "fusermount3": values.get("ORBIT_FUSERMOUNT3") == "1",
            "is_root": values.get("ORBIT_UID") == "0",
            "sudo": values.get("ORBIT_SUDO") == "1",
            "sudo_nopass": values.get("ORBIT_SUDO_NOPASS") == "1",
            "package_manager": values.get("ORBIT_PKGMGR", ""),
            "mount_ok": values.get("ORBIT_MOUNT") == "1",
        }
    )
    root_mount_ok = values.get("ORBIT_ROOT_MOUNT") == "1"
    sudo_mount_ok = values.get("ORBIT_SUDO_MOUNT") == "1"
    result["fallback_mount"] = "root" if root_mount_ok else ("sudo" if sudo_mount_ok else "")

    if result["mount_ok"] or root_mount_ok or sudo_mount_ok:
        result["status"] = "ready"
        if result["mount_ok"]:
            result["detail"] = "overlay 依赖已就绪（fuse-overlayfs 挂载测试通过）"
        elif root_mount_ok:
            result["detail"] = "overlay 依赖已就绪（root mount 兜底可用）"
        else:
            result["detail"] = "overlay 依赖已就绪（免密 sudo mount 兜底可用）"
    elif result["fuse_installed"]:
        result["status"] = "error"
        result["detail"] = "已安装 fuse-overlayfs，但挂载测试失败（请检查 /dev/fuse 权限或内核 overlay 支持）"
    elif result["package_manager"]:
        if result["is_root"] or result["sudo_nopass"]:
            result["status"] = "missing"
            result["detail"] = f"未安装 fuse-overlayfs，可通过 {result['package_manager']} 免密安装"
        elif result["sudo"]:
            result["status"] = "need_sudo"
            result["detail"] = "未安装 fuse-overlayfs，安装需要 sudo 密码"
        else:
            result["status"] = "unsupported"
            result["detail"] = "未安装 fuse-overlayfs，且当前用户没有安装权限"
    else:
        result["status"] = "unsupported"
        result["detail"] = "未安装 fuse-overlayfs，且远端没有可用的包管理器"

    env.overlay = result
    return result


OVERLAY_INSTALL_COMMANDS = {
    "apt-get": "apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y fuse-overlayfs fuse3",
    "dnf": "dnf install -y fuse-overlayfs fuse3",
    "yum": "yum install -y fuse-overlayfs fuse3",
    "apk": "apk add --no-cache fuse-overlayfs fuse3",
    "pacman": "pacman -Sy --noconfirm fuse-overlayfs fuse3",
}
OVERLAY_INSTALL_TIMEOUT = 600.0


def _sudo_failure_hint(output: str) -> bool:
    lower = (output or "").lower()
    markers = (
        "incorrect password",
        "sorry, try again",
        "no password was provided",
        "not in the sudoers",
        "a password is required",
        "no askpass program",
    )
    return any(marker in lower for marker in markers)


def install_overlay(
    db: Session, env: TrainingEnv, *, sudo_password: str | None = None, secret: str | None = None
) -> dict:
    """安装 fuse-overlayfs 并重新探测。

    sudo 密码只在本次调用内存中使用：通过 SSH channel 的 stdin 传给 ``sudo -S``，
    不写库、不写审计、不写日志、不返回给前端。
    """
    probe = probe_overlay(env, secret)
    base = {
        "installed": False,
        "need_sudo_password": False,
        "overlay": probe,
        "message": "",
    }
    if probe.get("status") == "ready":
        db.commit()
        return {**base, "ok": True, "message": "overlay 依赖已就绪"}

    if probe.get("status") == "error" and probe.get("fuse_installed"):
        db.commit()
        return {**base, "ok": False, "message": str(probe.get("detail") or "overlay 挂载测试失败")}

    pkg = str(probe.get("package_manager") or "")
    is_root = bool(probe.get("is_root"))
    sudo = bool(probe.get("sudo"))
    sudo_nopass = bool(probe.get("sudo_nopass"))
    if not pkg or not (is_root or sudo):
        db.commit()
        return {
            **base,
            "ok": False,
            "message": "远端没有可用的包管理器或安装权限，无法安装 fuse-overlayfs",
        }

    password = str(sudo_password or "")
    if not is_root and not sudo_nopass and not password:
        probe["status"] = "need_sudo"
        probe["detail"] = "未安装 fuse-overlayfs，安装需要 sudo 密码"
        env.overlay = probe
        db.commit()
        return {
            **base,
            "ok": False,
            "need_sudo_password": True,
            "message": "安装 fuse-overlayfs 需要 sudo 密码",
        }

    install_cmd = OVERLAY_INSTALL_COMMANDS[pkg]
    sudo_used = not is_root
    stdin_text: str | None = None
    if is_root:
        command = "sh -c " + shlex.quote(install_cmd)
    elif sudo_nopass:
        command = "sudo -n sh -c " + shlex.quote(install_cmd)
    else:
        command = "sudo -S -p '' sh -c " + shlex.quote(install_cmd)
        stdin_text = password + "\n"

    def _scrub(text: str) -> str:
        if password:
            text = text.replace(password, "***")
        return text

    try:
        target = target_for(env, secret=secret)
        res = remote_ssh.run(
            target,
            command,
            timeout=OVERLAY_INSTALL_TIMEOUT,
            max_output=200000,
            stdin_text=stdin_text,
        )
        exit_code = int(getattr(res, "exit_code", -1))
        stdout = getattr(res, "stdout", "") or ""
        stderr = getattr(res, "stderr", "") or ""
    except Exception as exc:  # noqa: BLE001 安装失败也要返回可读结果
        detail = _scrub(str(exc).strip() or exc.__class__.__name__)
        env.overlay = {**probe, "status": "error", "detail": f"安装失败：{detail}"}
        db.commit()
        return {
            **base,
            "ok": False,
            "message": f"安装失败：{detail}",
            "output_tail": "",
            "_sudo_used": sudo_used,
        }

    output = _scrub((stdout + "\n" + stderr).strip())
    output_tail = _overlay_tail(output)
    after = probe_overlay(env, secret)
    db.commit()

    ok = exit_code == 0 and after.get("status") == "ready"
    if ok:
        message = "fuse-overlayfs 安装完成"
    elif exit_code != 0:
        if _sudo_failure_hint(output):
            message = "安装失败：sudo 密码错误或该用户无 sudo 权限"
        else:
            message = f"安装命令失败（退出码 {exit_code}）"
    else:
        message = f"安装完成但 overlay 仍不可用：{after.get('detail') or '未就绪'}"

    return {
        "ok": ok,
        "installed": True,
        "need_sudo_password": False,
        "overlay": after,
        "message": message,
        "output_tail": output_tail,
        "_sudo_used": sudo_used,
    }
