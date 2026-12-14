import base64
import hashlib
import os
import secrets

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.core.config import get_settings

_fernets: dict[str, Fernet] = {}


def _fernet() -> Fernet:
    secret = get_settings().app_secret_key
    if secret not in _fernets:
        key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
        _fernets[secret] = Fernet(key)
    return _fernets[secret]


def encrypt_secret(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str | None) -> str | None:
    if not token:
        return None
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:  # pragma: no cover - depends on env
        raise ValueError("Cannot decrypt secret: APP_SECRET_KEY changed?") from exc


def _clamp_private_key(raw: bytes) -> bytes:
    b = bytearray(raw)
    b[0] &= 248
    b[31] &= 127
    b[31] |= 64
    return bytes(b)


def generate_keypair() -> tuple[str, str]:
    """Return (private_key_b64, public_key_b64) in WireGuard format."""
    raw = _clamp_private_key(os.urandom(32))
    priv = X25519PrivateKey.from_private_bytes(raw)
    pub = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return base64.b64encode(raw).decode("ascii"), base64.b64encode(pub).decode("ascii")


def generate_psk() -> str:
    return base64.b64encode(secrets.token_bytes(32)).decode("ascii")
