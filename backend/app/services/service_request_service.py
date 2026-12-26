import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.models.customer import Customer
from backend.app.models.service import Service
from backend.app.models.service_request import ServiceRequest
from backend.app.models.quotation_followup_schedule import QuotationFollowupSchedule
from backend.app.schemas.service_request import (
    ServiceRequestCreate,
    ServiceRequestUpdate,
)


class ServiceRequestNotFound(Exception):
    pass


class InvalidRequestReference(Exception):
    pass


class InvalidRequestStatusTransition(Exception):
    pass


ALLOWED_STATUS_TRANSITIONS = {
    "pending": {"in_review", "cancelled"},
    "in_review": {"quoted", "declined", "cancelled"},
    "quoted": {"accepted", "declined", "cancelled"},
    "accepted": {"completed", "cancelled"},
    "declined": set(),
    "completed": set(),
    "cancelled": set(),
}


def validate_request_references(
    db: Session,
    business_id: uuid.UUID,
    customer_id: uuid.UUID | None,
    service_id: uuid.UUID | None,
) -> None:
    if customer_id is not None:
        customer = db.scalar(
            select(Customer).where(
                Customer.id == customer_id,
                Customer.business_id == business_id,
                Customer.is_active.is_(True),
            )
        )

        if customer is None:
            raise InvalidRequestReference(
                "Customer does not exist, is inactive, or belongs to another business."
            )

    if service_id is not None:
        service = db.scalar(
            select(Service).where(
                Service.id == service_id,
                Service.business_id == business_id,
                Service.is_active.is_(True),
            )
        )

        if service is None:
            raise InvalidRequestReference(
                "Service does not exist, is inactive, or belongs to another business."
            )


def create_service_request(
    db: Session,
    business_id: uuid.UUID,
    request_data: ServiceRequestCreate,
) -> ServiceRequest:
    data = request_data.model_dump()

    validate_request_references(
        db,
        business_id,
        data["customer_id"],
        data["service_id"],
    )

    service_request = ServiceRequest(
        business_id=business_id,
        **data,
    )

    db.add(service_request)
    db.commit()
    db.refresh(service_request)

    return service_request


def get_business_service_requests(
    db: Session,
    business_id: uuid.UUID,
) -> list[ServiceRequest]:
    statement = (
        select(ServiceRequest)
        .where(ServiceRequest.business_id == business_id)
        .order_by(ServiceRequest.created_at.desc())
    )

    return list(db.scalars(statement).all())


def get_service_request(
    db: Session,
    business_id: uuid.UUID,
    request_id: uuid.UUID,
) -> ServiceRequest:
    statement = select(ServiceRequest).where(
        ServiceRequest.id == request_id,
        ServiceRequest.business_id == business_id,
    )

    service_request = db.scalar(statement)

    if service_request is None:
        raise ServiceRequestNotFound

    return service_request


def update_service_request(
    db: Session,
    business_id: uuid.UUID,
    request_id: uuid.UUID,
    request_data: ServiceRequestUpdate,
) -> ServiceRequest:
    service_request = get_service_request(
        db,
        business_id,
        request_id,
    )

    update_data = request_data.model_dump(exclude_unset=True)

    customer_id = update_data.get(
        "customer_id",
        service_request.customer_id,
    )
    service_id = update_data.get(
        "service_id",
        service_request.service_id,
    )

    validate_request_references(
        db,
        business_id,
        customer_id,
        service_id,
    )

    new_status = update_data.get("status")
    quote_fields = {"quoted_amount", "quote_currency", "quote_notes"}

    if quote_fields.intersection(update_data):
        if new_status != "quoted":
            raise InvalidRequestStatusTransition(
                "Quote details can only be supplied when issuing a quotation."
            )
        if update_data.get("quoted_amount") is None:
            raise InvalidRequestStatusTransition(
                "A quotation amount is required."
            )

    if new_status == "quoted" and "quoted_amount" not in update_data:
        raise InvalidRequestStatusTransition(
            "A quotation amount is required before issuing a quotation."
        )

    if new_status is not None and new_status != service_request.status:
        allowed = ALLOWED_STATUS_TRANSITIONS[service_request.status]

        if new_status not in allowed:
            raise InvalidRequestStatusTransition(
                f"Cannot change request status from "
                f"'{service_request.status}' to '{new_status}'."
            )

    is_new_quote = new_status == "quoted" and service_request.status != "quoted"

    for field, value in update_data.items():
        setattr(service_request, field, value)

    if is_new_quote:
        quoted_at = datetime.now(timezone.utc)
        service_request.quoted_at = quoted_at
        db.add(
            QuotationFollowupSchedule(
                business_id=business_id,
                service_request_id=service_request.id,
                due_at=quoted_at + timedelta(hours=24),
                status="scheduled",
            )
        )

    db.commit()
    db.refresh(service_request)

    return service_request



def create_fetch_service_request(
    db: Session,
    business_id: uuid.UUID,
    request_data: ServiceRequestCreate,
    external_reference: str,
    requester_email: str | None = None,
) -> ServiceRequest:
    existing = db.scalar(
        select(ServiceRequest).where(
            ServiceRequest.business_id == business_id,
            ServiceRequest.external_reference == external_reference,
        )
    )
    if existing is not None:
        return existing

    data = request_data.model_dump()
    validate_request_references(
        db,
        business_id,
        data["customer_id"],
        data["service_id"],
    )

    service_request = ServiceRequest(
        business_id=business_id,
        external_reference=external_reference,
        requester_email=(requester_email or "").strip().lower() or None,
        **data,
    )
    db.add(service_request)

    try:
        db.commit()
        db.refresh(service_request)
        return service_request
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(ServiceRequest).where(
                ServiceRequest.business_id == business_id,
                ServiceRequest.external_reference == external_reference,
            )
        )
        if existing is not None:
            return existing
        raise
