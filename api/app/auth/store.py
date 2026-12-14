"""Storage of users and refresh tokens: interface plus in-memory version.

As with app/data/store.py, the database version will be another class with
the same methods.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from app.auth.models import RefreshToken, User


class DuplicateEmailError(Exception):
    """Raised by add_user/save_user when another account has the email."""


class UserStore(Protocol):
    async def add_user(self, user: User) -> None: ...
    async def save_user(self, user: User) -> None: ...
    async def get_user(self, user_id: str) -> User | None: ...
    async def get_user_by_email(self, email: str) -> User | None: ...
    async def list_users(self, role: str | None, page: int, limit: int) -> tuple[list[User], int]: ...
    async def count_admins(self) -> int: ...
    async def save_refresh(self, token: RefreshToken) -> None: ...
    async def get_refresh(self, token_hash: str) -> RefreshToken | None: ...
    async def revoke_family(self, family_id: str, at: datetime) -> None: ...
    async def revoke_user_tokens(self, user_id: str, at: datetime) -> None: ...


class MemoryUserStore:
    def __init__(self) -> None:
        self._users: dict[str, User] = {}
        self._refresh: dict[str, RefreshToken] = {}

    def _check_email(self, user: User) -> None:
        if any(u.email == user.email and u.id != user.id for u in self._users.values()):
            raise DuplicateEmailError(user.email)

    async def add_user(self, user: User) -> None:
        self._check_email(user)
        self._users[user.id] = user

    async def save_user(self, user: User) -> None:
        self._check_email(user)
        self._users[user.id] = user

    async def get_user(self, user_id: str) -> User | None:
        return self._users.get(user_id)

    async def get_user_by_email(self, email: str) -> User | None:
        email = email.lower()
        return next((u for u in self._users.values() if u.email == email), None)

    async def list_users(self, role: str | None, page: int, limit: int) -> tuple[list[User], int]:
        users = sorted(
            (u for u in self._users.values() if u.active and (role is None or u.role == role)),
            key=lambda u: u.created_at,
        )
        start = (page - 1) * limit
        return users[start:start + limit], len(users)

    async def count_admins(self) -> int:
        return sum(1 for u in self._users.values() if u.active and u.role == "admin")

    async def save_refresh(self, token: RefreshToken) -> None:
        self._refresh[token.token_hash] = token

    async def get_refresh(self, token_hash: str) -> RefreshToken | None:
        return self._refresh.get(token_hash)

    async def revoke_family(self, family_id: str, at: datetime) -> None:
        for key, token in self._refresh.items():
            if token.family_id == family_id and token.revoked_at is None:
                self._refresh[key] = token.model_copy(update={"revoked_at": at})

    async def revoke_user_tokens(self, user_id: str, at: datetime) -> None:
        for key, token in self._refresh.items():
            if token.user_id == user_id and token.revoked_at is None:
                self._refresh[key] = token.model_copy(update={"revoked_at": at})
