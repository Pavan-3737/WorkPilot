import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models.customer import Customer
from backend.app.schemas.customer import CustomerCreate, CustomerUpdate


class CustomerNotFound(Exception):
    pass


def create_customer(
    db: Session,
    business_id: uuid.UUID,
    customer_data: CustomerCreate,
) -> Customer:
    customer = Customer(
        business_id=business_id,
        **customer_data.model_dump(),
    )
    db.add(customer)
    db.commit()
    db.refresh(customer)
    return customer


def get_business_customers(
    db: Session,
    business_id: uuid.UUID,
    include_inactive: bool = False,
) -> list[Customer]:
    statement = select(Customer).where(
        Customer.business_id == business_id
    )

    if not include_inactive:
        statement = statement.where(Customer.is_active.is_(True))

    statement = statement.order_by(Customer.created_at.desc())

    return list(db.scalars(statement).all())


def get_customer(
    db: Session,
    business_id: uuid.UUID,
    customer_id: uuid.UUID,
) -> Customer:
    statement = select(Customer).where(
        Customer.id == customer_id,
        Customer.business_id == business_id,
    )

    customer = db.scalar(statement)

    if customer is None:
        raise CustomerNotFound

    return customer


def update_customer(
    db: Session,
    business_id: uuid.UUID,
    customer_id: uuid.UUID,
    customer_data: CustomerUpdate,
) -> Customer:
    customer = get_customer(db, business_id, customer_id)

    update_data = customer_data.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        setattr(customer, field, value)

    db.commit()
    db.refresh(customer)

    return customer


def deactivate_customer(
    db: Session,
    business_id: uuid.UUID,
    customer_id: uuid.UUID,
) -> Customer:
    customer = get_customer(db, business_id, customer_id)

    customer.is_active = False

    db.commit()
    db.refresh(customer)

    return customer
