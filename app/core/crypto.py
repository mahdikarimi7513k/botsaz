import hashlib

from cryptography.fernet import Fernet

from app.core.config import get_settings


def _fernet() -> Fernet:
    key = get_settings().field_encryption_key
    if not key:
        raise RuntimeError("FIELD_ENCRYPTION_KEY is empty — refusing to store secrets unencrypted")
    return Fernet(key.encode())


def encrypt(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


def fingerprint(secret: str) -> str:
    """Stable non-reversible fingerprint (duplicate bot-token detection)."""
    return hashlib.sha256(secret.encode()).hexdigest()
