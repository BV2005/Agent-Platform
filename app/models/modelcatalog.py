from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class ModelCatalog(TimestampMixin, Base):
    """One model in one user's catalog. Agents name models by (provider, model).

    ``access`` says how the model is reached: ``api`` (an API key or the Anthropic Console
    sign-in) or ``chatgpt`` (an OpenAI model on the user's ChatGPT plan, found by syncing
    through their Sign in with ChatGPT connection). Only the rows matching the access the
    user currently uses for that provider are shown, offered to agents and run.
    """

    __tablename__ = "model_catalog"
    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "provider_name",
            "model_name",
            "access",
            name="uq_model_catalog_owner_model",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Deleting a user deletes their catalog.
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    provider_name: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(200))
    context_window: Mapped[int | None] = mapped_column(Integer)
    max_output_tokens: Mapped[int | None] = mapped_column(Integer)
    supports_tools: Mapped[bool | None] = mapped_column(Boolean)
    supports_vision: Mapped[bool | None] = mapped_column(Boolean)
    # Raw capability tree from the provider's models API; {} when entered by hand.
    capabilities: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb"), nullable=False
    )
    # {parameter name: ParameterRule}; validated by the API before it is stored.
    parameters: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb"), nullable=False
    )
    # manual: added by hand; discovered: added or refreshed by "Sync from provider".
    source: Mapped[str] = mapped_column(
        String(16), default="manual", server_default=text("'manual'"), nullable=False
    )
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    access: Mapped[str] = mapped_column(
        String(16), default="api", server_default=text("'api'"), nullable=False
    )
