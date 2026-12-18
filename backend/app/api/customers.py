import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.core.business_permissions import require_business_permission
from backend.app.db.session import get_db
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
    db: Session = Depends(get_db),
    membership=Depends(require_business_permission("view_business")),
):
    return get_business_customers(db, business_id)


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
