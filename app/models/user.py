from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.agent import Agent
    from app.models.task import Task


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(255))
    # Bumped on password change; tokens carry the value they were issued with.
    token_version: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    # Which server credential runs this user's Anthropic requests: api_key (ANTHROPIC_API_KEY)
    # or console (the `ant auth login` profile on the server).
    anthropic_auth: Mapped[str] = mapped_column(
        String(16), default="api_key", server_default=text("'api_key'"), nullable=False
    )
    # How this user connected OpenAI on the Models page: api_key (their own key, in
    # provider_credentials) or chatgpt (their Sign in with ChatGPT connection, on their plan).
    openai_auth: Mapped[str] = mapped_column(
        String(16), default="api_key", server_default=text("'api_key'"), nullable=False
    )

    # lazy="raise": async code must opt in with selectinload()/joinedload(); an accidental
    # lazy load fails loudly instead of raising a confusing MissingGreenlet error.
    agents: Mapped[list[Agent]] = relationship(
        back_populates="owner", cascade="all, delete-orphan", passive_deletes=True, lazy="raise"
    )
    tasks: Mapped[list[Task]] = relationship(
        back_populates="owner", cascade="all, delete-orphan", passive_deletes=True, lazy="raise"
    )

    def __repr__(self) -> str:
        return f"<User id={self.id} email={self.email!r}>"
