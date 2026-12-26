"""Add persistent quotation follow-up schedules."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "a72f9c1d4e60"
down_revision: Union[str, Sequence[str], None] = "c84f2d91a6b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "service_requests",
        sa.Column("quoted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "quotation_followup_schedules",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("business_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("service_request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["service_request_id"], ["service_requests.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("service_request_id", name="uq_quotation_followup_schedules_request"),
    )
    op.create_index("ix_quotation_followup_schedules_business_id", "quotation_followup_schedules", ["business_id"])
    op.create_index("ix_quotation_followup_schedules_due_at", "quotation_followup_schedules", ["due_at"])
    op.create_index("ix_quotation_followup_schedules_status", "quotation_followup_schedules", ["status"])


def downgrade() -> None:
    op.drop_index("ix_quotation_followup_schedules_status", table_name="quotation_followup_schedules")
    op.drop_index("ix_quotation_followup_schedules_due_at", table_name="quotation_followup_schedules")
    op.drop_index("ix_quotation_followup_schedules_business_id", table_name="quotation_followup_schedules")
    op.drop_table("quotation_followup_schedules")
    op.drop_column("service_requests", "quoted_at")
