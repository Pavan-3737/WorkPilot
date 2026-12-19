import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.business_permissions import require_business_permission
from backend.app.core.dependencies import get_current_user
from backend.app.db.session import get_db
from backend.app.models.appointment import Appointment
from backend.app.models.business import Business
from backend.app.models.customer import Customer
from backend.app.models.service_request import ServiceRequest
from backend.app.schemas.appointment import (
    AppointmentCreate,
    AppointmentDecision,
    AppointmentResponse,
)


business_router = APIRouter(
    prefix="/api/v1/businesses/{business_id}/requests/{request_id}/appointment",
    tags=["Business Appointments"],
)

customer_router = APIRouter(tags=["Customer Appointments"])


@business_router.post(
    "",
    response_model=AppointmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def propose_appointment(
    business_id: uuid.UUID,
    request_id: uuid.UUID,
    data: AppointmentCreate,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("manage_requests")),
):
    request = db.scalar(
        select(ServiceRequest).where(
            ServiceRequest.id == request_id,
            ServiceRequest.business_id == business_id,
        )
    )

    if request is None:
        raise HTTPException(status_code=404, detail="Service request not found.")

    if request.status != "accepted":
        raise HTTPException(
            status_code=409,
            detail="An appointment can only be proposed for an accepted request.",
        )

    existing = db.scalar(
        select(Appointment).where(
            Appointment.service_request_id == request_id
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail="An appointment already exists for this service request.",
        )

    appointment = Appointment(
        service_request_id=request_id,
        proposed_start_at=data.proposed_start_at,
        duration_minutes=data.duration_minutes,
        business_notes=data.business_notes,
        proposed_by_user_id=membership.user_id,
        status="proposed",
    )

    db.add(appointment)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="An appointment already exists for this service request.",
        ) from exc

    db.refresh(appointment)
    return appointment


@customer_router.get(
    "/api/v1/customer/appointments",
    response_model=list[AppointmentResponse],
)
def customer_list_appointments(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    statement = (
        select(Appointment)
        .join(
            ServiceRequest,
            Appointment.service_request_id == ServiceRequest.id,
        )
        .join(Customer, ServiceRequest.customer_id == Customer.id)
        .join(Business, ServiceRequest.business_id == Business.id)
        .where(
            Customer.user_id == current_user.id,
            Customer.is_active.is_(True),
            Business.is_active.is_(True),
        )
        .order_by(Appointment.created_at.desc())
    )
    return list(db.scalars(statement).all())


@customer_router.post(
    "/api/v1/customer/appointments/{appointment_id}/decision",
    response_model=AppointmentResponse,
)
def customer_decide_appointment(
    appointment_id: uuid.UUID,
    decision: AppointmentDecision,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    statement = (
        select(Appointment)
        .join(
            ServiceRequest,
            Appointment.service_request_id == ServiceRequest.id,
        )
        .join(Customer, ServiceRequest.customer_id == Customer.id)
        .join(Business, ServiceRequest.business_id == Business.id)
        .where(
            Appointment.id == appointment_id,
            Customer.user_id == current_user.id,
            Customer.is_active.is_(True),
            Business.is_active.is_(True),
        )
    )
    appointment = db.scalar(statement)

    if appointment is None:
        raise HTTPException(status_code=404, detail="Appointment not found.")

    if appointment.status != "proposed":
        raise HTTPException(
            status_code=409,
            detail="Only a proposed appointment can be confirmed or declined.",
        )

    appointment.status = decision.status
    appointment.customer_responded_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(appointment)
    return appointment
