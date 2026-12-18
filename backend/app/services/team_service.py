import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.models.business_member import BusinessMember
from backend.app.models.user import User
from backend.app.schemas.team import TeamMemberCreate


class TeamUserNotFound(Exception):
    pass


class TeamMemberAlreadyExists(Exception):
    pass


def add_team_member(
    db: Session,
    business_id: uuid.UUID,
    member_data: TeamMemberCreate,
) -> BusinessMember:
    normalized_email = str(member_data.email).strip().lower()

    user = db.scalar(
        select(User).where(
            func.lower(User.email) == normalized_email,
            User.is_active.is_(True),
        )
    )

    if user is None:
        raise TeamUserNotFound

    existing_membership = db.scalar(
        select(BusinessMember).where(
            BusinessMember.business_id == business_id,
            BusinessMember.user_id == user.id,
        )
    )

    if existing_membership is not None:
        raise TeamMemberAlreadyExists

    membership = BusinessMember(
        business_id=business_id,
        user_id=user.id,
        role=member_data.role,
    )

    try:
        db.add(membership)
        db.commit()
        db.refresh(membership)
    except IntegrityError:
        db.rollback()
        raise TeamMemberAlreadyExists

    return membership


def get_business_team(
    db: Session,
    business_id: uuid.UUID,
) -> list[dict]:
    statement = (
        select(
            BusinessMember.id,
            BusinessMember.user_id,
            BusinessMember.role,
            BusinessMember.joined_at,
            User.full_name,
            User.email,
        )
        .join(User, User.id == BusinessMember.user_id)
        .where(BusinessMember.business_id == business_id)
        .order_by(BusinessMember.joined_at.asc())
    )

    return [
        dict(row)
        for row in db.execute(statement).mappings().all()
    ]
