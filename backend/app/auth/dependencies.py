"""FastAPI dependencies for authentication and Role-Based Access Control (RBAC) using Firestore."""
import logging
from typing import Callable, Optional
from fastapi import Depends, HTTPException, Request, status
from google.cloud.firestore_v1.async_client import AsyncClient

from app.db.session import get_db
from app.models.tables import User

logger = logging.getLogger(__name__)


async def get_current_user_from_session(request: Request, db: AsyncClient) -> Optional[User]:
    """Retrieve currently authenticated user from Starlette session cookie or X-User-Email header via Firestore."""
    email = request.session.get("email") or request.session.get("user_id")
    if not email:
        email = request.headers.get("X-User-Email")
    if not email:
        return None

    email = email.lower().strip()

    # Fast path: If signed session cookie already contains verified roles and email
    session_roles = request.session.get("roles")
    if session_roles is not None:
        return User(
            email=email,
            display_name=request.session.get("display_name") or email.split("@")[0],
            roles=session_roles,
            is_active=request.session.get("is_active", True),
        )

    try:
        user_ref = db.collection("users").document(email)
        snap = user_ref.get()
        if hasattr(snap, "__await__"):
            snap = await snap
        if not getattr(snap, "exists", False):
            return None
        data = snap.to_dict() if callable(getattr(snap, "to_dict", None)) else {}
        return User.from_dict(data or {}, doc_id=email)
    except Exception as e:
        logger.warning(f"Error fetching user '{email}': {e}")
        return None


async def get_current_user(
    request: Request,
    db: AsyncClient = Depends(get_db),
) -> User:
    """Dependency that requires an authenticated, active user."""
    user = await get_current_user_from_session(request, db)
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required or account deactivated. Please log in.",
        )
    return user


def require_role(*required_roles: str) -> Callable:
    """Dependency factory enforcing that the user has at least one of the specified roles."""
    async def role_checker(user: User = Depends(get_current_user)) -> User:
        user_role_names = set(user.roles) if user.roles else set()
        if not any(role in user_role_names for role in required_roles):
            logger.warning(
                f"Access denied for user '{user.email}' requiring roles {required_roles}. Current roles: {user_role_names}"
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient permissions. Required role: {', '.join(required_roles)}",
            )
        return user

    return role_checker
