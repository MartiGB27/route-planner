"""Account and token logic, independent of HTTP."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from app.auth.models import RefreshToken, User
from app.auth.schemas import TokenOut
from app.auth.store import DuplicateEmailError, UserStore
from app.core.config import Settings
from app.core.errors import ApiError
from app.core.security import (
    create_access_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    verify_password,
)

logger = logging.getLogger(__name__)

INVALID_CREDENTIALS = ApiError(401, "invalid_credentials", "Invalid email or password")
INVALID_REFRESH = ApiError(401, "invalid_refresh_token", "The refresh token is not valid")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AuthService:
    def __init__(self, store: UserStore, settings: Settings, clock: Callable[[], datetime] = utcnow):
        self.store = store
        self.settings = settings
        self.clock = clock

    # --- accounts ---------------------------------------------------------------

    async def register(self, email: str, name: str, password: str, role: str = "user") -> User:
        email = email.lower()
        if await self.store.get_user_by_email(email):
            raise ApiError(409, "email_taken", "An account with this email already exists")
        now = self.clock()
        user = User(
            id=str(uuid.uuid4()), email=email, name=name, role=role,
            password_hash=hash_password(password), created_at=now, updated_at=now,
        )
        try:
            await self.store.add_user(user)
        except DuplicateEmailError:
            raise ApiError(409, "email_taken", "An account with this email already exists") from None
        logger.info("user registered", extra={"new_user_id": user.id, "role": role})
        return user

    async def authenticate(self, email: str, password: str) -> User:
        """Same 401 (and about the same time) for an unknown email and a wrong password."""
        user = await self.store.get_user_by_email(email.lower())
        usable = user is not None and user.active
        if not verify_password(user.password_hash if usable else None, password):
            logger.info("login failed")
            raise INVALID_CREDENTIALS
        return user

    async def seed_admin(self, email: str | None, password: str | None) -> None:
        """Create the first admin from ADMIN_EMAIL / ADMIN_PASSWORD if missing."""
        if not email or not password:
            if await self.store.count_admins() == 0:
                logger.warning("no admin account: set ADMIN_EMAIL and ADMIN_PASSWORD")
            return
        existing = await self.store.get_user_by_email(email)
        if existing:
            # ADMIN_* only create the first admin; they never overwrite an account.
            if existing.role != "admin" or not existing.active:
                logger.warning("ADMIN_EMAIL belongs to an account that is not an active admin; nothing changed")
            elif not verify_password(existing.password_hash, password):
                logger.warning("ADMIN_PASSWORD differs from the stored password of ADMIN_EMAIL: the stored one "
                               "is kept. Change it with PUT /users/{id} or delete the database to start over")
            return
        await self.register(email, "Administrator", password, role="admin")
        logger.info("initial admin created")

    # --- tokens -----------------------------------------------------------------

    async def issue_tokens(self, user: User, family_id: str | None = None) -> TokenOut:
        now = self.clock()
        access, expires_in = create_access_token(user.id, user.role, self.settings, now)
        refresh = new_refresh_token()
        await self.store.save_refresh(RefreshToken(
            token_hash=hash_refresh_token(refresh),
            user_id=user.id,
            family_id=family_id or uuid.uuid4().hex,
            created_at=now,
            expires_at=now + timedelta(days=self.settings.refresh_token_ttl_days),
        ))
        return TokenOut(
            access_token=access, refresh_token=refresh, expires_in=expires_in,
            role=user.role, user_id=user.id,
        )

    async def _valid_refresh(self, token: str) -> tuple[RefreshToken, User]:
        record = await self.store.get_refresh(hash_refresh_token(token))
        now = self.clock()
        if record is None or record.expires_at <= now:
            raise INVALID_REFRESH
        if record.revoked_at is not None:
            # An already-used token came back: it may be stolen. End the whole session.
            await self.store.revoke_family(record.family_id, now)
            logger.warning("refresh token reused, session revoked", extra={"family_id": record.family_id})
            raise INVALID_REFRESH
        user = await self.store.get_user(record.user_id)
        if user is None or not user.active:
            raise INVALID_REFRESH
        return record, user

    async def refresh(self, token: str) -> TokenOut:
        """New access token, and a new refresh token in place of the used one (rotation)."""
        record, user = await self._valid_refresh(token)
        await self.store.save_refresh(record.model_copy(update={"revoked_at": self.clock()}))
        return await self.issue_tokens(user, family_id=record.family_id)

    async def logout(self, token: str) -> None:
        record, _ = await self._valid_refresh(token)
        await self.store.revoke_family(record.family_id, self.clock())
