import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.core.business_permissions import require_business_permission
from backend.app.db.session import get_db
from backend.app.schemas.service_request import (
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
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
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
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except InvalidRequestStatusTransition as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
