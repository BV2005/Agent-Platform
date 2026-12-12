from __future__ import annotations

from sqlalchemy import select

from app.models.user import User
from app.repositories.base import BaseRepository


class UserRepository(BaseRepository[User]):
    model = User

    async def get_by_email(self, email: str) -> User | None:
        result = await self.session.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()

    async def lock(self, user_id: int) -> None:
        """Lock the user's row until the transaction ends, to serialise per-user checks.

        FOR NO KEY UPDATE: it does not conflict with the KEY SHARE locks that inserts into
        child tables (agents, tasks) take on the user row through their foreign keys.
        """
        await self.session.execute(
            select(User.id).where(User.id == user_id).with_for_update(key_share=True)
        )

    async def create(self, *, email: str, hashed_password: str, full_name: str | None) -> User:
        return await self.add(
            User(email=email, hashed_password=hashed_password, full_name=full_name)
        )
