import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


class CryptoError(Exception):
    pass


def _fernet():
    key = (getattr(settings, "CREDENTIALS_KEY", "") or "").strip()
    if not key:
        digest = hashlib.sha256(settings.SECRET_KEY.encode()).digest()
        key = base64.urlsafe_b64encode(digest).decode()
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError):
        raise CryptoError("CREDENTIALS_KEY is not a valid Fernet key.") from None


def encrypt(text):
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token):
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise CryptoError("Saved credentials cannot be read with the current key.") from None
