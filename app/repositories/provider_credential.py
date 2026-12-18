from __future__ import annotations

from sqlalchemy import select

from app.models.provider_credential import ProviderCredential
from app.repositories.base import BaseRepository


class ProviderCredentialRepository(BaseRepository[ProviderCredential]):
    model = ProviderCredential

    async def get_for_user(
        self, user_id: int, provider_name: str, *, for_update: bool = False
    ) -> ProviderCredential | None:
        statement = select(ProviderCredential).where(
            ProviderCredential.user_id == user_id,
            ProviderCredential.provider_name == provider_name,
        )
        if for_update:
            statement = statement.with_for_update()
        return (await self.session.execute(statement)).scalar_one_or_none()
