import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.core.business_permissions import require_business_permission
from backend.app.db.session import get_db
from backend.app.models.business_member import BusinessMember
from backend.app.schemas.product import ProductCreate, ProductResponse, ProductUpdate
from backend.app.services.product_service import (
    ProductNotFound,
    create_product,
    deactivate_product,
    get_business_products,
    update_product,
)


router = APIRouter(
    prefix="/api/v1/businesses/{business_id}/products",
    tags=["Business Products"],
)


@router.get("/", response_model=list[ProductResponse])
def list_products(
    business_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership: BusinessMember = Depends(
        require_business_permission("view_business")
    ),
):
    return get_business_products(db=db, business_id=business_id)


@router.post(
    "/",
    response_model=ProductResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_business_product(
    business_id: uuid.UUID,
    product_data: ProductCreate,
    db: Session = Depends(get_db),
    membership: BusinessMember = Depends(
        require_business_permission("manage_products")
    ),
):
    return create_product(
        db=db,
        business_id=business_id,
        product_data=product_data,
    )


@router.patch("/{product_id}", response_model=ProductResponse)
def update_business_product(
    business_id: uuid.UUID,
    product_id: uuid.UUID,
    product_data: ProductUpdate,
    db: Session = Depends(get_db),
    membership: BusinessMember = Depends(
        require_business_permission("manage_products")
    ),
):
    try:
        return update_product(
            db=db,
            business_id=business_id,
            product_id=product_id,
            product_data=product_data,
        )
    except ProductNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found in this business.",
        )


@router.patch("/{product_id}/deactivate", response_model=ProductResponse)
def deactivate_business_product(
    business_id: uuid.UUID,
    product_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership: BusinessMember = Depends(
        require_business_permission("manage_products")
    ),
):
    try:
        return deactivate_product(
            db=db,
            business_id=business_id,
            product_id=product_id,
        )
    except ProductNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found in this business.",
        )
