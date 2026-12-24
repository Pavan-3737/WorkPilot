import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.api.fetch_agent import router as fetch_agent_router
from backend.app.core.dependencies import get_current_user
from backend.app.db.session import Base, get_db
from backend.app.models.business import Business
from backend.app.models.business_member import BusinessMember
from backend.app.models.user import User


@pytest.fixture
def setup():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(
        bind=engine, autoflush=False, expire_on_commit=False
    )
    db = TestingSessionLocal()

    owner = User(
        id=uuid.uuid4(),
        full_name="Test Owner",
        email="fetch-owner@example.com",
        password_hash="test-hash",
        is_active=True,
        is_verified=True,
    )
    business = Business(
        id=uuid.uuid4(),
        name="Fetch Repair Business",
        slug="fetch-repair-business",
        business_type="Repairs & Maintenance",
        is_active=True,
    )
    other_business = Business(
        id=uuid.uuid4(),
        name="Other Business",
        slug="other-fetch-business",
        business_type="Repairs & Maintenance",
        is_active=True,
    )

    db.add_all([owner, business, other_business])
    db.flush()
    db.add(BusinessMember(
        id=uuid.uuid4(),
        business_id=business.id,
        user_id=owner.id,
        role="owner",
    ))
    db.commit()

    app = FastAPI()
    app.include_router(fetch_agent_router)
    current_user = {"user": owner}

    def override_get_db():
        yield db

    def override_current_user():
        return current_user["user"]

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_current_user
    client = TestClient(app)

    yield {
        "client": client,
        "db": db,
        "owner": owner,
        "business": business,
        "other_business": other_business,
        "app": app,
        "set_current_user": lambda user: current_user.update(user=user),
    }

    client.close()
    db.close()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()
from backend.app.models.service import Service


def test_fixture_creates_businesses_and_repair_service(setup):
    db = setup["db"]
    business = setup["business"]

    service = Service(
        id=uuid.uuid4(),
        business_id=business.id,
        name="Washing Machine Repair",
        description="Inspection and repair",
        duration_minutes=60,
        base_price=500,
        currency="INR",
        is_active=True,
    )
    db.add(service)
    db.commit()

    saved = db.get(Service, service.id)
    assert saved is not None
    assert saved.business_id == business.id
    assert saved.name == "Washing Machine Repair"
from backend.app.models.fetch_agent_connection import FetchAgentConnection


def test_fetch_connection_is_scoped_to_business(setup):
    db = setup["db"]
    business = setup["business"]

    connection = FetchAgentConnection(
        id=uuid.uuid4(),
        business_id=business.id,
        token_hash="a" * 64,
        is_active=True,
    )
    db.add(connection)
    db.commit()

    saved = db.get(FetchAgentConnection, connection.id)
    assert saved is not None
    assert saved.business_id == business.id
    assert saved.is_active is True
from backend.app.services.fetch_agent_service import (
    authenticate_fetch_connection,
    create_or_rotate_fetch_connection,
    hash_fetch_token,
    revoke_fetch_connection,
)


def test_fetch_connection_generates_and_authenticates_token(setup):
    db = setup["db"]
    business = setup["business"]

    raw_token, connection = create_or_rotate_fetch_connection(
        db, business.id
    )

    assert raw_token
    assert connection.token_hash == hash_fetch_token(raw_token)
    assert connection.token_hash != raw_token

    authenticated = authenticate_fetch_connection(db, raw_token)
    assert authenticated is not None
    assert authenticated.business_id == business.id
    assert authenticated.last_used_at is not None


def test_fetch_connection_rotation_invalidates_old_token(setup):
    db = setup["db"]
    business = setup["business"]

    old_token, _ = create_or_rotate_fetch_connection(db, business.id)
    new_token, _ = create_or_rotate_fetch_connection(db, business.id)

    assert old_token != new_token
    assert authenticate_fetch_connection(db, old_token) is None
    assert authenticate_fetch_connection(db, new_token) is not None


def test_fetch_connection_revocation_blocks_authentication(setup):
    db = setup["db"]
    business = setup["business"]

    raw_token, _ = create_or_rotate_fetch_connection(db, business.id)

    assert revoke_fetch_connection(db, business.id) is True
    assert authenticate_fetch_connection(db, raw_token) is None
    assert revoke_fetch_connection(db, business.id) is False


def test_fetch_token_cannot_authenticate_another_business(setup):
    db = setup["db"]
    business = setup["business"]
    other_business = setup["other_business"]

    raw_token, connection = create_or_rotate_fetch_connection(
        db, business.id
    )

    assert connection.business_id != other_business.id
    assert authenticate_fetch_connection(db, raw_token).business_id == business.id
import pytest
from pydantic import ValidationError

from backend.app.schemas.fetch_agent import FetchRepairRequestCreate


def test_fetch_request_accepts_valid_repair_details():
    request = FetchRepairRequestCreate(
        external_reference="schema-test-001",
        title="Washing machine not draining",
        description="Customer reports water remains inside.",
    )

    assert request.title == "Washing machine not draining"


@pytest.mark.parametrize("field", ["business_id", "customer_id"])
def test_fetch_request_rejects_untrusted_identity_fields(field):
    payload = {
        "external_reference": "schema-test-002",
        "title": "Washing machine repair",
        field: str(uuid.uuid4()),
    }

    with pytest.raises(ValidationError):
        FetchRepairRequestCreate(**payload)





def test_fetch_api_creates_request_for_connected_business(setup):
    db = setup["db"]
    business = setup["business"]
    client = setup["client"]

    raw_token, _ = create_or_rotate_fetch_connection(db, business.id)

    response = client.post(
        "/api/v1/fetch-agent/repair-requests",
        headers={"Authorization": f"Bearer {raw_token}"},
        json={
            "external_reference": "fetch-test-001",
            "title": "Washing machine not draining",
            "description": "Customer reports water remains inside.",
        },
    )

    assert response.status_code == 201
    assert response.json()["business_id"] == str(business.id)
    assert response.json()["title"] == "Washing machine not draining"


def test_fetch_api_same_external_reference_returns_existing_request(setup):
    db = setup["db"]
    business = setup["business"]
    client = setup["client"]

    raw_token, _ = create_or_rotate_fetch_connection(db, business.id)
    headers = {"Authorization": f"Bearer {raw_token}"}
    payload = {
        "external_reference": "fetch-idempotency-test-001",
        "title": "Washing machine not draining",
        "description": "Customer reports water remains inside.",
    }

    first = client.post(
        "/api/v1/fetch-agent/repair-requests",
        headers=headers,
        json=payload,
    )
    second = client.post(
        "/api/v1/fetch-agent/repair-requests",
        headers=headers,
        json=payload,
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert first.json()["status"] == "pending"
    assert second.json()["status"] == "pending"


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer invalid-token"}],
)
def test_fetch_api_rejects_missing_or_invalid_credentials(setup, headers):
    response = setup["client"].post(
        "/api/v1/fetch-agent/repair-requests",
        headers=headers,
        json={"external_reference": "fetch-test-auth", "title": "Washing machine repair"},
    )

    assert response.status_code == 401

def test_fetch_api_rejects_untrusted_business_and_customer_ids(setup):
    db = setup["db"]
    business = setup["business"]
    other_business = setup["other_business"]

    raw_token, _ = create_or_rotate_fetch_connection(db, business.id)

    response = setup["client"].post(
        "/api/v1/fetch-agent/repair-requests",
        headers={"Authorization": f"Bearer {raw_token}"},
        json={
            "external_reference": "fetch-test-untrusted",
            "title": "Washing machine repair",
            "business_id": str(other_business.id),
            "customer_id": str(uuid.uuid4()),
        },
    )

    assert response.status_code == 422

def test_fetch_api_rejects_revoked_credential(setup):
    db = setup["db"]
    business = setup["business"]

    raw_token, _ = create_or_rotate_fetch_connection(db, business.id)
    assert revoke_fetch_connection(db, business.id) is True

    response = setup["client"].post(
        "/api/v1/fetch-agent/repair-requests",
        headers={"Authorization": f"Bearer {raw_token}"},
        json={"external_reference": "fetch-test-revoked", "title": "Washing machine repair"},
    )

    assert response.status_code == 401

def test_fetch_api_rejects_service_from_another_business(setup):
    db = setup["db"]
    business = setup["business"]
    other_business = setup["other_business"]

    other_service = Service(
        id=uuid.uuid4(),
        business_id=other_business.id,
        name="Other Business Repair",
        duration_minutes=60,
        base_price=500,
        currency="INR",
        is_active=True,
    )
    db.add(other_service)
    db.commit()

    raw_token, _ = create_or_rotate_fetch_connection(db, business.id)

    response = setup["client"].post(
        "/api/v1/fetch-agent/repair-requests",
        headers={"Authorization": f"Bearer {raw_token}"},
        json={
            "external_reference": "fetch-test-foreign-service",
            "title": "Washing machine repair",
            "service_id": str(other_service.id),
        },
    )

    assert response.status_code == 422



def test_fetch_connection_api_owner_can_generate_and_revoke(setup):
    business = setup["business"]
    client = setup["client"]

    response = client.post(
        f"/api/v1/fetch-agent/businesses/{business.id}/connection"
    )
    assert response.status_code == 200
    token = response.json()["token"]
    assert token
    assert response.json()["business_id"] == str(business.id)

    revoked = client.delete(
        f"/api/v1/fetch-agent/businesses/{business.id}/connection"
    )
    assert revoked.status_code == 200
    assert revoked.json()["is_active"] is False
    assert authenticate_fetch_connection(setup["db"], token) is None


@pytest.mark.parametrize("role", ["manager", "staff"])
def test_fetch_connection_api_rejects_non_owner(setup, role):
    db = setup["db"]
    business = setup["business"]

    user = User(
        id=uuid.uuid4(),
        full_name=f"Test {role.title()}",
        email=f"fetch-{role}@example.com",
        password_hash="test-hash",
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    db.flush()
    db.add(BusinessMember(
        id=uuid.uuid4(),
        business_id=business.id,
        user_id=user.id,
        role=role,
    ))
    db.commit()

    setup["set_current_user"](user)

    generated = setup["client"].post(
        f"/api/v1/fetch-agent/businesses/{business.id}/connection"
    )
    revoked = setup["client"].delete(
        f"/api/v1/fetch-agent/businesses/{business.id}/connection"
    )

    assert generated.status_code == 403
    assert revoked.status_code == 403
