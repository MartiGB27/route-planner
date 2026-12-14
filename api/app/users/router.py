"""/users: profiles and user management (B1)."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Path, Query, Response

from app.auth.models import Role, User
from app.auth.schemas import Page, RoleUpdate, UserOut, UserUpdate
from app.auth.store import DuplicateEmailError, UserStore
from app.core.deps import get_current_user, get_user_store, require_admin
from app.core.errors import ApiError
from app.core.security import hash_password

router = APIRouter(prefix="/users", tags=["users"])

UserId = Path(min_length=1, max_length=64)
NOT_FOUND = ApiError(404, "user_not_found", "User not found")


async def _target(user_id: str, caller: User, store: UserStore) -> User:
    """The user a request is about. A non-admin asking for someone else gets 403
    whether or not that id exists, so ids cannot be probed."""
    if caller.role != "admin" and caller.id != user_id:
        raise ApiError(403, "forbidden", "You can only access your own profile")
    user = await store.get_user(user_id)
    if user is None or not user.active:
        raise NOT_FOUND
    return user


@router.get("", response_model=Page[UserOut], dependencies=[Depends(require_admin)])
async def list_users(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    role: Role | None = None,
    store: UserStore = Depends(get_user_store),
):
    """Paginated list of active users, optionally filtered by role. Admin only."""
    users, total = await store.list_users(role, page, limit)
    return Page(items=users, page=page, limit=limit, total=total)


@router.get("/{user_id}", response_model=UserOut)
async def get_user(
    user_id: str = UserId,
    caller: User = Depends(get_current_user),
    store: UserStore = Depends(get_user_store),
):
    """A profile: your own, or anyone's for an admin."""
    return await _target(user_id, caller, store)


@router.put("/{user_id}", response_model=UserOut)
async def update_user(
    body: UserUpdate,
    user_id: str = UserId,
    caller: User = Depends(get_current_user),
    store: UserStore = Depends(get_user_store),
):
    """Partial update of email, name or password. Own profile, or admin."""
    user = await _target(user_id, caller, store)
    changes = body.model_dump(exclude_unset=True)
    if "email" in changes:
        changes["email"] = changes["email"].lower()
        other = await store.get_user_by_email(changes["email"])
        if other and other.id != user.id:
            raise ApiError(409, "email_taken", "An account with this email already exists")
    if "password" in changes:
        changes["password_hash"] = hash_password(changes.pop("password"))
    changes["updated_at"] = datetime.now(timezone.utc)
    updated = user.model_copy(update=changes)
    try:
        await store.save_user(updated)
    except DuplicateEmailError:
        raise ApiError(409, "email_taken", "An account with this email already exists") from None
    return updated


@router.delete("/{user_id}", status_code=204)
async def delete_user(
    user_id: str = UserId,
    caller: User = Depends(get_current_user),
    store: UserStore = Depends(get_user_store),
):
    """Soft delete: the account is kept but can no longer log in. Own account, or admin."""
    user = await _target(user_id, caller, store)
    if user.role == "admin" and await store.count_admins() <= 1:
        raise ApiError(400, "last_admin", "The last admin cannot be deleted")
    now = datetime.now(timezone.utc)
    await store.save_user(user.model_copy(update={"deleted_at": now, "updated_at": now}))
    await store.revoke_user_tokens(user.id, now)
    return Response(status_code=204)


@router.put("/{user_id}/role", response_model=UserOut)
async def change_role(
    body: RoleUpdate,
    user_id: str = UserId,
    caller: User = Depends(require_admin),
    store: UserStore = Depends(get_user_store),
):
    """Change a user's role. Admin only; the last admin cannot be demoted."""
    user = await _target(user_id, caller, store)
    if user.role == "admin" and body.role != "admin" and await store.count_admins() <= 1:
        raise ApiError(400, "last_admin", "The last admin cannot lose the admin role")
    updated = user.model_copy(update={"role": body.role, "updated_at": datetime.now(timezone.utc)})
    await store.save_user(updated)
    return updated
