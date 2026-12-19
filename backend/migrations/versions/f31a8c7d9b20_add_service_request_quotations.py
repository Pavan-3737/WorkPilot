"""Add business quotation fields to service requests.

Revision ID: f31a8c7d9b20
Revises: d58b1a2b75d5
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f31a8c7d9b20"
down_revision: Union[str, Sequence[str], None] = "d58b1a2b75d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "service_requests",
        sa.Column("quoted_amount", sa.Numeric(10, 2), nullable=True),
    )
    op.add_column(
        "service_requests",
        sa.Column(
            "quote_currency",
            sa.String(length=3),
            server_default="INR",
            nullable=False,
        ),
    )
    op.add_column(
        "service_requests",
        sa.Column("quote_notes", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("service_requests", "quote_notes")
    op.drop_column("service_requests", "quote_currency")
    op.drop_column("service_requests", "quoted_amount")
