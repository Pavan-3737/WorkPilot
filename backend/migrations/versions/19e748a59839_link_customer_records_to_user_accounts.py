"""link customer records to user accounts

Revision ID: 19e748a59839
Revises: 8b4c42c5c905
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "19e748a59839"
down_revision: Union[str, Sequence[str], None] = "8b4c42c5c905"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "customers",
        sa.Column("user_id", sa.UUID(), nullable=True),
    )

    op.create_foreign_key(
        "fk_customers_user_id_users",
        "customers",
        "users",
        ["user_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_unique_constraint(
        "uq_customers_user_id",
        "customers",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_customers_user_id",
        "customers",
        type_="unique",
    )

    op.drop_constraint(
        "fk_customers_user_id_users",
        "customers",
        type_="foreignkey",
    )

    op.drop_column("customers", "user_id")
