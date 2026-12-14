import hashlib
import logging
import bcrypt

logger = logging.getLogger(__name__)

BCRYPT_PREFIX = b"$2b$"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, stored_hash: str) -> bool:
    if not stored_hash or not isinstance(stored_hash, str):
        return False
    encoded = stored_hash.encode("utf-8")
    if encoded.startswith(BCRYPT_PREFIX):
        return bcrypt.checkpw(password.encode("utf-8"), encoded)
    return _verify_sha256(password, stored_hash)


def is_bcrypt_hash(stored_hash: str) -> bool:
    if not stored_hash or not isinstance(stored_hash, str):
        return False
    return stored_hash.encode("utf-8").startswith(BCRYPT_PREFIX)


def is_sha256_hash(stored_hash: str) -> bool:
    if not stored_hash or not isinstance(stored_hash, str):
        return False
    return (
        len(stored_hash) == 64
        and all(c in "0123456789abcdef" for c in stored_hash.lower())
    )


def _verify_sha256(password: str, stored_hash: str) -> bool:
    if not password or not stored_hash:
        return False
    computed = hashlib.sha256(password.encode("utf-8")).hexdigest()
    return computed == stored_hash
