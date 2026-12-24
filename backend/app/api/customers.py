import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.business_permissions import require_business_permission
from backend.app.core.dependencies import get_current_user
from backend.app.db.session import get_db
from backend.app.models.business import Business
from backend.app.models.customer import Customer
from backend.app.models.service_request import ServiceRequest
from backend.app.schemas.customer import (
    CustomerCreate,
    CustomerResponse,
    CustomerUpdate,
)
from backend.app.services.customer_service import (
    CustomerNotFound,
    create_customer,
    deactivate_customer,
    get_business_customers,
    update_customer,
)


router = APIRouter(
    prefix="/api/v1/businesses/{business_id}/customers",
    tags=["Business Customers"],
)


@router.get("/", response_model=list[CustomerResponse])
def list_customers(
    business_id: uuid.UUID,
    include_inactive: bool = False,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("view_business")),
):
    return get_business_customers(db, business_id, include_inactive=include_inactive)


@router.post(
    "/",
    response_model=CustomerResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_customer(
    business_id: uuid.UUID,
    customer_data: CustomerCreate,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("manage_customers")),
):
    return create_customer(db, business_id, customer_data)


@router.post(
    "/link-my-account",
    response_model=CustomerResponse,
)
def link_my_customer_account(
    business_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    business = db.get(Business, business_id)
    if business is None or not business.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business not found or unavailable.",
        )

    if not current_user.is_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Verify your email address before linking your customer account.",
        )

    matches = list(db.scalars(
        select(Customer).where(
            Customer.business_id == business_id,
            Customer.is_active.is_(True),
            func.lower(Customer.email) == current_user.email.lower(),
        )
    ).all())

    if not matches:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active customer record matches your account email.",
        )

    if len(matches) != 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Multiple customer records match this email. Contact the business.",
        )

    customer = matches[0]

    if customer.user_id is not None and customer.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This customer record is already linked to another account.",
        )

    existing_link = db.scalar(
        select(Customer).where(
            Customer.business_id == business_id,
            Customer.user_id == current_user.id,
            Customer.id != customer.id,
        )
    )

    if existing_link is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Your account is already linked to another customer record.",
        )

    customer.user_id = current_user.id

    requests_to_claim = db.scalars(
        select(ServiceRequest).where(
            ServiceRequest.business_id == business_id,
            ServiceRequest.customer_id.is_(None),
            func.lower(ServiceRequest.requester_email) == current_user.email.lower(),
        )
    ).all()
    for service_request in requests_to_claim:
        service_request.customer_id = customer.id

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This customer account could not be linked because of a conflict.",
        )

    db.refresh(customer)
    return customer


@router.patch("/{customer_id}", response_model=CustomerResponse)
def edit_customer(
    business_id: uuid.UUID,
    customer_id: uuid.UUID,
    customer_data: CustomerUpdate,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("manage_customers")),
):
    try:
        return update_customer(
            db,
            business_id,
            customer_id,
            customer_data,
        )
    except CustomerNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer not found.",
        )


@router.patch(
    "/{customer_id}/deactivate",
    response_model=CustomerResponse,
)
def disable_customer(
    business_id: uuid.UUID,
    customer_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("manage_customers")),
):
    try:
        return deactivate_customer(db, business_id, customer_id)
    except CustomerNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer not found.",
        )
