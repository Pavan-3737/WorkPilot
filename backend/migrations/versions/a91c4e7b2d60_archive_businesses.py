"""Add business archiving.

Revision ID: a91c4e7b2d60
Revises: f31a8c7d9b20
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a91c4e7b2d60"
down_revision: Union[str, Sequence[str], None] = "f31a8c7d9b20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

def upgrade() -> None:
    op.add_column("businesses", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_businesses_archived_at", "businesses", ["archived_at"], unique=False)

def downgrade() -> None:
    op.drop_index("ix_businesses_archived_at", table_name="businesses")
    op.drop_column("businesses", "archived_at")
