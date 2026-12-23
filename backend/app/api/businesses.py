
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.core.dependencies import get_current_user
from backend.app.core.business_permissions import require_business_permission
from backend.app.db.session import get_db
from backend.app.models.user import User
from backend.app.models.business import Business
from backend.app.models.business_member import BusinessMember
from backend.app.schemas.business import (
    BusinessCreate,
    BusinessResponse,
    BusinessUpdate,
)
from backend.app.services.service_service import get_business_services
from backend.app.services.business_service import (
    BusinessSlugAlreadyExists,
    create_business,
    get_user_businesses,
    update_business,
)


router = APIRouter(
    prefix="/api/v1/businesses",
    tags=["Businesses"],
)


@router.get("/public/search")
def search_public_businesses(
    q: str,
    db: Session = Depends(get_db),
):
    """Search active businesses by public business name."""
    search_term = q.strip()
    if len(search_term) < 2:
        return []

    businesses = (
        db.query(Business)
        .filter(
            Business.is_active.is_(True),
            Business.name.ilike(f"%{search_term}%"),
        )
        .order_by(Business.name.asc())
        .limit(20)
        .all()
    )

    return [
        {
            "id": str(business.id),
            "name": business.name,
            "slug": business.slug,
            "business_type": business.business_type,
        "description": business.description,
        }
        for business in businesses
    ]


@router.get("/public/{slug}")
def get_public_business_by_slug(
    slug: str,
    db: Session = Depends(get_db),
):
    """Return limited public information for an active business."""
    business = db.query(Business).filter(
        Business.slug == slug,
        Business.is_active.is_(True),
    ).first()

    if business is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business not found.",
        )

    return {
        "id": str(business.id),
        "name": business.name,
        "slug": business.slug,
        "business_type": business.business_type,
    }


@router.post(
    "/",
    response_model=BusinessResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_business_endpoint(
    business_data: BusinessCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return create_business(
            db=db,
            business_data=business_data,
            owner=current_user,
        )

    except BusinessSlugAlreadyExists:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This business URL is already in use.",
        )


@router.get(
    "/",
    response_model=list[BusinessResponse],
)
def list_my_businesses(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_user_businesses(
        db=db,
        user=current_user,
    )


@router.patch(
    "/{business_id}",
    response_model=BusinessResponse,
)
def update_business_endpoint(
    business_id: uuid.UUID,
    business_data: BusinessUpdate,
    db: Session = Depends(get_db),
    membership: BusinessMember = Depends(
        require_business_permission("manage_business_settings")
    ),
):
    business = db.get(Business, business_id)
    if business is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business not found.",
        )

    return update_business(
        db=db,
        business=business,
        business_data=business_data,
    )


@router.get("/public/{slug}/services")
def get_public_business_services(
    slug: str,
    db: Session = Depends(get_db),
):
    """Return active services offered by a public business."""
    business = db.query(Business).filter(
        Business.slug == slug,
        Business.is_active.is_(True),
    ).first()

    if business is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business not found.",
        )

    services = get_business_services(db=db, business_id=business.id)
    return [
        {
            "id": str(service.id),
            "name": service.name,
            "description": service.description,
            "duration_minutes": service.duration_minutes,
            "base_price": str(service.base_price) if service.base_price is not None else None,
            "currency": service.currency,
        }
        for service in services
    ]
