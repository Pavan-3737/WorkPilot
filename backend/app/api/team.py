import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.core.business_permissions import require_business_permission
from backend.app.db.session import get_db
from backend.app.models.business_member import BusinessMember
from backend.app.schemas.team import TeamMemberCreate, TeamMemberResponse
from backend.app.services.team_service import (
    TeamMemberAlreadyExists,
    TeamUserNotFound,
    add_team_member,
    get_business_team,
)


router = APIRouter(
    prefix="/api/v1/businesses/{business_id}/team",
    tags=["Business Team"],
)


@router.get(
    "/",
    response_model=list[TeamMemberResponse],
)
def list_business_team(
    business_id: uuid.UUID,
    db: Session = Depends(get_db),
    membership: BusinessMember = Depends(
        require_business_permission("view_business")
    ),
):
    return get_business_team(
        db=db,
        business_id=business_id,
    )


@router.post(
    "/",
    response_model=TeamMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_team_member(
    business_id: uuid.UUID,
    member_data: TeamMemberCreate,
    db: Session = Depends(get_db),
    membership: BusinessMember = Depends(
        require_business_permission("manage_team")
    ),
):
    try:
        new_member = add_team_member(
            db=db,
            business_id=business_id,
            member_data=member_data,
        )

        team = get_business_team(
            db=db,
            business_id=business_id,
        )

        return next(
            member
            for member in team
            if member["id"] == new_member.id
        )

    except TeamUserNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No active registered user was found with this email.",
        )

    except TeamMemberAlreadyExists:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This user is already a member of the business.",
        )
