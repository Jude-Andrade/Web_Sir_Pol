from typing import Optional
from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.exceptions import AuthException, ForbiddenException
from app.core.security import decode_access_token
from app.features.users.models import User, UserRole


def get_current_user_optional(request: Request, db: Session = Depends(get_db)) -> Optional[User]:
    token = request.cookies.get("access_token")
    if not token:
        return None
    payload = decode_access_token(token)
    if not payload or "sub" not in payload:
        return None
    user = db.query(User).filter(User.id == int(payload["sub"])).first()
    return user


def require_user(current_user: Optional[User] = Depends(get_current_user_optional)) -> User:
    if not current_user:
        raise AuthException("Please log in to continue.")
    return current_user


def require_instructor(current_user: User = Depends(require_user)) -> User:
    if current_user.role != UserRole.INSTRUCTOR:
        raise ForbiddenException("Instructor access only.")
    return current_user


def require_admin(current_user: User = Depends(require_user)) -> User:
    if current_user.role != UserRole.MASTER_ADMIN:
        raise ForbiddenException("Master Administrator access only.")
    return current_user