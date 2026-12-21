import hashlib
import hmac
import os
import time
from collections import defaultdict, deque

from fastapi import Cookie, Depends, HTTPException, Response
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import User

COOKIE = "session"
MAX_AGE = 60 * 60 * 12
_signer = URLSafeTimedSerializer(settings.session_secret, salt="login")
_failures: dict[str, deque] = defaultdict(deque)


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    return f"{salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()}"


DUMMY = hash_password("not a real password")


def check_password(password: str, stored: str) -> bool:
    return hmac.compare_digest(hash_password(password, bytes.fromhex(stored.split("$")[0])), stored)


def throttle(email: str) -> None:
    """Five wrong passwords for one account in five minutes, then wait."""
    tries = _failures[email]
    while tries and tries[0] < time.time() - 300:
        tries.popleft()
    if len(tries) >= 5:
        raise HTTPException(429, "Too many attempts. Try again in a few minutes.")


def failed(email: str) -> None:
    _failures[email].append(time.time())


def log_in(db: Session, email: str, password: str) -> User:
    """The user with this email and password. Raises an error the page can show if they don't match."""
    email = email.strip().lower()
    throttle(email)
    user = db.scalar(select(User).where(User.email == email))
    ok = check_password(password, user.password_hash if user else DUMMY)
    if not user or not ok:
        failed(email)
        raise HTTPException(401, "Wrong email or password.")
    return user


def start_session(response: Response, user: User) -> None:
    _failures.pop(user.email, None)
    response.set_cookie(COOKIE, _signer.dumps(user.id), max_age=MAX_AGE, httponly=True,
                        samesite="lax", secure=settings.cookie_secure)


def user_from_cookie(session: str | None, db: Session) -> User | None:
    """The logged-in user, or None if the cookie is missing, expired or forged."""
    try:
        return db.get(User, _signer.loads(session or "", max_age=MAX_AGE))
    except BadSignature:
        return None


def current_user(session: str | None = Cookie(None), db: Session = Depends(get_db)) -> User:
    user = user_from_cookie(session, db)
    if not user:
        raise HTTPException(401, "Please log in.")
    return user
