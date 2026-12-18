import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.core.business_permissions import require_business_permission
from backend.app.db.session import get_db
from backend.app.models.business_member import BusinessMember
from backend.app.schemas.service import (
    ServiceCreate,
    ServiceResponse,
    ServiceUpdate,
)
from backend.app.services.service_service import (
    ServiceNotFound,
    create_service,
    deactivate_service,
    get_business_services,
    update_service,
)


router = APIRouter(
    prefix="/api/v1/businesses/{business_id}/services",
    tags=["Business Services"],
)


@router.get(
    "/",
    response_model=list[ServiceResponse],
)
def list_services(
    business_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership: BusinessMember = Depends(
        require_business_permission("view_business")
    ),
):
    return get_business_services(
        db=db,
        business_id=business_id,
    )


@router.post(
    "/",
    response_model=ServiceResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_business_service(
    business_id: uuid.UUID,
    service_data: ServiceCreate,
    db: Session = Depends(get_db),
    membership: BusinessMember = Depends(
        require_business_permission("manage_services")
    ),
):
    return create_service(
        db=db,
        business_id=business_id,
        service_data=service_data,
    )


@router.patch(
    "/{service_id}",
    response_model=ServiceResponse,
)
def update_business_service(
    business_id: uuid.UUID,
    service_id: uuid.UUID,
    service_data: ServiceUpdate,
    db: Session = Depends(get_db),
    membership: BusinessMember = Depends(
        require_business_permission("manage_services")
    ),
):
    try:
        return update_service(
            db=db,
            business_id=business_id,
            service_id=service_id,
            service_data=service_data,
        )
    except ServiceNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Service not found in this business.",
        )


@router.patch(
    "/{service_id}/deactivate",
    response_model=ServiceResponse,
)
def deactivate_business_service(
    business_id: uuid.UUID,
    service_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership: BusinessMember = Depends(
        require_business_permission("manage_services")
    ),
):
    try:
        return deactivate_service(
            db=db,
            business_id=business_id,
            service_id=service_id,
        )
    except ServiceNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Service not found in this business.",
        )
