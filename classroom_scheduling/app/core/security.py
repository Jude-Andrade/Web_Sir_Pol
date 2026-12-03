import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt
from jose import JWTError, jwt

from app.config import settings
from app.core.exceptions import BotDetectedException


def _prehash_with_salt(plain_password: str) -> bytes:
    """
    Combines the plain password with the explicit 'judelang' salt using HMAC-SHA256
    before passing to bcrypt (prevents bcrypt's 72-byte truncation and binds the custom salt).
    """
    salt_bytes = settings.PASSWORD_SALT.encode("utf-8")
    digest = hmac.new(salt_bytes, plain_password.encode("utf-8"), hashlib.sha256).hexdigest()
    return digest.encode("utf-8")


def hash_password(plain_password: str) -> str:
    prehashed = _prehash_with_salt(plain_password)
    hashed = bcrypt.hashpw(prehashed, bcrypt.gensalt(rounds=12))
    return hashed.decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    prehashed = _prehash_with_salt(plain_password)
    return bcrypt.checkpw(prehashed, hashed_password.encode("utf-8"))


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_access_token(token: str) -> Optional[dict]:
    try:
        return jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except JWTError:
        return None


def generate_bot_challenge() -> dict:
    """Generates a lightweight math challenge + signed timestamp token to stop automated form bots."""
    a = secrets.randbelow(8) + 2
    b = secrets.randbelow(8) + 1
    issued_at = int(time.time())
    payload = f"{a + b}:{issued_at}"
    sig = hmac.new(settings.SECRET_KEY.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return {
        "question": f"What is {a} + {b}?",
        "challenge_token": f"{issued_at}.{sig}",
    }


def verify_bot_submission(
    honeypot: Optional[str],
    challenge_answer: str,
    challenge_token: str,
    min_seconds: int = 2,
) -> None:
    """Validates honeypot trap, human interaction delay, and cryptographic math challenge."""
    if honeypot and honeypot.strip() != "":
        raise BotDetectedException("Automated bot submission blocked (honeypot triggered).")

    try:
        issued_str, provided_sig = challenge_token.split(".", 1)
        issued_at = int(issued_str)
        answer_int = int(challenge_answer.strip())
    except (ValueError, AttributeError):
        raise BotDetectedException("Invalid anti-bot verification token.")

    now = int(time.time())
    if now - issued_at < min_seconds:
        raise BotDetectedException("Form submitted too quickly. Please try again.")
    if now - issued_at > 900:  # 15-minute expiry
        raise BotDetectedException("Security challenge expired. Please refresh and try again.")

    expected_payload = f"{answer_int}:{issued_at}"
    expected_sig = hmac.new(
        settings.SECRET_KEY.encode(), expected_payload.encode(), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(provided_sig, expected_sig):
        raise BotDetectedException("Incorrect anti-bot security answer.")