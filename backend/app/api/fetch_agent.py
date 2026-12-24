import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.core.business_permissions import require_business_permission
from backend.app.db.session import get_db
from backend.app.models.business_member import BusinessMember
from backend.app.models.business import Business
from backend.app.schemas.fetch_agent import FetchRepairRequestCreate
from backend.app.schemas.service_request import ServiceRequestCreate, ServiceRequestResponse
from backend.app.services.fetch_agent_service import (
    authenticate_fetch_connection,
    create_or_rotate_fetch_connection,
    revoke_fetch_connection,
)
from backend.app.services.service_request_service import (
    InvalidRequestReference,
    create_fetch_service_request,
)


router = APIRouter(
    prefix="/api/v1/fetch-agent",
    tags=["Fetch Agent"],
)


@router.post(
    "/repair-requests",
    response_model=ServiceRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
def submit_repair_request(
    request_data: FetchRepairRequestCreate,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Fetch agent authentication required.",
        )

    token = authorization.removeprefix("Bearer ").strip()
    connection = authenticate_fetch_connection(db, token)

    if connection is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or inactive Fetch agent credential.",
        )

    business = db.get(Business, connection.business_id)
    if business is None or not business.is_active or business.archived_at is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Connected business is unavailable.",
        )

    service_request = ServiceRequestCreate(
        service_id=request_data.service_id,
        title=request_data.title,
        description=request_data.description,
        preferred_date=request_data.preferred_date,
    )

    try:
        return create_fetch_service_request(
            db,
            connection.business_id,
            service_request,
            request_data.external_reference,
            requester_email=request_data.requester_email,
        )
    except InvalidRequestReference as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc



@router.post("/businesses/{business_id}/connection")
def create_fetch_connection_endpoint(
    business_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership: BusinessMember = Depends(
        require_business_permission("manage_business_settings")
    ),
):
    raw_token, connection = create_or_rotate_fetch_connection(db, business_id)
    return {
        "business_id": str(connection.business_id),
        "token": raw_token,
        "is_active": connection.is_active,
        "message": "Store this token securely. It will not be shown again.",
    }


@router.delete("/businesses/{business_id}/connection")
def revoke_fetch_connection_endpoint(
    business_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership: BusinessMember = Depends(
        require_business_permission("manage_business_settings")
    ),
):
    revoked = revoke_fetch_connection(db, business_id)
    if not revoked:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active Fetch connection exists for this business.",
        )
    return {"business_id": str(business_id), "is_active": False}
