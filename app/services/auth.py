"""Registration, login/logout, token authentication and password changes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.exceptions import AuthenticationError, BadRequestError, ConflictError
from app.core.security import TokenClaims
from app.models.user import User
from app.repositories.token import TokenRepository
from app.repositories.user import UserRepository
from app.schemas.auth import ChangePasswordRequest, LoginRequest, RegisterRequest, TokenResponse


@dataclass(frozen=True)
class AuthContext:
    """The authenticated user plus the token they presented."""

    user: User
    claims: TokenClaims


class AuthService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.users = UserRepository(session)
        self.tokens = TokenRepository(session)

    # ---------------------------------------------------------------- register
    async def register(self, data: RegisterRequest) -> User:
        if await self.users.get_by_email(data.email) is not None:
            raise ConflictError("A user with this email already exists.")
        hashed = await security.hash_password_async(data.password)
        try:
            user = await self.users.create(
                email=data.email, hashed_password=hashed, full_name=data.full_name
            )
            await self.session.commit()
        except IntegrityError as exc:  # concurrent registration of the same email
            await self.session.rollback()
            raise ConflictError("A user with this email already exists.") from exc
        return user

    # ------------------------------------------------------------------- login
    async def login(self, data: LoginRequest) -> TokenResponse:
        user = await self.users.get_by_email(data.email)
        # Always verify a hash so response time doesn't reveal whether the account exists.
        password_ok = await security.verify_password_async(
            data.password, user.hashed_password if user else None
        )
        if user is None or not password_ok:
            raise AuthenticationError("Incorrect email or password.")

        if security.password_needs_rehash(user.hashed_password):
            user.hashed_password = await security.hash_password_async(data.password)
            await self.session.commit()

        issued = security.create_access_token(user.id, user.token_version)
        return TokenResponse(access_token=issued.token, expires_in=issued.expires_in)

    # ------------------------------------------------------------------ logout
    async def logout(self, claims: TokenClaims) -> None:
        await self.tokens.revoke(claims.jti, claims.expires_at)
        await self.tokens.purge_expired(datetime.now(UTC))
        await self.session.commit()

    # ------------------------------------------------------------ authenticate
    async def authenticate(self, token: str) -> AuthContext:
        claims = security.decode_access_token(token)
        if await self.tokens.is_revoked(claims.jti):
            raise AuthenticationError("Token has been revoked.")
        user = await self.users.get(claims.user_id)
        if user is None or user.token_version != claims.token_version:
            raise AuthenticationError("Invalid authentication token.")
        return AuthContext(user=user, claims=claims)

    # --------------------------------------------------------- change password
    async def change_password(self, user: User, data: ChangePasswordRequest) -> None:
        current_ok = await security.verify_password_async(
            data.current_password, user.hashed_password
        )
        if not current_ok:
            raise BadRequestError("Current password is incorrect.")
        if data.new_password == data.current_password:
            raise BadRequestError("New password must differ from the current password.")

        new_hash = await security.hash_password_async(data.new_password)
        # Bumping token_version invalidates every token issued before this change.
        await self.users.update(
            user, {"hashed_password": new_hash, "token_version": user.token_version + 1}
        )
        await self.session.commit()
