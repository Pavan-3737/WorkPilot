import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models.service import Service
from backend.app.schemas.service import ServiceCreate, ServiceUpdate


class ServiceNotFound(Exception):
    pass


def create_service(
    db: Session,
    business_id: uuid.UUID,
    service_data: ServiceCreate,
) -> Service:
    service = Service(
        business_id=business_id,
        **service_data.model_dump(),
    )

    db.add(service)
    db.commit()
    db.refresh(service)

    return service


def get_business_services(
    db: Session,
    business_id: uuid.UUID,
    include_inactive: bool = False,
) -> list[Service]:
    statement = select(Service).where(
        Service.business_id == business_id
    )

    if not include_inactive:
        statement = statement.where(Service.is_active.is_(True))

    statement = statement.order_by(Service.created_at.desc())

    return list(db.scalars(statement).all())


def get_service(
    db: Session,
    business_id: uuid.UUID,
    service_id: uuid.UUID,
) -> Service:
    statement = select(Service).where(
        Service.id == service_id,
        Service.business_id == business_id,
    )

    service = db.scalar(statement)

    if service is None:
        raise ServiceNotFound

    return service


def update_service(
    db: Session,
    business_id: uuid.UUID,
    service_id: uuid.UUID,
    service_data: ServiceUpdate,
) -> Service:
    service = get_service(db, business_id, service_id)

    update_data = service_data.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        setattr(service, field, value)

    db.commit()
    db.refresh(service)

    return service


def deactivate_service(
    db: Session,
    business_id: uuid.UUID,
    service_id: uuid.UUID,
) -> Service:
    service = get_service(db, business_id, service_id)

    service.is_active = False

    db.commit()
    db.refresh(service)

    return service
