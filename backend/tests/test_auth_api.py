import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.api import auth
from backend.app.db.session import Base, get_db
from backend.app.models.user import User
from backend.app.models.email_verification_token import EmailVerificationToken
from backend.app.services.email_service import EmailDeliveryError


@pytest.fixture
def setup():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    Base.metadata.create_all(bind=engine)

    TestingSessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
    )

    db = TestingSessionLocal()

    test_app = FastAPI()
    test_app.include_router(auth.router)

    def override_get_db():
        yield db

    test_app.dependency_overrides[get_db] = override_get_db

    client = TestClient(test_app)

    yield {"client": client, "db": db}

    client.close()
    db.close()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def registration_data():
    return {
        "full_name": "Test User",
        "email": "test@example.com",
        "password": "StrongPassword123!",
    }


def extract_token(email_html):
    match = re.search(
        r"/api/v1/auth/verify-email\?token=([^\"&]+)",
        email_html,
    )
    assert match is not None
    return match.group(1)


def test_registration_creates_unverified_account(setup, monkeypatch):
    sent_emails = []

    monkeypatch.setattr(
        auth,
        "send_email",
        lambda to, subject, html: sent_emails.append(
            {"to": to, "subject": subject, "html": html}
        ),
    )

    response = setup["client"].post(
        "/api/v1/auth/register",
        json=registration_data(),
    )

    assert response.status_code == 201
    assert response.json()["email"] == "test@example.com"
    assert response.json()["is_verified"] is False
    assert len(sent_emails) == 1

    token = extract_token(sent_emails[0]["html"])

    record = setup["db"].scalar(
        select(EmailVerificationToken)
    )

    assert record is not None
    assert record.token_hash != token


def test_duplicate_registration_returns_conflict(setup, monkeypatch):
    monkeypatch.setattr(auth, "send_email", lambda *args: None)

    first = setup["client"].post(
        "/api/v1/auth/register",
        json=registration_data(),
    )

    second = setup["client"].post(
        "/api/v1/auth/register",
        json=registration_data(),
    )

    assert first.status_code == 201
    assert second.status_code == 409


def test_registration_email_failure_returns_service_unavailable(
    setup,
    monkeypatch,
):
    def fail_email(*args):
        raise EmailDeliveryError("Email delivery failed")

    monkeypatch.setattr(auth, "send_email", fail_email)

    response = setup["client"].post(
        "/api/v1/auth/register",
        json=registration_data(),
    )

    assert response.status_code == 503

    user = setup["db"].scalar(
        select(User).where(User.email == "test@example.com")
    )

    assert user is not None
    assert user.is_verified is False


def test_unverified_user_can_login_only_after_email_confirmation(
    setup,
    monkeypatch,
):
    sent_emails = []

    monkeypatch.setattr(
        auth,
        "send_email",
        lambda to, subject, html: sent_emails.append(html),
    )

    registration = setup["client"].post(
        "/api/v1/auth/register",
        json=registration_data(),
    )

    assert registration.status_code == 201

    login_data = {
        "email": "test@example.com",
        "password": "StrongPassword123!",
    }

    login_before_verification = setup["client"].post(
        "/api/v1/auth/login",
        json=login_data,
    )

    assert login_before_verification.status_code == 401

    token = extract_token(sent_emails[0])

    confirmation = setup["client"].post(
        "/api/v1/auth/verify-email/confirm",
        json={"token": token},
    )

    assert confirmation.status_code == 200

    login_after_verification = setup["client"].post(
        "/api/v1/auth/login",
        json=login_data,
    )

    assert login_after_verification.status_code == 200
    assert login_after_verification.json()["token_type"] == "bearer"
    assert login_after_verification.json()["access_token"]


def test_verification_token_cannot_be_reused(setup, monkeypatch):
    sent_emails = []

    monkeypatch.setattr(
        auth,
        "send_email",
        lambda to, subject, html: sent_emails.append(html),
    )

    registration = setup["client"].post(
        "/api/v1/auth/register",
        json=registration_data(),
    )

    assert registration.status_code == 201

    token = extract_token(sent_emails[0])

    first = setup["client"].post(
        "/api/v1/auth/verify-email/confirm",
        json={"token": token},
    )

    second = setup["client"].post(
        "/api/v1/auth/verify-email/confirm",
        json={"token": token},
    )

    assert first.status_code == 200
    assert second.status_code == 400


def test_invalid_verification_token_is_rejected(setup):
    response = setup["client"].post(
        "/api/v1/auth/verify-email/confirm",
        json={"token": "invalid-token-value-that-is-long-enough"},
    )

    assert response.status_code == 400
