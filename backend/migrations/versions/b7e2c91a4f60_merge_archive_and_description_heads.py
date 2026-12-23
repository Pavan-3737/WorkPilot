"""Merge archive and business description migration heads.

Revision ID: b7e2c91a4f60
Revises: a91c4e7b2d60, d9a4c6e8f210
"""
from typing import Sequence, Union

revision: str = "b7e2c91a4f60"
down_revision: Union[str, Sequence[str], None] = (
    "a91c4e7b2d60",
    "d9a4c6e8f210",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
