"""add business member role constraint

Revision ID: e50f66208582
Revises: 3c88359bd5a2
"""

from typing import Sequence, Union

from alembic import op


revision: str = "e50f66208582"
down_revision: Union[str, Sequence[str], None] = "3c88359bd5a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_business_members_role",
        "business_members",
        "role IN ('owner', 'manager', 'staff')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_business_members_role",
        "business_members",
        type_="check",
    )
