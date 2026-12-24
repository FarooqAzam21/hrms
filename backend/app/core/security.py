import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from jose import jwt
from pwdlib import PasswordHash
from app.core.config import settings

password_hash = PasswordHash.recommended()

def hash_password(password: str) -> str:
    return password_hash.hash(password)

def verify_password(password: str, hashed: str) -> bool:
    return password_hash.verify(password, hashed)

def create_access_token(user_id: str) -> str:
    expiry = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_access_minutes)
    return jwt.encode({"sub": user_id, "exp": expiry, "type": "access"}, settings.jwt_secret_key, algorithm="HS256")

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()

def create_csrf_token() -> str:
    nonce = secrets.token_urlsafe(32)
    signature = hmac.new(settings.effective_csrf_secret.encode(), nonce.encode(), hashlib.sha256).hexdigest()
    return f"{nonce}.{signature}"

def verify_csrf_token(cookie_token: str | None, header_token: str | None) -> bool:
    if not cookie_token or not header_token or not hmac.compare_digest(cookie_token, header_token):
        return False
    try:
        nonce, signature = cookie_token.rsplit(".", 1)
    except ValueError:
        return False
    expected = hmac.new(settings.effective_csrf_secret.encode(), nonce.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)
