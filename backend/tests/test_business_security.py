import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.db.session import Base, get_db
from backend.app.main import app
from backend.app.core.dependencies import get_current_user
from backend.app.models.user import User
from backend.app.models.business import Business
from backend.app.models.business_member import BusinessMember


@pytest.fixture
def test_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    TestingSessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
    )

    Base.metadata.create_all(bind=engine)

    db = TestingSessionLocal()

    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture
def test_client(test_db):
    def override_get_db():
        yield test_db

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as client:
        yield client

    app.dependency_overrides.clear()


def create_test_user(db, email):
    user = User(
        id=uuid.uuid4(),
        full_name="Test User",
        email=email,
        password_hash="test-hash",
        is_active=True,
        is_verified=True,
    )

    db.add(user)
    db.commit()
    db.refresh(user)

    return user


def create_test_business(db, user, name, slug):
    business = Business(
        id=uuid.uuid4(),
        name=name,
        slug=slug,
        business_type="Home repair",
        is_active=True,
    )

    db.add(business)
    db.flush()

    membership = BusinessMember(
        id=uuid.uuid4(),
        business_id=business.id,
        user_id=user.id,
        role="owner",
    )

    db.add(membership)
    db.commit()
    db.refresh(business)

    return business


def test_unauthenticated_user_cannot_list_businesses(test_client):
    response = test_client.get("/api/v1/businesses/")

    assert response.status_code == 401


def test_user_can_only_see_their_own_businesses(
    test_client,
    test_db,
):
    first_user = create_test_user(
        test_db,
        "first@example.com",
    )

    second_user = create_test_user(
        test_db,
        "second@example.com",
    )

    first_business = create_test_business(
        test_db,
        first_user,
        "First Business",
        "first-business",
    )

    create_test_business(
        test_db,
        second_user,
        "Second Business",
        "second-business",
    )

    app.dependency_overrides[get_current_user] = (
        lambda: first_user
    )

    response = test_client.get("/api/v1/businesses/")

    assert response.status_code == 200

    businesses = response.json()

    assert len(businesses) == 1
    assert businesses[0]["id"] == str(first_business.id)
    assert businesses[0]["name"] == "First Business"
    assert businesses[0]["slug"] == "first-business"
    assert "Second Business" not in str(businesses)


def test_user_without_membership_sees_no_businesses(
    test_client,
    test_db,
):
    first_user = create_test_user(
        test_db,
        "owner@example.com",
    )

    second_user = create_test_user(
        test_db,
        "outsider@example.com",
    )

    create_test_business(
        test_db,
        first_user,
        "Private Business",
        "private-business",
    )

    app.dependency_overrides[get_current_user] = (
        lambda: second_user
    )

    response = test_client.get("/api/v1/businesses/")

    assert response.status_code == 200
    assert response.json() == []
