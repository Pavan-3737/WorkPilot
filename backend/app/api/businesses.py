
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.core.dependencies import get_current_user
from backend.app.db.session import get_db
from backend.app.models.user import User
from backend.app.schemas.business import (
    BusinessCreate,
    BusinessResponse,
)
from backend.app.services.business_service import (
    BusinessSlugAlreadyExists,
    create_business,
    get_user_businesses,
)


router = APIRouter(
    prefix="/api/v1/businesses",
    tags=["Businesses"],
)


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
