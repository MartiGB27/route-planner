"""FastAPI dependencies shared by the routers."""

from __future__ import annotations

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.auth.models import User
from app.auth.service import AuthService
from app.auth.store import UserStore
from app.core.config import Settings
from app.core.errors import ApiError
from app.core.logging import user_id_var
from app.core.security import decode_access_token
from app.data.store import Store
from app.etl.config import EtlSettings
from app.etl.runner import EtlRunner

bearer = HTTPBearer(auto_error=False, description="Access token from /auth/login")


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_etl_settings(request: Request) -> EtlSettings:
    return request.app.state.etl_settings


def get_store(request: Request) -> Store:
    return request.app.state.store


def get_user_store(request: Request) -> UserStore:
    return request.app.state.user_store


def get_auth(request: Request) -> AuthService:
    return request.app.state.auth


def get_runner(request: Request) -> EtlRunner:
    return request.app.state.runner


async def get_current_user_optional(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> User | None:
    """The caller, or None without a token. A bad token is still a 401."""
    if credentials is None:
        return None
    payload = decode_access_token(credentials.credentials, request.app.state.settings)
    user = await request.app.state.user_store.get_user(payload["sub"])
    if user is None or not user.active:
        raise ApiError(401, "invalid_token", "The account of this token no longer exists")
    request.state.user_id = user.id  # for the usage statistics
    user_id_var.set(user.id)  # for the logs
    return user


async def get_current_user(user: User | None = Depends(get_current_user_optional)) -> User:
    if user is None:
        raise ApiError(401, "not_authenticated", "Log in and send the access token")
    return user


async def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise ApiError(403, "forbidden", "Only an admin can do this")
    return user
