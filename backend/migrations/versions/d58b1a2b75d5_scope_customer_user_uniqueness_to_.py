"""scope customer user uniqueness to business

Revision ID: d58b1a2b75d5
Revises: a5e9e76f89ad
Create Date: 2026-12-19 11:39:47.802531

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd58b1a2b75d5'
down_revision: Union[str, Sequence[str], None] = 'a5e9e76f89ad'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Allow one customer account to be linked per business."""
    op.drop_constraint(
        "uq_customers_user_id",
        "customers",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_customers_business_user",
        "customers",
        ["business_id", "user_id"],
    )


def downgrade() -> None:
    """Restore global customer account uniqueness."""
    op.drop_constraint(
        "uq_customers_business_user",
        "customers",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_customers_user_id",
        "customers",
        ["user_id"],
    )
