from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings
from app.core.errors import Invalid


def _fernet() -> Fernet:
    key = get_settings().encryption_key
    if not key:
        raise Invalid("BIP_ENCRYPTION_KEY is not set. Run the setup script before saving API keys.")
    try:
        return Fernet(key.encode())
    except ValueError:
        raise Invalid("BIP_ENCRYPTION_KEY is not a valid Fernet key.") from None


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode() if value else ""


def decrypt(value: str) -> str:
    if not value:
        return ""
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken:
        raise Invalid("A saved API key cannot be decrypted. The encryption key changed; enter it again.") from None
