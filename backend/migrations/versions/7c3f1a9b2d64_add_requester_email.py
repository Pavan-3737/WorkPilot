"""add requester email to service requests"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "7c3f1a9b2d64"
down_revision: Union[str, Sequence[str], None] = "469211eaaee1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "service_requests",
        sa.Column("requester_email", sa.String(length=320), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("service_requests", "requester_email")
