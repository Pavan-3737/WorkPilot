import uuid
import html
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.core.business_permissions import require_business_permission
from backend.app.core.dependencies import get_current_user
from backend.app.db.session import get_db
from backend.app.models.business import Business
from backend.app.models.customer import Customer
from backend.app.models.service_request import ServiceRequest
from backend.app.models.user import User
from backend.app.models.quotation_followup import QuotationFollowup
from backend.app.schemas.quotation_followup import QuotationFollowupResponse
from backend.app.schemas.service_request import (
    CustomerRequestDecision,
    ServiceRequestCreate,
    ServiceRequestResponse,
    ServiceRequestUpdate,
)
from backend.app.services.email_service import EmailDeliveryError, send_email
from backend.app.services.quotation_followup_service import (
    build_quotation_followup_draft,
)
from backend.app.services.service_request_service import (
    InvalidRequestReference,
    InvalidRequestStatusTransition,
    ServiceRequestNotFound,
    create_service_request,
    get_business_service_requests,
    get_service_request,
    update_service_request,
)


router = APIRouter(
    prefix="/api/v1/businesses/{business_id}/requests",
    tags=["Business Service Requests"],
)


customer_router = APIRouter(tags=["Customer Service Requests"])

@router.get("/", response_model=list[ServiceRequestResponse])
def list_requests(
    business_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("view_business")),
):
    return get_business_service_requests(db, business_id)


@router.post(
    "/",
    response_model=ServiceRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_request(
    business_id: uuid.UUID,
    request_data: ServiceRequestCreate,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("manage_requests")),
):
    try:
        return create_service_request(db, business_id, request_data)
    except InvalidRequestReference as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.get("/{request_id}", response_model=ServiceRequestResponse)
def retrieve_request(
    business_id: uuid.UUID,
    request_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("view_business")),
):
    try:
        return get_service_request(db, business_id, request_id)
    except ServiceRequestNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Service request not found.",
        ) from exc


@router.patch("/{request_id}", response_model=ServiceRequestResponse)
def update_request(
    business_id: uuid.UUID,
    request_id: uuid.UUID,
    request_data: ServiceRequestUpdate,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("manage_requests")),
):
    try:
        return update_service_request(
            db,
            business_id,
            request_id,
            request_data,
        )
    except ServiceRequestNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Service request not found.",
        ) from exc
    except InvalidRequestReference as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except InvalidRequestStatusTransition as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

def get_linked_customer_or_404(db, business_id, user_id):
    business = db.get(Business, business_id)
    if business is None or not business.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business not found or unavailable.",
        )

    customer = db.scalar(
        select(Customer).where(
            Customer.business_id == business_id,
            Customer.user_id == user_id,
            Customer.is_active.is_(True),
        )
    )
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is not linked to an active customer record for this business.",
        )
    return customer


@customer_router.post(
    "/api/v1/customer/businesses/{business_id}/requests",
    response_model=ServiceRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
def customer_create_request(
    business_id: uuid.UUID,
    request_data: ServiceRequestCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    customer = get_linked_customer_or_404(
        db, business_id, current_user.id
    )
    data = request_data.model_dump()
    data["customer_id"] = customer.id

    try:
        return create_service_request(
            db,
            business_id,
            ServiceRequestCreate(**data),
        )
    except InvalidRequestReference as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@customer_router.get(
    "/api/v1/customer/requests",
    response_model=list[ServiceRequestResponse],
)
def customer_list_requests(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    statement = (
        select(ServiceRequest)
        .join(Customer, ServiceRequest.customer_id == Customer.id)
        .join(Business, ServiceRequest.business_id == Business.id)
        .where(
            Customer.user_id == current_user.id,
            Customer.is_active.is_(True),
            Business.is_active.is_(True),
        )
        .order_by(ServiceRequest.created_at.desc())
    )
    return list(db.scalars(statement).all())


@customer_router.get(
    "/api/v1/customer/requests/{request_id}",
    response_model=ServiceRequestResponse,
)
def customer_get_request(
    request_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    statement = (
        select(ServiceRequest)
        .join(Customer, ServiceRequest.customer_id == Customer.id)
        .join(Business, ServiceRequest.business_id == Business.id)
        .where(
            ServiceRequest.id == request_id,
            Customer.user_id == current_user.id,
            Customer.is_active.is_(True),
            Business.is_active.is_(True),
        )
    )
    request = db.scalar(statement)
    if request is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Service request not found.",
        )
    return request


@customer_router.post(
    "/api/v1/customer/requests/{request_id}/decision",
    response_model=ServiceRequestResponse,
)
def customer_decide_quote(
    request_id: uuid.UUID,
    decision: CustomerRequestDecision,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    statement = (
        select(ServiceRequest)
        .join(Customer, ServiceRequest.customer_id == Customer.id)
        .join(Business, ServiceRequest.business_id == Business.id)
        .where(
            ServiceRequest.id == request_id,
            Customer.user_id == current_user.id,
            Customer.is_active.is_(True),
            Business.is_active.is_(True),
        )
    )
    request = db.scalar(statement)

    if request is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Service request not found.",
        )

    if request.status != "quoted":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only a request with an active quotation can be accepted or declined.",
        )

    request.status = decision.status
    db.commit()
    db.refresh(request)
    return request


def _get_followup_request(db, business_id, request_id):
    request = db.scalar(
        select(ServiceRequest).where(
            ServiceRequest.id == request_id,
            ServiceRequest.business_id == business_id,
        )
    )
    if request is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Service request not found.",
        )
    if request.status != "quoted":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Follow-ups are only available for active quotations.",
        )
    return request


def _get_verified_followup_customer(db, request):
    if request.customer_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The request has no linked customer account.",
        )

    customer = db.get(Customer, request.customer_id)
    if customer is None or not customer.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The linked customer is unavailable.",
        )

    if customer.business_id != request.business_id or customer.user_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The request has no verified linked customer account.",
        )

    user = db.get(User, customer.user_id)
    if user is None or not user.is_active or not user.is_verified or not user.email:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The linked customer account must be active and verified.",
        )

    return customer, user


@router.post(
    "/{request_id}/followups",
    response_model=QuotationFollowupResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_quotation_followup(
    business_id: uuid.UUID,
    request_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("manage_requests")),
):
    request = db.scalar(
        select(ServiceRequest)
        .where(
            ServiceRequest.id == request_id,
            ServiceRequest.business_id == business_id,
        )
        .with_for_update()
    )
    if request is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Service request not found.",
        )
    if request.status != "quoted":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Follow-ups are only available for active quotations.",
        )

    customer, user = _get_verified_followup_customer(db, request)

    followup = build_quotation_followup_draft(request, customer, user)
    db.add(followup)
    db.commit()
    db.refresh(followup)
    return followup


@router.get(
    "/{request_id}/followups",
    response_model=list[QuotationFollowupResponse],
)
def list_quotation_followups(
    business_id: uuid.UUID,
    request_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("view_business")),
):
    request = db.scalar(
        select(ServiceRequest).where(
            ServiceRequest.id == request_id,
            ServiceRequest.business_id == business_id,
        )
    )
    if request is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Service request not found.",
        )

    return list(
        db.scalars(
            select(QuotationFollowup)
            .where(
                QuotationFollowup.business_id == business_id,
                QuotationFollowup.service_request_id == request_id,
            )
            .order_by(QuotationFollowup.created_at.desc())
        ).all()
    )


@router.post(
    "/{request_id}/followups/{followup_id}/send",
    response_model=QuotationFollowupResponse,
)
def approve_and_send_quotation_followup(
    business_id: uuid.UUID,
    request_id: uuid.UUID,
    followup_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("manage_requests")),
    current_user=Depends(get_current_user),
):
    if membership.role != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the business owner can approve and send follow-ups.",
        )

    request = db.scalar(
        select(ServiceRequest)
        .where(
            ServiceRequest.id == request_id,
            ServiceRequest.business_id == business_id,
        )
        .with_for_update()
    )
    if request is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Service request not found.",
        )
    if request.status != "quoted":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Follow-ups are only available for active quotations.",
        )

    customer, user = _get_verified_followup_customer(db, request)

    followup = db.scalar(
        select(QuotationFollowup).where(
            QuotationFollowup.id == followup_id,
            QuotationFollowup.business_id == business_id,
            QuotationFollowup.service_request_id == request_id,
        )
    )
    if followup is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Quotation follow-up not found.",
        )

    if followup.status != "draft":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only an unsent draft can be approved and sent.",
        )

    if followup.recipient_email != user.email:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The customer's verified email has changed. Create a new draft.",
        )

    now = datetime.now(timezone.utc)
    claim = db.execute(
        update(QuotationFollowup)
        .where(
            QuotationFollowup.id == followup_id,
            QuotationFollowup.status == "draft",
        )
        .values(
            status="sending",
            approved_by=current_user.id,
            approved_at=now,
            error_message=None,
        )
    )
    if claim.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This follow-up has already been claimed for sending.",
        )

    db.commit()

    try:
        result = send_email(
            to=user.email,
            subject=followup.subject,
            html=followup.html_body,
        )
    except EmailDeliveryError as exc:
        failed = db.get(QuotationFollowup, followup_id)
        failed.status = "failed"
        failed.error_message = "Email delivery failed."
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Email delivery failed. This follow-up will not be retried automatically.",
        ) from exc

    sent = db.get(QuotationFollowup, followup_id)
    sent.status = "sent"
    sent.sent_at = datetime.now(timezone.utc)
    sent.provider_message_id = (
        result.get("id") if isinstance(result, dict) else None
    )
    sent.error_message = None
    db.commit()
    db.refresh(sent)
    return sent
