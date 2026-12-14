"""/auth: register, login, refresh, logout (B1)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from app.auth.models import User
from app.auth.schemas import LoginIn, RefreshIn, RegisterIn, TokenOut, UserOut
from app.auth.service import AuthService
from app.core.deps import get_auth, get_current_user_optional
from app.core.errors import ApiError

router = APIRouter(prefix="/auth", tags=["auth"])

ERRORS = {
    400: {"description": "Invalid input"},
    401: {"description": "Invalid credentials or token"},
}


@router.post("/register", status_code=201, response_model=UserOut,
             responses=ERRORS | {403: {"description": "Only an admin can create an admin"},
                                 409: {"description": "Email already registered"}})
async def register(
    body: RegisterIn,
    caller: User | None = Depends(get_current_user_optional),
    auth: AuthService = Depends(get_auth),
):
    """Create an account. The role is `user` unless an admin asks for `admin`."""
    if body.role == "admin" and (caller is None or caller.role != "admin"):
        raise ApiError(403, "forbidden", "Only an admin can create an admin")
    return await auth.register(body.email, body.name, body.password, body.role)


@router.post("/login", response_model=TokenOut, responses=ERRORS)
async def login(body: LoginIn, auth: AuthService = Depends(get_auth)):
    """Returns an access token (short-lived JWT), a refresh token, its expiry and the role.
    A wrong email and a wrong password give the same 401."""
    user = await auth.authenticate(body.email, body.password)
    return await auth.issue_tokens(user)


@router.post("/refresh", response_model=TokenOut, responses=ERRORS)
async def refresh(body: RefreshIn, auth: AuthService = Depends(get_auth)):
    """Exchange a refresh token for a new access token. The refresh token is rotated:
    use the new one next time; reusing an old one ends the session."""
    return await auth.refresh(body.refresh_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, responses=ERRORS)
async def logout(body: RefreshIn, auth: AuthService = Depends(get_auth)):
    """Invalidate the refresh token (and the session it belongs to)."""
    await auth.logout(body.refresh_token)
    return Response(status_code=204)
