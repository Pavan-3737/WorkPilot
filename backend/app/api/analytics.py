import uuid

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

    return {
        "business_id": str(business_id),
        "requests": request_counts,
        "appointments": appointment_counts,
        "quoted_value_inr": float(quoted_value_inr or 0),
        "completed_quoted_value_inr": float(completed_quoted_value_inr or 0),
    }
