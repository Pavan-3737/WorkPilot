import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.db.session import Base
from backend.app.models.business import Business
from backend.app.models.customer import Customer
from backend.app.models.quotation_followup import QuotationFollowup
from backend.app.models.quotation_followup_schedule import QuotationFollowupSchedule
from backend.app.models.service_request import ServiceRequest
from backend.app.models.user import User
from backend.app.workers.quotation_followup_scheduler import process_due_followups


@pytest.fixture
def scheduler_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()

    business = Business(
        id=uuid.uuid4(),
        name="Scheduler Test",
        slug="scheduler-test",
        business_type="Home repair",
        is_active=True,
    )
    user = User(
        id=uuid.uuid4(),
        full_name="Verified Customer",
        email="verified@example.com",
        password_hash="test-hash",
        is_active=True,
        is_verified=True,
    )
    db.add_all([business, user])
    db.flush()

    customer = Customer(
        id=uuid.uuid4(),
        business_id=business.id,
        user_id=user.id,
        full_name="Verified Customer",
        email="untrusted-free-text@example.com",
        is_active=True,
    )
    db.add(customer)
    db.flush()

    request = ServiceRequest(
        id=uuid.uuid4(),
        business_id=business.id,
        customer_id=customer.id,
        title="Washing machine repair",
        description="Not draining",
        status="quoted",
        quoted_amount=Decimal("500.00"),
        quote_currency="INR",
        quote_notes="Please confirm if you would like to proceed.",
        quoted_at=datetime.now(timezone.utc) - timedelta(hours=25),
    )
    db.add(request)
    db.flush()

    now = datetime.now(timezone.utc)
    schedule = QuotationFollowupSchedule(
        id=uuid.uuid4(),
        business_id=business.id,
        service_request_id=request.id,
        due_at=now - timedelta(hours=1),
        status="scheduled",
    )
    db.add(schedule)
    db.commit()

    yield {
        "db": db,
        "business": business,
        "user": user,
        "customer": customer,
        "request": request,
        "schedule": schedule,
        "now": now,
    }

    db.close()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def test_due_schedule_creates_draft_without_sending(scheduler_db):
    data = scheduler_db
    result = process_due_followups(data["db"], now=data["now"])

    draft = data["db"].scalar(select(QuotationFollowup))

    assert result == {
        "processed": 1,
        "created": 1,
        "cancelled": 0,
        "existing": 0,
    }
    assert draft is not None
    assert draft.status == "draft"
    assert draft.recipient_email == "verified@example.com"
    assert "untrusted-free-text@example.com" not in draft.html_body
    assert data["schedule"].status == "completed"
    assert data["schedule"].processed_at is not None


def test_inactive_quotation_is_cancelled(scheduler_db):
    data = scheduler_db
    data["request"].status = "accepted"
    data["db"].commit()

    result = process_due_followups(data["db"], now=data["now"])

    assert result["cancelled"] == 1
    assert data["schedule"].status == "cancelled"
    assert data["db"].scalar(select(QuotationFollowup)) is None


def test_existing_manual_draft_prevents_duplicate(scheduler_db):
    data = scheduler_db
    data["db"].add(
        QuotationFollowup(
            business_id=data["business"].id,
            service_request_id=data["request"].id,
            recipient_email="verified@example.com",
            subject="Existing manual draft",
            html_body="<p>Existing</p>",
            status="draft",
        )
    )
    data["db"].commit()

    result = process_due_followups(data["db"], now=data["now"])

    assert result["existing"] == 1
    assert data["schedule"].status == "completed"
    assert len(data["db"].scalars(select(QuotationFollowup)).all()) == 1


def test_unverified_customer_is_cancelled(scheduler_db):
    data = scheduler_db
    data["user"].is_verified = False
    data["db"].commit()

    result = process_due_followups(data["db"], now=data["now"])

    assert result["cancelled"] == 1
    assert data["schedule"].status == "cancelled"
    assert data["db"].scalar(select(QuotationFollowup)) is None
