from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError
from app.models.user import User
from app.repositories.user import UserRepository
from app.schemas.user import UserUpdate


class UserService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.users = UserRepository(session)

    async def update_profile(self, user: User, data: UserUpdate) -> User:
        values = data.model_dump(exclude_unset=True)
        if not values:
            return user

        new_email = values.get("email")
        if new_email and new_email != user.email:
            existing = await self.users.get_by_email(new_email)
            if existing is not None:
                raise ConflictError("A user with this email already exists.")
        try:
            await self.users.update(user, values)
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("A user with this email already exists.") from exc
        return user

    async def delete_account(self, user: User) -> None:
        """Hard-deletes the user; the database cascades to their agents and tasks."""
        await self.users.delete(user)
        await self.session.commit()
