"""Add business description.

Revision ID: d9a4c6e8f210
Revises: b7c4d2e9a610
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "d9a4c6e8f210"
down_revision: Union[str, Sequence[str], None] = "b7c4d2e9a610"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.add_column("businesses", sa.Column("description", sa.Text(), nullable=True))

def downgrade() -> None:
    op.drop_column("businesses", "description")
