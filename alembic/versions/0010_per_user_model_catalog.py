"""per-user model catalog with parameter rules; per-user Anthropic credential choice

The catalog becomes per user: each row has an owner, its own id, limits and capability
columns, and the parameter rules agents are validated against. There are no shared models,
so the old shared rows are removed: agents that used them refuse to run until their owner
adds the model again (by sync or by hand).

Revision ID: 0010
Revises: 0009
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.drop_table("model_catalog")
    op.create_table(
        "model_catalog",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("provider_name", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=True),
        sa.Column("context_window", sa.Integer(), nullable=True),
        sa.Column("max_output_tokens", sa.Integer(), nullable=True),
        sa.Column("supports_tools", sa.Boolean(), nullable=True),
        sa.Column("supports_vision", sa.Boolean(), nullable=True),
        sa.Column("capabilities", _JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("parameters", _JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("source", sa.String(length=16), server_default=sa.text("'manual'"), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name="fk_model_catalog_owner_id_users", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_model_catalog"),
        sa.UniqueConstraint(
            "owner_id", "provider_name", "model_name", name="uq_model_catalog_owner_model"
        ),
    )
    op.create_index("ix_model_catalog_owner_id", "model_catalog", ["owner_id"])
    op.add_column(
        "users",
        sa.Column(
            "anthropic_auth", sa.String(length=16), server_default=sa.text("'api_key'"), nullable=False
        ),
    )


def downgrade() -> None:
    # Per-user rows cannot become the old shared catalog: the table returns empty.
    op.drop_column("users", "anthropic_auth")
    op.drop_index("ix_model_catalog_owner_id", table_name="model_catalog")
    op.drop_table("model_catalog")
    op.create_table(
        "model_catalog",
        sa.Column("provider_name", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("model_info", _JSONB, nullable=False),
        sa.PrimaryKeyConstraint("provider_name", "model_name"),
    )
