"""Sign in with ChatGPT: per-user OpenAI credential choice, ChatGPT connections, catalog access

- users.openai_auth: api_key (OPENAI_API_KEY) or chatgpt (the user's own ChatGPT plan).
- chatgpt_connections: each user's encrypted ChatGPT tokens and issued client ID.
- app_settings: server-wide values the app creates for itself (the ChatGPT host ID).
- model_catalog.access: api or chatgpt. A model id can be in a catalog once per access, so
  the unique constraint gains the column. Existing rows are api models.

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "openai_auth",
            sa.String(length=16),
            server_default=sa.text("'api_key'"),
            nullable=False,
        ),
    )
    op.add_column(
        "model_catalog",
        sa.Column("access", sa.String(length=16), server_default=sa.text("'api'"), nullable=False),
    )
    op.drop_constraint("uq_model_catalog_owner_model", "model_catalog", type_="unique")
    op.create_unique_constraint(
        "uq_model_catalog_owner_model",
        "model_catalog",
        ["owner_id", "provider_name", "model_name", "access"],
    )
    op.create_table(
        "chatgpt_connections",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("account_subject", sa.String(length=255), nullable=False),
        sa.Column("account_email", sa.String(length=320), nullable=True),
        sa.Column("client_id", sa.String(length=255), nullable=False),
        sa.Column("access_token", sa.Text(), nullable=True),
        sa.Column("refresh_token", sa.Text(), nullable=True),
        sa.Column("id_token", sa.Text(), nullable=True),
        sa.Column("scope", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_chatgpt_connections_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_chatgpt_connections"),
        sa.UniqueConstraint("user_id", name="uq_chatgpt_connections_user_id"),
    )
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("key", name="pk_app_settings"),
    )


def downgrade() -> None:
    op.drop_table("app_settings")
    op.drop_table("chatgpt_connections")
    # ChatGPT-plan models cannot exist without the column: remove them first.
    op.execute("DELETE FROM model_catalog WHERE access <> 'api'")
    op.drop_constraint("uq_model_catalog_owner_model", "model_catalog", type_="unique")
    op.create_unique_constraint(
        "uq_model_catalog_owner_model",
        "model_catalog",
        ["owner_id", "provider_name", "model_name"],
    )
    op.drop_column("model_catalog", "access")
    op.drop_column("users", "openai_auth")
