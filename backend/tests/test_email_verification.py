from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from backend.app.db.session import Base
from backend.app.models.email_verification_token import EmailVerificationToken
from backend.app.models.user import User
from backend.app.services.email_verification_service import (
    can_resend_verification,
    create_verification_token,
    hash_verification_token,
    verify_email_token,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine, expire_on_commit=False) as session:
        yield session

    engine.dispose()


def create_test_user(db: Session) -> User:
    user = User(
        full_name="Test User",
        email="test@example.com",
        password_hash="test-password-hash",
        is_active=True,
        is_verified=False,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_valid_token_verifies_email_once(db):
    user = create_test_user(db)
    token = create_verification_token(db, user)

    assert verify_email_token(db, token) is True
    assert user.is_verified is True
    assert verify_email_token(db, token) is False


def test_expired_token_is_rejected(db):
    user = create_test_user(db)
    token = create_verification_token(db, user)

    record = db.scalar(
        select(EmailVerificationToken).where(
            EmailVerificationToken.token_hash
            == hash_verification_token(token)
        )
    )
    record.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()

    assert verify_email_token(db, token) is False
    assert user.is_verified is False


def test_unknown_token_is_rejected(db):
    assert verify_email_token(db, "unknown-token-value-that-is-long-enough") is False


def test_inactive_user_cannot_be_verified(db):
    user = create_test_user(db)
    token = create_verification_token(db, user)

    user.is_active = False
    db.commit()

    assert verify_email_token(db, token) is False
    assert user.is_verified is False



def test_resend_is_blocked_during_cooldown(db):
    user = create_test_user(db)
    create_verification_token(db, user)

    assert can_resend_verification(db, user) is False


def test_resend_is_allowed_after_cooldown(db):
    user = create_test_user(db)
    create_verification_token(db, user)

    record = db.scalar(
        select(EmailVerificationToken).where(
            EmailVerificationToken.user_id == user.id
        )
    )
    record.created_at = datetime.now(timezone.utc) - timedelta(seconds=61)
    db.commit()

    assert can_resend_verification(db, user) is True
