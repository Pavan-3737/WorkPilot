import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.api.appointments import (
    business_router as business_appointments_router,
    request_appointment_router,
    customer_router as customer_appointments_router,
)
from backend.app.models.appointment import Appointment
from backend.app.models.service_request import ServiceRequest
from backend.app.api.service_requests import (
    customer_router as customer_service_requests_router,
    router as service_requests_router,
)
from backend.app.core.dependencies import get_current_user
from backend.app.db.session import Base, get_db
from backend.app.models.business import Business
from backend.app.models.business_member import BusinessMember
from backend.app.models.customer import Customer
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
    test_app.include_router(service_requests_router)
    test_app.include_router(customer_service_requests_router)
    test_app.include_router(business_appointments_router)
    test_app.include_router(request_appointment_router)
    test_app.include_router(customer_appointments_router)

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


def create_test_request(client, business_id):
    return client.post(
        f"/api/v1/businesses/{business_id}/requests/",
        json={
            "title": "Repair washing machine",
            "description": "Machine is not draining water.",
        },
    )


def test_owner_can_create_and_update_request(setup):
    client = setup["client"]
    business_id = setup["business"].id

    response = create_test_request(client, business_id)

    assert response.status_code == 201
    request_data = response.json()
    assert request_data["title"] == "Repair washing machine"
    assert request_data["status"] == "pending"

    update_response = client.patch(
        f"/api/v1/businesses/{business_id}/requests/{request_data['id']}",
        json={
            "title": "Washing machine repair",
            "status": "in_review",
        },
    )

    assert update_response.status_code == 200
    assert update_response.json()["title"] == "Washing machine repair"
    assert update_response.json()["status"] == "in_review"


def test_manager_can_create_request(setup):
    setup["current_user"]["user"] = setup["manager"]

    response = create_test_request(
        setup["client"],
        setup["business"].id,
    )

    assert response.status_code == 201
    assert response.json()["title"] == "Repair washing machine"


def test_staff_can_view_but_cannot_manage_requests(setup):
    client = setup["client"]
    business_id = setup["business"].id

    created = create_test_request(client, business_id)
    assert created.status_code == 201

    request_id = created.json()["id"]
    setup["current_user"]["user"] = setup["staff"]

    list_response = client.get(
        f"/api/v1/businesses/{business_id}/requests/"
    )

    update_response = client.patch(
        f"/api/v1/businesses/{business_id}/requests/{request_id}",
        json={"title": "Unauthorized change"},
    )

    assert list_response.status_code == 200
    assert len(list_response.json()) == 1
    assert update_response.status_code == 403


def test_non_member_cannot_view_or_create_requests(setup):
    setup["current_user"]["user"] = setup["outsider"]

    business_id = setup["business"].id

    list_response = setup["client"].get(
        f"/api/v1/businesses/{business_id}/requests/"
    )

    create_response = create_test_request(
        setup["client"],
        business_id,
    )

    assert list_response.status_code == 403
    assert create_response.status_code == 403


def test_request_cannot_be_accessed_through_another_business(setup):
    client = setup["client"]
    first_business_id = setup["business"].id
    second_business_id = setup["second_business"].id

    created = create_test_request(client, first_business_id)
    assert created.status_code == 201

    request_id = created.json()["id"]

    setup["db"].add(
        BusinessMember(
            id=uuid.uuid4(),
            business_id=second_business_id,
            user_id=setup["owner"].id,
            role="owner",
        )
    )
    setup["db"].commit()

    response = client.get(
        f"/api/v1/businesses/{second_business_id}/requests/{request_id}"
    )

    assert response.status_code == 404


def test_invalid_status_transition_is_rejected(setup):
    client = setup["client"]
    business_id = setup["business"].id

    created = create_test_request(client, business_id)
    assert created.status_code == 201

    request_id = created.json()["id"]

    response = client.patch(
        f"/api/v1/businesses/{business_id}/requests/{request_id}",
        json={"status": "completed"},
    )

    assert response.status_code == 409


def test_business_cannot_mark_request_as_customer_accepted(setup):
    client = setup["client"]
    business_id = setup["business"].id

    created = create_test_request(client, business_id)
    assert created.status_code == 201

    request_id = created.json()["id"]

    response = client.patch(
        f"/api/v1/businesses/{business_id}/requests/{request_id}",
        json={"status": "accepted"},
    )

    assert response.status_code == 422


def test_request_update_cannot_be_empty(setup):
    client = setup["client"]
    business_id = setup["business"].id

    created = create_test_request(client, business_id)
    assert created.status_code == 201

    request_id = created.json()["id"]

    response = client.patch(
        f"/api/v1/businesses/{business_id}/requests/{request_id}",
        json={},
    )

    assert response.status_code == 422



def create_linked_customer(setup):
    customer = Customer(
        id=uuid.uuid4(),
        business_id=setup["business"].id,
        user_id=setup["owner"].id,
        full_name=setup["owner"].full_name,
        email=setup["owner"].email,
        is_active=True,
    )
    setup["db"].add(customer)
    setup["db"].commit()
    return customer


def test_business_can_issue_quotation_with_amount(setup):
    client = setup["client"]
    business_id = setup["business"].id

    created = create_test_request(client, business_id)
    assert created.status_code == 201
    request_id = created.json()["id"]

    reviewed = client.patch(
        f"/api/v1/businesses/{business_id}/requests/{request_id}",
        json={"status": "in_review"},
    )
    assert reviewed.status_code == 200

    quoted = client.patch(
        f"/api/v1/businesses/{business_id}/requests/{request_id}",
        json={
            "status": "quoted",
            "quoted_amount": "1250.00",
            "quote_currency": "INR",
            "quote_notes": "Includes inspection and labour.",
        },
    )

    assert quoted.status_code == 200
    assert quoted.json()["status"] == "quoted"
    assert quoted.json()["quoted_amount"] == "1250.00"
    assert quoted.json()["quote_currency"] == "INR"
    assert quoted.json()["quote_notes"] == "Includes inspection and labour."


def test_business_cannot_quote_without_amount(setup):
    client = setup["client"]
    business_id = setup["business"].id

    created = create_test_request(client, business_id)
    assert created.status_code == 201
    request_id = created.json()["id"]

    reviewed = client.patch(
        f"/api/v1/businesses/{business_id}/requests/{request_id}",
        json={"status": "in_review"},
    )
    assert reviewed.status_code == 200

    response = client.patch(
        f"/api/v1/businesses/{business_id}/requests/{request_id}",
        json={"status": "quoted"},
    )

    assert response.status_code == 409


def test_linked_customer_can_accept_business_quotation(setup):
    client = setup["client"]
    business_id = setup["business"].id
    create_linked_customer(setup)

    created = client.post(
        f"/api/v1/customer/businesses/{business_id}/requests",
        json={
            "title": "Repair washing machine",
            "description": "Machine is not draining water.",
        },
    )
    assert created.status_code == 201
    request_id = created.json()["id"]
    assert created.json()["customer_id"] is not None

    reviewed = client.patch(
        f"/api/v1/businesses/{business_id}/requests/{request_id}",
        json={"status": "in_review"},
    )
    assert reviewed.status_code == 200

    quoted = client.patch(
        f"/api/v1/businesses/{business_id}/requests/{request_id}",
        json={
            "status": "quoted",
            "quoted_amount": "950.00",
            "quote_currency": "INR",
        },
    )
    assert quoted.status_code == 200

    customer_list = client.get("/api/v1/customer/requests")
    assert customer_list.status_code == 200
    assert len(customer_list.json()) == 1

    decision = client.post(
        f"/api/v1/customer/requests/{request_id}/decision",
        json={"status": "accepted"},
    )

    assert decision.status_code == 200
    assert decision.json()["status"] == "accepted"


def test_customer_cannot_decide_request_before_quotation(setup):
    client = setup["client"]
    business_id = setup["business"].id
    create_linked_customer(setup)

    created = client.post(
        f"/api/v1/customer/businesses/{business_id}/requests",
        json={
            "title": "Repair washing machine",
            "description": "Machine is not draining water.",
        },
    )
    assert created.status_code == 201

    response = client.post(
        f"/api/v1/customer/requests/{created.json()['id']}/decision",
        json={"status": "accepted"},
    )

    assert response.status_code == 409


def create_accepted_request(setup):
    customer = create_linked_customer(setup)
    response = create_test_request(
        setup["client"],
        setup["business"].id,
    )
    assert response.status_code == 201

    request = setup["db"].get(
        ServiceRequest,
        uuid.UUID(response.json()["id"]),
    )
    request.customer_id = customer.id
    request.status = "accepted"
    setup["db"].commit()
    return request


def test_business_can_propose_appointment_for_accepted_request(setup):
    request = create_accepted_request(setup)

    response = setup["client"].post(
        f"/api/v1/businesses/{setup['business'].id}/requests/"
        f"{request.id}/appointment",
        json={
            "proposed_start_at": "2030-06-15T10:00:00+05:30",
            "duration_minutes": 60,
            "business_notes": "Please arrive on time.",
        },
    )

    assert response.status_code == 201
    assert response.json()["status"] == "proposed"
    assert response.json()["service_request_id"] == str(request.id)


def test_business_cannot_propose_appointment_before_request_acceptance(setup):
    response = create_test_request(
        setup["client"],
        setup["business"].id,
    )
    assert response.status_code == 201

    request_id = response.json()["id"]
    response = setup["client"].post(
        f"/api/v1/businesses/{setup['business'].id}/requests/"
        f"{request_id}/appointment",
        json={"proposed_start_at": "2030-06-15T10:00:00+05:30"},
    )

    assert response.status_code == 409


def test_linked_customer_can_confirm_appointment(setup):
    request = create_accepted_request(setup)

    response = setup["client"].post(
        f"/api/v1/businesses/{setup['business'].id}/requests/"
        f"{request.id}/appointment",
        json={"proposed_start_at": "2030-06-15T10:00:00+05:30"},
    )
    assert response.status_code == 201
    appointment_id = response.json()["id"]

    response = setup["client"].post(
        f"/api/v1/customer/appointments/{appointment_id}/decision",
        json={"status": "confirmed"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "confirmed"
    assert response.json()["customer_responded_at"] is not None


def test_unlinked_user_cannot_access_customer_appointment(setup):
    request = create_accepted_request(setup)

    response = setup["client"].post(
        f"/api/v1/businesses/{setup['business'].id}/requests/"
        f"{request.id}/appointment",
        json={"proposed_start_at": "2030-06-15T10:00:00+05:30"},
    )
    assert response.status_code == 201
    appointment_id = response.json()["id"]

    setup["current_user"]["user"] = setup["outsider"]

    response = setup["client"].post(
        f"/api/v1/customer/appointments/{appointment_id}/decision",
        json={"status": "confirmed"},
    )

    assert response.status_code == 404


def test_customer_can_decline_appointment(setup):
    request = create_accepted_request(setup)

    response = setup["client"].post(
        f"/api/v1/businesses/{setup['business'].id}/requests/"
        f"{request.id}/appointment",
        json={"proposed_start_at": "2030-06-15T10:00:00+05:30"},
    )
    assert response.status_code == 201
    appointment_id = response.json()["id"]

    response = setup["client"].post(
        f"/api/v1/customer/appointments/{appointment_id}/decision",
        json={"status": "declined"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "declined"


def test_business_can_list_its_appointments(setup):
    request = create_accepted_request(setup)

    created = setup["client"].post(
        f"/api/v1/businesses/{setup['business'].id}/requests/"
        f"{request.id}/appointment",
        json={"proposed_start_at": "2030-06-15T10:00:00+05:30"},
    )
    assert created.status_code == 201

    response = setup["client"].get(
        f"/api/v1/businesses/{setup['business'].id}/appointments"
    )

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["id"] == created.json()["id"]


def test_staff_cannot_manage_business_appointments(setup):
    setup["current_user"]["user"] = setup["staff"]

    response = setup["client"].get(
        f"/api/v1/businesses/{setup['business'].id}/appointments"
    )

    assert response.status_code == 403


def test_business_can_cancel_proposed_appointment(setup):
    request = create_accepted_request(setup)
    created = setup["client"].post(
        f"/api/v1/businesses/{setup['business'].id}/requests/"
        f"{request.id}/appointment",
        json={"proposed_start_at": "2030-06-15T10:00:00+05:30"},
    )
    assert created.status_code == 201

    response = setup["client"].post(
        f"/api/v1/businesses/{setup['business'].id}/appointments/"
        f"{created.json()['id']}/cancel"
    )

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"


def test_business_reschedule_requires_customer_reconfirmation(setup):
    request = create_accepted_request(setup)
    created = setup["client"].post(
        f"/api/v1/businesses/{setup['business'].id}/requests/"
        f"{request.id}/appointment",
        json={"proposed_start_at": "2030-06-15T10:00:00+05:30"},
    )
    assert created.status_code == 201
    appointment_id = created.json()["id"]

    confirmed = setup["client"].post(
        f"/api/v1/customer/appointments/{appointment_id}/decision",
        json={"status": "confirmed"},
    )
    assert confirmed.status_code == 200

    response = setup["client"].patch(
        f"/api/v1/businesses/{setup['business'].id}/appointments/"
        f"{appointment_id}",
        json={
            "proposed_start_at": "2030-06-16T11:00:00+05:30",
            "duration_minutes": 90,
            "business_notes": "Updated appointment time.",
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "proposed"
    assert response.json()["duration_minutes"] == 90
    assert response.json()["customer_responded_at"] is None

    reconfirmed = setup["client"].post(
        f"/api/v1/customer/appointments/{appointment_id}/decision",
        json={"status": "confirmed"},
    )

    assert reconfirmed.status_code == 200
    assert reconfirmed.json()["status"] == "confirmed"


def test_staff_cannot_cancel_or_reschedule_appointment(setup):
    request = create_accepted_request(setup)
    created = setup["client"].post(
        f"/api/v1/businesses/{setup['business'].id}/requests/"
        f"{request.id}/appointment",
        json={"proposed_start_at": "2030-06-15T10:00:00+05:30"},
    )
    assert created.status_code == 201
    appointment_id = created.json()["id"]

    setup["current_user"]["user"] = setup["staff"]

    cancelled = setup["client"].post(
        f"/api/v1/businesses/{setup['business'].id}/appointments/"
        f"{appointment_id}/cancel"
    )
    assert cancelled.status_code == 403

    rescheduled = setup["client"].patch(
        f"/api/v1/businesses/{setup['business'].id}/appointments/"
        f"{appointment_id}",
        json={"proposed_start_at": "2030-06-16T11:00:00+05:30"},
    )
    assert rescheduled.status_code == 403


def test_declined_appointment_cannot_be_rescheduled(setup):
    request = create_accepted_request(setup)
    created = setup["client"].post(
        f"/api/v1/businesses/{setup['business'].id}/requests/"
        f"{request.id}/appointment",
        json={"proposed_start_at": "2030-06-15T10:00:00+05:30"},
    )
    assert created.status_code == 201
    appointment_id = created.json()["id"]

    declined = setup["client"].post(
        f"/api/v1/customer/appointments/{appointment_id}/decision",
        json={"status": "declined"},
    )
    assert declined.status_code == 200

    response = setup["client"].patch(
        f"/api/v1/businesses/{setup['business'].id}/appointments/"
        f"{appointment_id}",
        json={"proposed_start_at": "2030-06-16T11:00:00+05:30"},
    )

    assert response.status_code == 409


def test_customer_cannot_confirm_overlapping_appointment(setup):
    client = setup["client"]
    business_id = setup["business"].id

    first_request = create_accepted_request(setup)
    second_response = create_test_request(client, business_id)
    assert second_response.status_code == 201

    second_request = setup["db"].get(
        ServiceRequest,
        uuid.UUID(second_response.json()["id"]),
    )
    second_request.customer_id = first_request.customer_id
    second_request.status = "accepted"
    setup["db"].commit()

    first = client.post(
        f"/api/v1/businesses/{business_id}/requests/"
        f"{first_request.id}/appointment",
        json={"proposed_start_at": "2030-06-15T10:00:00+05:30"},
    )
    second = client.post(
        f"/api/v1/businesses/{business_id}/requests/"
        f"{second_request.id}/appointment",
        json={"proposed_start_at": "2030-06-15T10:30:00+05:30"},
    )

    assert first.status_code == 201
    assert second.status_code == 201

    first_confirmation = client.post(
        f"/api/v1/customer/appointments/{first.json()['id']}/decision",
        json={"status": "confirmed"},
    )
    assert first_confirmation.status_code == 200

    second_confirmation = client.post(
        f"/api/v1/customer/appointments/{second.json()['id']}/decision",
        json={"status": "confirmed"},
    )
    assert second_confirmation.status_code == 409


def test_customer_cannot_decide_appointment_after_request_cancelled(setup):
    request = create_accepted_request(setup)

    created = setup["client"].post(
        f"/api/v1/businesses/{setup['business'].id}/requests/"
        f"{request.id}/appointment",
        json={"proposed_start_at": "2030-06-15T10:00:00+05:30"},
    )
    assert created.status_code == 201

    request.status = "cancelled"
    setup["db"].commit()

    response = setup["client"].post(
        f"/api/v1/customer/appointments/{created.json()['id']}/decision",
        json={"status": "confirmed"},
    )

    assert response.status_code == 409

def _create_quoted_linked_request(setup):
    client = setup["client"]
    business_id = setup["business"].id

    create_linked_customer(setup)

    created = client.post(
        f"/api/v1/customer/businesses/{business_id}/requests",
        json={
            "title": "Repair washing machine",
            "description": "Machine is not draining water.",
        },
    )
    assert created.status_code == 201
    request_id = created.json()["id"]

    reviewed = client.patch(
        f"/api/v1/businesses/{business_id}/requests/{request_id}",
        json={"status": "in_review"},
    )
    assert reviewed.status_code == 200

    quoted = client.patch(
        f"/api/v1/businesses/{business_id}/requests/{request_id}",
        json={
            "status": "quoted",
            "quoted_amount": "1250.00",
            "quote_currency": "INR",
            "quote_notes": "Includes inspection and labour.",
        },
    )
    assert quoted.status_code == 200

    return request_id


def test_owner_can_create_and_list_quotation_followup_draft(setup):
    business_id = setup["business"].id
    request_id = _create_quoted_linked_request(setup)

    created = setup["client"].post(
        f"/api/v1/businesses/{business_id}/requests/{request_id}/followups"
    )

    assert created.status_code == 201
    body = created.json()
    assert body["status"] == "draft"
    assert body["recipient_email"] == setup["owner"].email
    assert body["subject"] == "Following up on your quotation"
    assert "1250.00" in body["html_body"]

    listed = setup["client"].get(
        f"/api/v1/businesses/{business_id}/requests/{request_id}/followups"
    )
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["id"] == body["id"]


def test_followup_draft_requires_linked_verified_customer(setup):
    business_id = setup["business"].id
    created = create_test_request(setup["client"], business_id)
    request_id = created.json()["id"]

    setup["client"].patch(
        f"/api/v1/businesses/{business_id}/requests/{request_id}",
        json={"status": "in_review"},
    )
    setup["client"].patch(
        f"/api/v1/businesses/{business_id}/requests/{request_id}",
        json={
            "status": "quoted",
            "quoted_amount": "500.00",
            "quote_currency": "INR",
        },
    )

    response = setup["client"].post(
        f"/api/v1/businesses/{business_id}/requests/{request_id}/followups"
    )
    assert response.status_code == 409


def test_only_owner_can_send_quotation_followup(setup):
    business_id = setup["business"].id
    request_id = _create_quoted_linked_request(setup)

    draft = setup["client"].post(
        f"/api/v1/businesses/{business_id}/requests/{request_id}/followups"
    )
    assert draft.status_code == 201

    setup["current_user"]["user"] = setup["manager"]
    response = setup["client"].post(
        f"/api/v1/businesses/{business_id}/requests/{request_id}"
        f"/followups/{draft.json()['id']}/send"
    )

    assert response.status_code == 403


def test_owner_can_send_followup_only_once(setup, monkeypatch):
    business_id = setup["business"].id
    request_id = _create_quoted_linked_request(setup)

    draft = setup["client"].post(
        f"/api/v1/businesses/{business_id}/requests/{request_id}/followups"
    )
    assert draft.status_code == 201
    followup_id = draft.json()["id"]

    calls = []

    def fake_send_email(to, subject, html):
        calls.append((to, subject, html))
        return {"id": "resend-test-message"}

    monkeypatch.setattr(
        "backend.app.api.service_requests.send_email",
        fake_send_email,
    )

    sent = setup["client"].post(
        f"/api/v1/businesses/{business_id}/requests/{request_id}"
        f"/followups/{followup_id}/send"
    )

    assert sent.status_code == 200
    assert sent.json()["status"] == "sent"
    assert sent.json()["provider_message_id"] == "resend-test-message"
    assert sent.json()["approved_by"] == str(setup["owner"].id)
    assert len(calls) == 1

    duplicate = setup["client"].post(
        f"/api/v1/businesses/{business_id}/requests/{request_id}"
        f"/followups/{followup_id}/send"
    )
    assert duplicate.status_code == 409
    assert len(calls) == 1


def test_failed_followup_email_is_recorded(setup, monkeypatch):
    business_id = setup["business"].id
    request_id = _create_quoted_linked_request(setup)

    draft = setup["client"].post(
        f"/api/v1/businesses/{business_id}/requests/{request_id}/followups"
    )
    assert draft.status_code == 201
    followup_id = draft.json()["id"]

    from backend.app.services.email_service import EmailDeliveryError

    def fake_send_email(to, subject, html):
        raise EmailDeliveryError("Simulated delivery failure")

    monkeypatch.setattr(
        "backend.app.api.service_requests.send_email",
        fake_send_email,
    )

    response = setup["client"].post(
        f"/api/v1/businesses/{business_id}/requests/{request_id}"
        f"/followups/{followup_id}/send"
    )

    assert response.status_code == 502

    history = setup["client"].get(
        f"/api/v1/businesses/{business_id}/requests/{request_id}/followups"
    )
    assert history.status_code == 200
    assert history.json()[0]["status"] == "failed"
    assert history.json()[0]["error_message"] == "Email delivery failed."
