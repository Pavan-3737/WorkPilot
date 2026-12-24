import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.api.customers import router as customers_router
from backend.app.core.dependencies import get_current_user
from backend.app.db.session import Base, get_db
from backend.app.models.business import Business
from backend.app.models.business_member import BusinessMember
from backend.app.models.user import User
from backend.app.models.service_request import ServiceRequest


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

    owner = User(
        id=uuid.uuid4(),
        full_name="Owner",
        email="owner@example.com",
        password_hash="test-hash",
        is_active=True,
        is_verified=True,
    )

    manager = User(
        id=uuid.uuid4(),
        full_name="Manager",
        email="manager@example.com",
        password_hash="test-hash",
        is_active=True,
        is_verified=True,
    )

    staff = User(
        id=uuid.uuid4(),
        full_name="Staff",
        email="staff@example.com",
        password_hash="test-hash",
        is_active=True,
        is_verified=True,
    )

    outsider = User(
        id=uuid.uuid4(),
        full_name="Outsider",
        email="outsider@example.com",
        password_hash="test-hash",
        is_active=True,
        is_verified=True,
    )

    business = Business(
        id=uuid.uuid4(),
        name="Test Business",
        slug="test-business",
        business_type="Home repair",
        is_active=True,
    )

    second_business = Business(
        id=uuid.uuid4(),
        name="Second Business",
        slug="second-business",
        business_type="Salon",
        is_active=True,
    )

    db.add_all([
        owner,
        manager,
        staff,
        outsider,
        business,
        second_business,
    ])
    db.flush()

    db.add_all([
        BusinessMember(
            id=uuid.uuid4(),
            business_id=business.id,
            user_id=owner.id,
            role="owner",
        ),
        BusinessMember(
            id=uuid.uuid4(),
            business_id=business.id,
            user_id=manager.id,
            role="manager",
        ),
        BusinessMember(
            id=uuid.uuid4(),
            business_id=business.id,
            user_id=staff.id,
            role="staff",
        ),
    ])

    db.commit()

    test_app = FastAPI()
    test_app.include_router(customers_router)

    current_user = {"user": owner}

    def override_get_db():
        yield db

    def override_current_user():
        return current_user["user"]

    test_app.dependency_overrides[get_db] = override_get_db
    test_app.dependency_overrides[get_current_user] = override_current_user

    client = TestClient(test_app)

    yield {
        "client": client,
        "current_user": current_user,
        "owner": owner,
        "manager": manager,
        "staff": staff,
        "outsider": outsider,
        "business": business,
        "second_business": second_business,
        "db": db,
    }

    client.close()
    db.close()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def create_test_customer(client, business_id):
    return client.post(
        f"/api/v1/businesses/{business_id}/customers/",
        json={
            "full_name": "Rahul Sharma",
            "email": "rahul@example.com",
            "phone": "9876543210",
            "address": "Bengaluru",
            "notes": "Preferred contact by phone",
        },
    )


def test_owner_can_create_and_update_customer(setup):
    client = setup["client"]
    business_id = setup["business"].id

    response = create_test_customer(client, business_id)

    assert response.status_code == 201
    customer = response.json()
    assert customer["full_name"] == "Rahul Sharma"
    assert customer["email"] == "rahul@example.com"

    update_response = client.patch(
        f"/api/v1/businesses/{business_id}/customers/{customer['id']}",
        json={"full_name": "Rahul K Sharma", "phone": "9999999999"},
    )

    assert update_response.status_code == 200
    assert update_response.json()["full_name"] == "Rahul K Sharma"
    assert update_response.json()["phone"] == "9999999999"


def test_manager_can_create_customer(setup):
    setup["current_user"]["user"] = setup["manager"]

    response = create_test_customer(
        setup["client"],
        setup["business"].id,
    )

    assert response.status_code == 201
    assert response.json()["full_name"] == "Rahul Sharma"


def test_staff_can_view_but_cannot_manage_customers(setup):
    client = setup["client"]
    business_id = setup["business"].id

    created = create_test_customer(client, business_id)
    assert created.status_code == 201

    customer_id = created.json()["id"]
    setup["current_user"]["user"] = setup["staff"]

    list_response = client.get(
        f"/api/v1/businesses/{business_id}/customers/"
    )

    update_response = client.patch(
        f"/api/v1/businesses/{business_id}/customers/{customer_id}",
        json={"full_name": "Unauthorized Change"},
    )

    deactivate_response = client.patch(
        f"/api/v1/businesses/{business_id}/customers/{customer_id}/deactivate"
    )

    assert list_response.status_code == 200
    assert len(list_response.json()) == 1
    assert update_response.status_code == 403
    assert deactivate_response.status_code == 403


def test_non_member_cannot_view_or_create_customers(setup):
    setup["current_user"]["user"] = setup["outsider"]

    business_id = setup["business"].id

    list_response = setup["client"].get(
        f"/api/v1/businesses/{business_id}/customers/"
    )

    create_response = create_test_customer(
        setup["client"],
        business_id,
    )

    assert list_response.status_code == 403
    assert create_response.status_code == 403


def test_customer_cannot_be_accessed_through_another_business(setup):
    client = setup["client"]
    first_business_id = setup["business"].id
    second_business_id = setup["second_business"].id

    created = create_test_customer(client, first_business_id)
    assert created.status_code == 201

    customer_id = created.json()["id"]

    setup["db"].add(
        BusinessMember(
            id=uuid.uuid4(),
            business_id=second_business_id,
            user_id=setup["owner"].id,
            role="owner",
        )
    )
    setup["db"].commit()

    response = client.patch(
        f"/api/v1/businesses/{second_business_id}/customers/{customer_id}",
        json={"full_name": "Unauthorized Change"},
    )

    assert response.status_code == 404


def test_deactivated_customer_is_hidden_from_active_list(setup):
    client = setup["client"]
    business_id = setup["business"].id

    created = create_test_customer(client, business_id)
    assert created.status_code == 201

    customer_id = created.json()["id"]

    deactivate_response = client.patch(
        f"/api/v1/businesses/{business_id}/customers/{customer_id}/deactivate"
    )

    assert deactivate_response.status_code == 200
    assert deactivate_response.json()["is_active"] is False

    list_response = client.get(
        f"/api/v1/businesses/{business_id}/customers/"
    )

    assert list_response.status_code == 200
    assert list_response.json() == []


def test_customer_name_cannot_be_set_to_null(setup):
    client = setup["client"]
    business_id = setup["business"].id

    created = create_test_customer(client, business_id)
    assert created.status_code == 201

    customer_id = created.json()["id"]

    response = client.patch(
        f"/api/v1/businesses/{business_id}/customers/{customer_id}",
        json={"full_name": None},
    )

    assert response.status_code == 422


def test_customer_update_cannot_be_empty(setup):
    client = setup["client"]
    business_id = setup["business"].id

    created = create_test_customer(client, business_id)
    assert created.status_code == 201

    customer_id = created.json()["id"]

    response = client.patch(
        f"/api/v1/businesses/{business_id}/customers/{customer_id}",
        json={},
    )

    assert response.status_code == 422

def test_verified_customer_can_link_own_account(setup):
    client = setup["client"]
    business_id = setup["business"].id

    created = client.post(
        f"/api/v1/businesses/{business_id}/customers/",
        json={
            "full_name": "Owner Customer",
            "email": setup["owner"].email,
            "phone": "9876543210",
        },
    )
    assert created.status_code == 201

    fetch_request = ServiceRequest(
        business_id=business_id,
        customer_id=None,
        requester_email=setup["owner"].email,
        title="Washer repair from Fetch",
        description="Washer is not draining",
    )
    setup["db"].add(fetch_request)
    setup["db"].commit()

    response = client.post(
        f"/api/v1/businesses/{business_id}/customers/link-my-account"
    )

    assert response.status_code == 200
    assert response.json()["id"] == created.json()["id"]

    linked_customer = setup["db"].get(
        __import__("backend.app.models.customer", fromlist=["Customer"]).Customer,
        uuid.UUID(created.json()["id"]),
    )
    assert linked_customer.user_id == setup["owner"].id
    setup["db"].refresh(fetch_request)
    assert fetch_request.customer_id == linked_customer.id


def test_unverified_customer_cannot_link_account(setup):
    client = setup["client"]
    business_id = setup["business"].id

    created = client.post(
        f"/api/v1/businesses/{business_id}/customers/",
        json={
            "full_name": "Owner Customer",
            "email": setup["owner"].email,
            "phone": "9876543210",
        },
    )
    assert created.status_code == 201

    setup["owner"].is_verified = False
    setup["db"].commit()

    response = client.post(
        f"/api/v1/businesses/{business_id}/customers/link-my-account"
    )

    assert response.status_code == 403
