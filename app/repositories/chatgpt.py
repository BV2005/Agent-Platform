from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.models.chatgpt import AppSetting, ChatGPTConnection
from app.repositories.base import BaseRepository

HOST_ID_KEY = "chatgpt_host_id"


class ChatGPTConnectionRepository(BaseRepository[ChatGPTConnection]):
    model = ChatGPTConnection

    async def get_for_user(
        self, user_id: int, *, for_update: bool = False
    ) -> ChatGPTConnection | None:
        """The user's connection. ``for_update`` locks it until the commit, so two runs never
        refresh with the same (single-use, rotating) refresh token."""
        statement = select(ChatGPTConnection).where(ChatGPTConnection.user_id == user_id)
        if for_update:
            statement = statement.with_for_update()
        return (await self.session.execute(statement)).scalar_one_or_none()

    async def host_id(self) -> str:
        """This server's stable ChatGPT host identifier, created on first use.

        An opaque ``urn:uuid:`` value, as OpenAI asks: never an email or user ID. Two
        processes creating it at once both read back the one that was stored.
        """
        await self.session.execute(
            insert(AppSetting)
            .values(key=HOST_ID_KEY, value=f"urn:uuid:{uuid.uuid4()}")
            .on_conflict_do_nothing(index_elements=["key"])
        )
        statement = select(AppSetting.value).where(AppSetting.key == HOST_ID_KEY)
        return (await self.session.execute(statement)).scalar_one()
