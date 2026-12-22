import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models.product import Product
from backend.app.schemas.product import ProductCreate, ProductUpdate


class ProductNotFound(Exception):
    pass


def create_product(
    db: Session,
    business_id: uuid.UUID,
    product_data: ProductCreate,
) -> Product:
    product = Product(
        business_id=business_id,
        **product_data.model_dump(),
    )

    db.add(product)
    db.commit()
    db.refresh(product)

    return product


def get_business_products(
    db: Session,
    business_id: uuid.UUID,
    include_inactive: bool = False,
) -> list[Product]:
    statement = select(Product).where(
        Product.business_id == business_id
    )

    if not include_inactive:
        statement = statement.where(Product.is_active.is_(True))

    statement = statement.order_by(Product.created_at.desc())

    return list(db.scalars(statement).all())


def get_product(
    db: Session,
    business_id: uuid.UUID,
    product_id: uuid.UUID,
) -> Product:
    statement = select(Product).where(
        Product.id == product_id,
        Product.business_id == business_id,
    )

    product = db.scalar(statement)

    if product is None:
        raise ProductNotFound

    return product


def update_product(
    db: Session,
    business_id: uuid.UUID,
    product_id: uuid.UUID,
    product_data: ProductUpdate,
) -> Product:
    product = get_product(db, business_id, product_id)

    update_data = product_data.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        setattr(product, field, value)

    db.commit()
    db.refresh(product)

    return product


def deactivate_product(
    db: Session,
    business_id: uuid.UUID,
    product_id: uuid.UUID,
) -> Product:
    product = get_product(db, business_id, product_id)
    product.is_active = False

    db.commit()
    db.refresh(product)

    return product
