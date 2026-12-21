import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core.business_permissions import require_business_permission
from backend.app.db.session import get_db
from backend.app.models.appointment import Appointment
from backend.app.models.service_request import ServiceRequest


router = APIRouter(
    prefix="/api/v1/businesses/{business_id}/analytics",
    tags=["Business Analytics"],
)


@router.get("")
def business_analytics(
    business_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("view_business")),
):
    request_rows = db.execute(
        select(ServiceRequest.status, func.count(ServiceRequest.id))
        .where(ServiceRequest.business_id == business_id)
        .group_by(ServiceRequest.status)
    ).all()
    request_counts = {str(status): int(count) for status, count in request_rows}

    appointment_rows = db.execute(
        select(Appointment.status, func.count(Appointment.id))
        .join(ServiceRequest, Appointment.service_request_id == ServiceRequest.id)
        .where(ServiceRequest.business_id == business_id)
        .group_by(Appointment.status)
    ).all()
    appointment_counts = {str(status): int(count) for status, count in appointment_rows}

    quoted_value_inr = db.scalar(
        select(func.coalesce(func.sum(ServiceRequest.quoted_amount), 0))
        .where(
            ServiceRequest.business_id == business_id,
            ServiceRequest.quote_currency == "INR",
            ServiceRequest.quoted_amount.is_not(None),
        )
    )
    completed_quoted_value_inr = db.scalar(
        select(func.coalesce(func.sum(ServiceRequest.quoted_amount), 0))
        .where(
            ServiceRequest.business_id == business_id,
            ServiceRequest.status == "completed",
            ServiceRequest.quote_currency == "INR",
            ServiceRequest.quoted_amount.is_not(None),
        )
    )

    # Build six calendar months from actual request creation timestamps.
    now = datetime.now(timezone.utc)
    month_keys = []
    year, month = now.year, now.month
    for _ in range(6):
        month_keys.append((year, month))
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    month_keys.reverse()

    created_rows = db.execute(
        select(ServiceRequest.created_at)
        .where(ServiceRequest.business_id == business_id)
    ).scalars().all()

    monthly_counts = {key: 0 for key in month_keys}
    for created_at in created_rows:
        if created_at is not None:
            key = (created_at.year, created_at.month)
            if key in monthly_counts:
                monthly_counts[key] += 1

    monthly_requests = [
        {
            "month": datetime(y, m, 1).strftime("%b %Y"),
            "count": monthly_counts[(y, m)],
        }
        for y, m in month_keys
    ]

    accepted = request_counts.get("accepted", 0)
    declined = request_counts.get("declined", 0)
    quote_decisions = accepted + declined
    quote_acceptance_rate = (
        round(accepted * 100 / quote_decisions, 1)
        if quote_decisions else None
    )

    confirmed = appointment_counts.get("confirmed", 0)
    appointment_declined = appointment_counts.get("declined", 0)
    appointment_decisions = confirmed + appointment_declined
    appointment_confirmation_rate = (
        round(confirmed * 100 / appointment_decisions, 1)
        if appointment_decisions else None
    )

    return {
        "business_id": str(business_id),
        "requests": request_counts,
        "appointments": appointment_counts,
        "quoted_value_inr": float(quoted_value_inr or 0),
        "completed_quoted_value_inr": float(completed_quoted_value_inr or 0),
        "monthly_requests": monthly_requests,
        "quote_acceptance_rate_percent": quote_acceptance_rate,
        "quote_acceptance_decisions": quote_decisions,
        "appointment_confirmation_rate_percent": appointment_confirmation_rate,
        "appointment_confirmation_decisions": appointment_decisions,
    }
