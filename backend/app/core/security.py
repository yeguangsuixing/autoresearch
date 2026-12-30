import base64
import hashlib
from datetime import datetime, timedelta, timezone

import jwt
from cryptography.fernet import Fernet
from pwdlib import PasswordHash

_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _hasher.verify(password, hashed)
    except Exception:
        return False


def create_access_token(user_id: int, secret: str, minutes: int, token_version: int = 0) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=minutes),
        "ver": int(token_version or 0),
    }
    return jwt.encode(payload, secret, algorithm="HS256")


def decode_access_token_payload(token: str, secret: str) -> dict | None:
    """解码并校验令牌签名与 exp；无效/过期返回 None。"""
    try:
        return jwt.decode(token, secret, algorithms=["HS256"])
    except Exception:
        return None


def decode_access_token(token: str, secret: str) -> int | None:
    payload = decode_access_token_payload(token, secret)
    if not payload:
        return None
    try:
        return int(payload["sub"])
    except Exception:
        return None


def _fernet(secret: str) -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())
    return Fernet(key)


def encrypt_secret(value: str, secret: str) -> str:
    return _fernet(secret).encrypt(value.encode()).decode()


def decrypt_secret(value: str, secret: str) -> str:
    return _fernet(secret).decrypt(value.encode()).decode()


def mask_secret(value: str) -> str:
    if not value:
        return ""
    return "••••" + value[-4:] if len(value) > 4 else "••••"
