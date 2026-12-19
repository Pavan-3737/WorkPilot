import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models.email_verification_token import EmailVerificationToken
from backend.app.models.user import User


def hash_verification_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_verification_token(db: Session, user: User) -> str:
    settings = get_settings()

    # Invalidate any previous unused verification tokens.
    previous_tokens = db.scalars(
        select(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user.id,
            EmailVerificationToken.used_at.is_(None),
        )
    ).all()

    now = datetime.now(timezone.utc)

    for previous in previous_tokens:
        previous.used_at = now

    raw_token = secrets.token_urlsafe(32)

    verification = EmailVerificationToken(
        user_id=user.id,
        token_hash=hash_verification_token(raw_token),
        expires_at=now + timedelta(
            minutes=settings.email_verification_expire_minutes
        ),
    )

    db.add(verification)
    db.commit()

    return raw_token


def verify_email_token(db: Session, raw_token: str) -> bool:
    token_hash = hash_verification_token(raw_token)

    verification = db.scalar(
        select(EmailVerificationToken)
        .where(EmailVerificationToken.token_hash == token_hash)
        .with_for_update()
    )

    if verification is None or verification.used_at is not None:
        return False

    now = datetime.now(timezone.utc)
    expires_at = verification.expires_at

    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    if expires_at <= now:
        return False

    user = db.scalar(
        select(User).where(User.id == verification.user_id)
    )

    if user is None or not user.is_active:
        return False

    verification.used_at = now
    user.is_verified = True

    db.commit()
    return True


def can_resend_verification(
    db: Session,
    user: User,
    cooldown_seconds: int = 60,
) -> bool:
    latest_token = db.scalar(
        select(EmailVerificationToken)
        .where(EmailVerificationToken.user_id == user.id)
        .order_by(EmailVerificationToken.created_at.desc())
        .limit(1)
    )

    if latest_token is None:
        return True

    created_at = latest_token.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)

    return (
        datetime.now(timezone.utc) - created_at
        >= timedelta(seconds=cooldown_seconds)
    )
