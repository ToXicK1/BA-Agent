from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

from app.core.errors import Invalid

_hasher = PasswordHasher()
# Verified when the account does not exist, so response time does not reveal valid emails.
_DUMMY = _hasher.hash("not-a-real-password")


def hash_password(password: str) -> str:
    if len(password) < 12:
        raise Invalid("Use a password of at least 12 characters.")
    if len(password) > 200:
        raise Invalid("Use a password of at most 200 characters.")
    return _hasher.hash(password)


def verify_password(stored: str | None, password: str) -> bool:
    try:
        return _hasher.verify(stored or _DUMMY, password) and stored is not None
    except (Argon2Error, InvalidHashError):
        return False
