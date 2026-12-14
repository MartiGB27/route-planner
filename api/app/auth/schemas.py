"""Request and response bodies of /auth and /users."""

from __future__ import annotations

from datetime import datetime
from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.auth.models import Role

T = TypeVar("T")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RegisterIn(StrictModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=128)
    role: Role = "user"

    model_config = ConfigDict(json_schema_extra={"examples": [
        {"email": "ana@example.com", "name": "Ana", "password": "a-long-password"}
    ]})


class LoginIn(StrictModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshIn(StrictModel):
    refresh_token: str = Field(min_length=20, max_length=200)


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="Seconds until the access token expires")
    role: Role
    user_id: str


class UserOut(BaseModel):
    id: str
    email: str
    name: str
    role: Role
    created_at: datetime
    updated_at: datetime


class UserUpdate(StrictModel):
    """Partial update: send only the fields to change."""

    email: EmailStr | None = None
    name: str | None = Field(default=None, min_length=1, max_length=100)
    password: str | None = Field(default=None, min_length=8, max_length=128)

    @model_validator(mode="after")
    def _not_empty(self) -> "UserUpdate":
        if not self.model_fields_set:
            raise ValueError("send at least one field to update")
        return self


class RoleUpdate(StrictModel):
    role: Role


class Page(BaseModel, Generic[T]):
    items: list[T]
    page: int
    limit: int
    total: int
