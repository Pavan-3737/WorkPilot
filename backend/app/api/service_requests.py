import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.business_permissions import require_business_permission
from backend.app.core.dependencies import get_current_user
from backend.app.db.session import get_db
from backend.app.models.business import Business
from backend.app.models.customer import Customer
from backend.app.models.service_request import ServiceRequest
from backend.app.schemas.service_request import (
    CustomerRequestDecision,
    ServiceRequestCreate,
    ServiceRequestResponse,
    ServiceRequestUpdate,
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
