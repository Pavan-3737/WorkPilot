"""add customer session tokens"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "6028cce09a2d"
down_revision = "c4a1b2d3e4f5"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "customer_session_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_customer_session_tokens_user_id",
        "customer_session_tokens",
        ["user_id"],
    )
    op.create_index(
        "ix_customer_session_tokens_token_hash",
        "customer_session_tokens",
        ["token_hash"],
        unique=True,
    )


def downgrade():
    op.drop_index(
        "ix_customer_session_tokens_token_hash",
        table_name="customer_session_tokens",
    )
    op.drop_index(
        "ix_customer_session_tokens_user_id",
        table_name="customer_session_tokens",
    )
    op.drop_table("customer_session_tokens")
