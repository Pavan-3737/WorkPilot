import uuid

from fastapi import Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.core.dependencies import get_current_user
from backend.app.db.session import get_db
from backend.app.models.business import Business
from backend.app.models.business_member import BusinessMember
from backend.app.models.user import User
from backend.app.services.business_service import get_business_membership
from backend.app.services.permissions import has_permission


def require_business_permission(permission: str):
    def permission_dependency(
        business_id: uuid.UUID,
        db: Session = Depends(get_db),
        current_user: User = Depends(get_current_user),
    ) -> BusinessMember:
        membership = get_business_membership(
            db=db,
            business_id=business_id,
            user_id=current_user.id,
        )

        if membership is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not belong to this business.",
            )

        business = db.get(Business, business_id)

        if business is None or not business.is_active or business.archived_at is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This business is inactive or unavailable.",
            )

        if not has_permission(membership.role, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action.",
            )

        return membership

    return permission_dependency
