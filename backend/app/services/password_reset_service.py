import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.security import hash_password
from backend.app.models.password_reset_token import PasswordResetToken
from backend.app.models.user import User


def hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def can_request_password_reset(
    db: Session, user: User, cooldown_seconds: int = 60
) -> bool:
    latest = db.scalar(
        select(PasswordResetToken)
        .where(PasswordResetToken.user_id == user.id)
        .order_by(PasswordResetToken.created_at.desc())
        .limit(1)
    )

    if latest is None:
        return True

    created_at = latest.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)

    return (
        datetime.now(timezone.utc) - created_at
        >= timedelta(seconds=cooldown_seconds)
    )


def create_password_reset_token(db: Session, user: User) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)

    previous = db.scalars(
        select(PasswordResetToken).where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
    ).all()

    for item in previous:
        item.used_at = now

    raw_token = secrets.token_urlsafe(32)

    db.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=hash_reset_token(raw_token),
            expires_at=now + timedelta(
                minutes=settings.password_reset_expire_minutes
            ),
        )
    )
    db.commit()

    return raw_token


def reset_user_password(
    db: Session, raw_token: str, new_password: str
) -> bool:
    token_hash = hash_reset_token(raw_token)

    reset_token = db.scalar(
        select(PasswordResetToken)
        .where(PasswordResetToken.token_hash == token_hash)
        .with_for_update()
    )

    if reset_token is None or reset_token.used_at is not None:
        return False

    now = datetime.now(timezone.utc)
    expires_at = reset_token.expires_at

    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    if expires_at <= now:
        return False

    user = db.scalar(
        select(User).where(User.id == reset_token.user_id)
    )

    if user is None or not user.is_active:
        return False

    reset_token.used_at = now
    user.password_hash = hash_password(new_password)

    # Invalidate any other outstanding reset tokens for this user.
    others = db.scalars(
        select(PasswordResetToken).where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.id != reset_token.id,
            PasswordResetToken.used_at.is_(None),
        )
    ).all()

    for item in others:
        item.used_at = now

    db.commit()
    return True
