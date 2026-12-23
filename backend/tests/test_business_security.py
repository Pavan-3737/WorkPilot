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



def authenticate_as(user):
    app.dependency_overrides[get_current_user] = lambda: user


def test_owner_can_archive_business_and_it_leaves_active_list(test_client, test_db):
    owner = create_test_user(test_db, "archive-owner@example.com")
    business = create_test_business(test_db, owner, "Archive Shop", "archive-shop")
    authenticate_as(owner)

    response = test_client.post(f"/api/v1/businesses/{business.id}/archive")

    assert response.status_code == 200
    assert response.json()["archived_at"] is not None
    assert test_client.get("/api/v1/businesses/").json() == []

    archived = test_client.get("/api/v1/businesses/archived")
    assert archived.status_code == 200
    assert len(archived.json()) == 1
    assert archived.json()[0]["id"] == str(business.id)


def test_owner_can_restore_archived_business(test_client, test_db):
    owner = create_test_user(test_db, "restore-owner@example.com")
    business = create_test_business(test_db, owner, "Restore Shop", "restore-shop")
    authenticate_as(owner)

    archived = test_client.post(f"/api/v1/businesses/{business.id}/archive")
    assert archived.status_code == 200

    restored = test_client.post(f"/api/v1/businesses/{business.id}/restore")

    assert restored.status_code == 200
    assert restored.json()["archived_at"] is None

    active = test_client.get("/api/v1/businesses/")
    assert active.status_code == 200
    assert len(active.json()) == 1
    assert active.json()[0]["id"] == str(business.id)
    assert test_client.get("/api/v1/businesses/archived").json() == []


def test_owner_can_permanently_delete_archived_business(test_client, test_db):
    owner = create_test_user(test_db, "delete-owner@example.com")
    business = create_test_business(test_db, owner, "Delete Shop", "delete-shop")
    authenticate_as(owner)

    archived = test_client.post(f"/api/v1/businesses/{business.id}/archive")
    assert archived.status_code == 200

    deleted = test_client.delete(f"/api/v1/businesses/{business.id}")

    assert deleted.status_code == 204
    assert test_db.get(Business, business.id) is None


def test_active_business_cannot_be_permanently_deleted(test_client, test_db):
    owner = create_test_user(test_db, "active-delete@example.com")
    business = create_test_business(test_db, owner, "Active Shop", "active-shop")
    authenticate_as(owner)

    response = test_client.delete(f"/api/v1/businesses/{business.id}")

    assert response.status_code == 409
    assert test_db.get(Business, business.id) is not None


@pytest.mark.parametrize("role", ["manager", "staff"])
@pytest.mark.parametrize("action", ["archive", "restore", "delete"])
def test_non_owner_cannot_archive_restore_or_delete(
    test_client, test_db, role, action
):
    from datetime import datetime, timezone

    owner = create_test_user(test_db, f"owner-{role}-{action}@example.com")
    actor = create_test_user(test_db, f"actor-{role}-{action}@example.com")
    business = create_test_business(
        test_db, owner, f"Protected {role} {action}", f"protected-{role}-{action}"
    )

    if action in ("restore", "delete"):
        business.archived_at = datetime.now(timezone.utc)
        test_db.commit()

    test_db.add(BusinessMember(
        id=uuid.uuid4(),
        business_id=business.id,
        user_id=actor.id,
        role=role,
    ))
    test_db.commit()

    authenticate_as(actor)

    if action == "delete":
        response = test_client.delete(f"/api/v1/businesses/{business.id}")
    else:
        response = test_client.post(
            f"/api/v1/businesses/{business.id}/{action}"
        )

    assert response.status_code == 403
    assert test_db.get(Business, business.id) is not None
