import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, text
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
    AppointmentReschedule,
)


business_router = APIRouter(
    prefix="/api/v1/businesses/{business_id}/appointments",
    tags=["Business Appointments"],
)

request_appointment_router = APIRouter(
    prefix="/api/v1/businesses/{business_id}/requests/{request_id}/appointment",
    tags=["Business Appointments"],
)

customer_router = APIRouter(tags=["Customer Appointments"])


@request_appointment_router.post(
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


@business_router.get(
    "",
    response_model=list[AppointmentResponse],
)
def business_list_appointments(
    business_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("manage_requests")),
):
    statement = (
        select(Appointment)
        .join(
            ServiceRequest,
            Appointment.service_request_id == ServiceRequest.id,
        )
        .where(ServiceRequest.business_id == business_id)
        .order_by(Appointment.created_at.desc())
    )
    return list(db.scalars(statement).all())




@business_router.post(
    "/{appointment_id}/cancel",
    response_model=AppointmentResponse,
)
def business_cancel_appointment(
    business_id: uuid.UUID,
    appointment_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("manage_requests")),
):
    appointment = db.scalar(
        select(Appointment)
        .join(ServiceRequest, Appointment.service_request_id == ServiceRequest.id)
        .where(
            Appointment.id == appointment_id,
            ServiceRequest.business_id == business_id,
        )
    )

    if appointment is None:
        raise HTTPException(status_code=404, detail="Appointment not found.")

    if appointment.status not in ("proposed", "confirmed"):
        raise HTTPException(
            status_code=409,
            detail="Only proposed or confirmed appointments can be cancelled.",
        )

    appointment.status = "cancelled"
    appointment.customer_responded_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(appointment)
    return appointment


@business_router.patch(
    "/{appointment_id}",
    response_model=AppointmentResponse,
)
def business_reschedule_appointment(
    business_id: uuid.UUID,
    appointment_id: uuid.UUID,
    data: AppointmentReschedule,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("manage_requests")),
):
    statement = (
        select(Appointment)
        .join(ServiceRequest, Appointment.service_request_id == ServiceRequest.id)
        .where(
            Appointment.id == appointment_id,
            ServiceRequest.business_id == business_id,
        )
    )
    appointment = db.scalar(statement)

    if appointment is None:
        raise HTTPException(status_code=404, detail="Appointment not found.")

    if appointment.status not in ("proposed", "confirmed"):
        raise HTTPException(
            status_code=409,
            detail="Only proposed or confirmed appointments can be rescheduled.",
        )

    request = db.get(ServiceRequest, appointment.service_request_id)
    if request is None or request.status != "accepted":
        raise HTTPException(
            status_code=409,
            detail="The service request must remain accepted to reschedule.",
        )

    appointment.proposed_start_at = data.proposed_start_at
    appointment.duration_minutes = data.duration_minutes
    appointment.business_notes = data.business_notes
    appointment.proposed_by_user_id = membership.user_id
    appointment.status = "proposed"
    appointment.customer_responded_at = None

    db.commit()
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

    request = db.get(ServiceRequest, appointment.service_request_id)
    if request is None or request.status != "accepted":
        raise HTTPException(
            status_code=409,
            detail="The service request must remain accepted to decide the appointment.",
        )

    if appointment.status != "proposed":
        raise HTTPException(
            status_code=409,
            detail="Only a proposed appointment can be confirmed or declined.",
        )

    if decision.status == "confirmed":
        if db.get_bind().dialect.name == "postgresql":
            db.execute(
                text(
                    "SELECT pg_advisory_xact_lock("
                    "hashtextextended(:business_id, 0))"
                ),
                {"business_id": str(request.business_id)},
            )

        db.refresh(appointment)
        db.refresh(request)

        if request.status != "accepted":
            raise HTTPException(
                status_code=409,
                detail="The service request must remain accepted to decide the appointment.",
            )

        if appointment.status != "proposed":
            raise HTTPException(
                status_code=409,
                detail="Only a proposed appointment can be confirmed or declined.",
            )

        other_appointments = db.scalars(
            select(Appointment)
            .join(ServiceRequest, Appointment.service_request_id == ServiceRequest.id)
            .where(
                ServiceRequest.business_id == request.business_id,
                Appointment.status == "confirmed",
                Appointment.id != appointment.id,
            )
        ).all()

        proposed_start = appointment.proposed_start_at
        if proposed_start.tzinfo is None:
            proposed_start = proposed_start.replace(tzinfo=timezone.utc)
        proposed_start = proposed_start.astimezone(timezone.utc)
        proposed_end = proposed_start + timedelta(minutes=appointment.duration_minutes)

        for other in other_appointments:
            other_start = other.proposed_start_at
            if other_start.tzinfo is None:
                other_start = other_start.replace(tzinfo=timezone.utc)
            other_start = other_start.astimezone(timezone.utc)
            other_end = other_start + timedelta(minutes=other.duration_minutes)

            if proposed_start < other_end and other_start < proposed_end:
                raise HTTPException(
                    status_code=409,
                    detail="This time overlaps another confirmed appointment.",
                )
    appointment.status = decision.status
    appointment.customer_responded_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(appointment)
    return appointment


@customer_router.post(
    "/api/v1/customer/appointments/{appointment_id}/cancel",
    response_model=AppointmentResponse,
)
def customer_cancel_appointment(
    appointment_id: uuid.UUID,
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

    request = db.get(ServiceRequest, appointment.service_request_id)
    if request is None or request.status != "accepted":
        raise HTTPException(
            status_code=409,
            detail="The service request must remain accepted to cancel the appointment.",
        )

    if appointment.status not in ("proposed", "confirmed"):
        raise HTTPException(
            status_code=409,
            detail="Only proposed or confirmed appointments can be cancelled.",
        )

    appointment.status = "cancelled"
    appointment.customer_responded_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(appointment)
    return appointment
