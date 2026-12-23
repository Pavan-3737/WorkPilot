
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.models.business import Business
from backend.app.models.business_member import BusinessMember
from backend.app.models.user import User
from backend.app.schemas.business import BusinessCreate, BusinessUpdate


class BusinessSlugAlreadyExists(Exception):
    pass


def create_business(
    db: Session,
    business_data: BusinessCreate,
    owner: User,
) -> Business:
    existing_business = db.scalar(
        select(Business).where(Business.slug == business_data.slug)
    )

    if existing_business:
        raise BusinessSlugAlreadyExists

    business = Business(
        name=business_data.name,
        slug=business_data.slug,
        business_type=business_data.business_type,
        description=business_data.description,
        email=business_data.email,
        phone=business_data.phone,
        address=business_data.address,
    )

    try:
        db.add(business)
        db.flush()

        membership = BusinessMember(
            business_id=business.id,
            user_id=owner.id,
            role="owner",
        )

        db.add(membership)
        db.commit()
        db.refresh(business)

    except IntegrityError:
        db.rollback()
        raise BusinessSlugAlreadyExists

    return business


def get_user_businesses(
    db: Session,
    user: User,
) -> list[Business]:
    statement = (
        select(Business)
        .join(
            BusinessMember,
            BusinessMember.business_id == Business.id,
        )
        .where(BusinessMember.user_id == user.id)
        .order_by(Business.created_at.desc())
    )

    return list(db.scalars(statement).all())


def get_business_membership(
    db: Session,
    business_id,
    user_id,
) -> BusinessMember | None:
    statement = select(BusinessMember).where(
        BusinessMember.business_id == business_id,
        BusinessMember.user_id == user_id,
    )

    return db.scalar(statement)


def update_business(
    db: Session,
    business: Business,
    business_data: "BusinessUpdate",
) -> Business:
    for field, value in business_data.model_dump(exclude_unset=True).items():
        setattr(business, field, value)

    db.commit()
    db.refresh(business)
    return business
