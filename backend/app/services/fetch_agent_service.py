import hashlib
import secrets
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models.fetch_agent_connection import FetchAgentConnection


def hash_fetch_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_or_rotate_fetch_connection(
    db: Session,
    business_id: UUID,
) -> tuple[str, FetchAgentConnection]:
    raw_token = secrets.token_urlsafe(32)

    connection = db.scalar(
        select(FetchAgentConnection).where(
            FetchAgentConnection.business_id == business_id
        )
    )

    if connection is None:
        connection = FetchAgentConnection(
            business_id=business_id,
            token_hash=hash_fetch_token(raw_token),
            is_active=True,
        )
        db.add(connection)
    else:
        connection.token_hash = hash_fetch_token(raw_token)
        connection.is_active = True
        connection.revoked_at = None

    db.commit()
    db.refresh(connection)

    return raw_token, connection


def authenticate_fetch_connection(
    db: Session,
    token: str,
) -> FetchAgentConnection | None:
    if not token or not token.strip():
        return None

    connection = db.scalar(
        select(FetchAgentConnection).where(
            FetchAgentConnection.token_hash == hash_fetch_token(token)
        )
    )

    if (
        connection is None
        or not connection.is_active
        or connection.revoked_at is not None
    ):
        return None

    connection.last_used_at = datetime.now(timezone.utc)
    db.commit()

    return connection


def revoke_fetch_connection(
    db: Session,
    business_id: UUID,
) -> bool:
    connection = db.scalar(
        select(FetchAgentConnection).where(
            FetchAgentConnection.business_id == business_id
        )
    )

    if connection is None or not connection.is_active:
        return False

    connection.is_active = False
    connection.revoked_at = datetime.now(timezone.utc)
    db.commit()

    return True
