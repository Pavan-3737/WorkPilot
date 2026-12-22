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



def test_registration_creates_verified_account_without_email(setup, monkeypatch):
    sent_emails = []
    monkeypatch.setattr(
        auth, "send_email",
        lambda *args: sent_emails.append(args),
    )

    response = setup["client"].post(
        "/api/v1/auth/register",
        json=registration_data(),
    )

    assert response.status_code == 201
    assert response.json()["email"] == "test@example.com"
    assert response.json()["is_verified"] is True
    assert sent_emails == []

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



def test_registration_succeeds_without_sending_email(setup, monkeypatch):
    def fail_email(*args):
        raise EmailDeliveryError("Email delivery failed")

    monkeypatch.setattr(auth, "send_email", fail_email)

    response = setup["client"].post(
        "/api/v1/auth/register",
        json=registration_data(),
    )

    assert response.status_code == 201
    assert response.json()["is_verified"] is True


def test_user_can_login_immediately_after_registration(setup, monkeypatch):
    monkeypatch.setattr(
        auth, "send_email",
        lambda *args: (_ for _ in ()).throw(
            AssertionError("Registration must not send email")
        ),
    )

    registration = setup["client"].post(
        "/api/v1/auth/register",
        json=registration_data(),
    )
    assert registration.status_code == 201

    login = setup["client"].post(
        "/api/v1/auth/login",
        json={
            "email": "test@example.com",
            "password": "StrongPassword123!",
        },
    )

    assert login.status_code == 200
    assert login.json()["access_token"]


def test_verification_token_cannot_be_reused(setup):
    from backend.app.services.email_verification_service import (
        create_verification_token,
    )

    setup["client"].post(
        "/api/v1/auth/register",
        json=registration_data(),
    )
    user = setup["db"].scalar(
        select(User).where(User.email == "test@example.com")
    )
    token = create_verification_token(setup["db"], user)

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
