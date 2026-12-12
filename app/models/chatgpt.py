from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class ChatGPTConnection(TimestampMixin, Base):
    """One user's Sign in with ChatGPT connection.

    Tokens are stored encrypted (TOKEN_ENCRYPTION_KEY) and never returned by the API. The
    issued client ID belongs to the ChatGPT account the user registered this app with and is
    reused for later sign-ins; it is kept when the tokens stop working, so signing in again
    re-authorizes the same registration.
    """

    __tablename__ = "chatgpt_connections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    # The verified ID token's subject and email: which ChatGPT account this is.
    account_subject: Mapped[str] = mapped_column(String(255), nullable=False)
    account_email: Mapped[str | None] = mapped_column(String(320))
    client_id: Mapped[str] = mapped_column(String(255), nullable=False)
    # Encrypted; all three null once the tokens are unusable and the user must sign in again.
    access_token: Mapped[str | None] = mapped_column(Text)
    refresh_token: Mapped[str | None] = mapped_column(Text)
    id_token: Mapped[str | None] = mapped_column(Text)
    scope: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AppSetting(Base):
    """Server-wide values the application creates for itself (e.g. the ChatGPT host ID)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
