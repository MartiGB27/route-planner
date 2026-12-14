"""Users and refresh tokens as stored."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

Role = Literal["user", "admin"]
ROLES: tuple[str, ...] = ("user", "admin")


class User(BaseModel):
    """Key: id. Email is unique (case-insensitive, stored in lower case)."""

    model_config = ConfigDict(frozen=True)

    id: str
    email: str
    name: str
    role: Role
    password_hash: str
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None  # soft delete

    @property
    def active(self) -> bool:
        return self.deleted_at is None


class RefreshToken(BaseModel):
    """Key: token_hash. Tokens of one login share a family_id: rotating gives
    a new token in the same family, and reusing an old one revokes the family."""

    model_config = ConfigDict(frozen=True)

    token_hash: str
    user_id: str
    family_id: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None = None
