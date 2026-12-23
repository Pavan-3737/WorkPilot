import uuid

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.business_permissions import require_business_permission
from backend.app.core.dependencies import get_current_user
from backend.app.db.session import Base, get_db
from backend.app.models.business import Business
from backend.app.models.business_member import BusinessMember
from backend.app.models.user import User


@pytest.fixture
def setup():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    Base.metadata.create_all(bind=engine)

    TestingSessionLocal = sessionmaker(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
    )

    db = TestingSessionLocal()

    owner = User(
        id=uuid.uuid4(),
        full_name="Owner",
        email="owner@example.com",
        password_hash="test-hash",
        is_active=True,
        is_verified=True,
    )

    manager = User(
        id=uuid.uuid4(),
        full_name="Manager",
        email="manager@example.com",
        password_hash="test-hash",
        is_active=True,
        is_verified=True,
    )

    staff = User(
        id=uuid.uuid4(),
        full_name="Staff",
        email="staff@example.com",
        password_hash="test-hash",
        is_active=True,
        is_verified=True,
    )

    outsider = User(
        id=uuid.uuid4(),
        full_name="Outsider",
        email="outsider@example.com",
        password_hash="test-hash",
        is_active=True,
        is_verified=True,
    )

    business = Business(
        id=uuid.uuid4(),
        name="Test Business",
        slug="test-business",
        business_type="Home repair",
        is_active=True,
    )

    db.add_all([owner, manager, staff, outsider, business])
    db.flush()

    db.add_all([
        BusinessMember(
            id=uuid.uuid4(),
            business_id=business.id,
            user_id=owner.id,
            role="owner",
        ),
        BusinessMember(
            id=uuid.uuid4(),
            business_id=business.id,
            user_id=manager.id,
            role="manager",
        ),
        BusinessMember(
            id=uuid.uuid4(),
            business_id=business.id,
            user_id=staff.id,
            role="staff",
        ),
    ])

    db.commit()

    router = APIRouter()

    @router.get(
        "/businesses/{business_id}/services",
        dependencies=[
            Depends(require_business_permission("manage_services"))
        ],
    )
    def manage_services():
        return {"message": "Services access granted"}

    @router.get(
        "/businesses/{business_id}/team",
        dependencies=[
            Depends(require_business_permission("manage_team"))
        ],
    )
    def manage_team():
        return {"message": "Team access granted"}

    test_app = FastAPI()
    test_app.include_router(router)

    current_user = {"user": owner}

    def override_get_db():
        yield db

    def override_current_user():
        return current_user["user"]

    test_app.dependency_overrides[get_db] = override_get_db
    test_app.dependency_overrides[get_current_user] = override_current_user

    client = TestClient(test_app)

    yield {
        "client": client,
        "current_user": current_user,
        "owner": owner,
        "manager": manager,
        "staff": staff,
        "outsider": outsider,
        "business": business,
    }

    client.close()
    db.close()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def test_owner_can_manage_team(setup):
    setup["current_user"]["user"] = setup["owner"]

    response = setup["client"].get(
        f"/businesses/{setup['business'].id}/team"
    )

    assert response.status_code == 200


def test_manager_can_manage_services(setup):
    setup["current_user"]["user"] = setup["manager"]

    response = setup["client"].get(
        f"/businesses/{setup['business'].id}/services"
    )

    assert response.status_code == 200


def test_staff_cannot_manage_services(setup):
    setup["current_user"]["user"] = setup["staff"]

    response = setup["client"].get(
        f"/businesses/{setup['business'].id}/services"
    )

    assert response.status_code == 403


def test_manager_cannot_manage_team(setup):
    setup["current_user"]["user"] = setup["manager"]

    response = setup["client"].get(
        f"/businesses/{setup['business'].id}/team"
    )

    assert response.status_code == 403


def test_non_member_cannot_access_business_services(setup):
    setup["current_user"]["user"] = setup["outsider"]

    response = setup["client"].get(
        f"/businesses/{setup['business'].id}/services"
    )

    assert response.status_code == 403



def test_archived_business_blocks_normal_permissions(setup):
    from datetime import datetime, timezone

    business = setup["business"]
    business.archived_at = datetime.now(timezone.utc)
    setup["client"].app.dependency_overrides[get_current_user] = (
        lambda: setup["owner"]
    )

    response = setup["client"].get(
        f"/businesses/{business.id}/services"
    )

    assert response.status_code == 403
