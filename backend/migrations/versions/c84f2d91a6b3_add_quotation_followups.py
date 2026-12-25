"""Add quotation follow-up tracking."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "c84f2d91a6b3"
down_revision: Union[str, Sequence[str], None] = "7c3f1a9b2d64"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "quotation_followups",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "business_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "service_request_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column("recipient_email", sa.String(length=320), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("html_body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column(
            "approved_by",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_message_id", sa.String(length=255), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["business_id"],
            ["businesses.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["service_request_id"],
            ["service_requests.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["approved_by"],
            ["users.id"],
            ondelete="SET NULL",
        ),
    )

    op.create_index(
        "ix_quotation_followups_business_id",
        "quotation_followups",
        ["business_id"],
    )
    op.create_index(
        "ix_quotation_followups_service_request_id",
        "quotation_followups",
        ["service_request_id"],
    )
    op.create_index(
        "ix_quotation_followups_status",
        "quotation_followups",
        ["status"],
    )
    op.create_index(
        "ix_quotation_followups_request_status",
        "quotation_followups",
        ["service_request_id", "status"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_quotation_followups_request_status",
        table_name="quotation_followups",
    )
    op.drop_index(
        "ix_quotation_followups_status",
        table_name="quotation_followups",
    )
    op.drop_index(
        "ix_quotation_followups_service_request_id",
        table_name="quotation_followups",
    )
    op.drop_index(
        "ix_quotation_followups_business_id",
        table_name="quotation_followups",
    )
    op.drop_table("quotation_followups")
