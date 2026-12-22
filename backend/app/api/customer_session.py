import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.tokens import create_access_token
from backend.app.db.session import get_db
from backend.app.models.customer_session_token import CustomerSessionToken
from backend.app.schemas.user import UserLogin, TokenResponse
from backend.app.services.user_service import authenticate_user


router = APIRouter(
    prefix="/api/v1/customer-session",
    tags=["Customer Sessions"],
)

COOKIE_NAME = "workpilot_customer_refresh"
COOKIE_PATH = "/api/v1/customer-session"


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _set_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=settings.customer_session_expire_days * 86400,
        httponly=True,
        secure=settings.environment.lower() == "production",
        samesite="lax",
        path=COOKIE_PATH,
    )


def _clear_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        key=COOKIE_NAME,
        path=COOKIE_PATH,
        httponly=True,
        secure=settings.environment.lower() == "production",
        samesite="lax",
    )


def _new_refresh_token(db: Session, user_id):
    settings = get_settings()
    refresh_token = secrets.token_urlsafe(32)

    db.add(
        CustomerSessionToken(
            user_id=user_id,
            token_hash=_hash_token(refresh_token),
            expires_at=datetime.now(timezone.utc)
            + timedelta(days=settings.customer_session_expire_days),
        )
    )
    return refresh_token


def _token_response(user_id) -> TokenResponse:
    settings = get_settings()
    return TokenResponse(
        access_token=create_access_token(user_id),
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
    )


@router.post("/login", response_model=TokenResponse)
def customer_login(
    login_data: UserLogin,
    response: Response,
    db: Session = Depends(get_db),
):
    user = authenticate_user(db, login_data.email, login_data.password)

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    refresh_token = _new_refresh_token(db, user.id)
    db.commit()
    _set_cookie(response, refresh_token)

    return _token_response(user.id)


@router.post("/refresh", response_model=TokenResponse)
def refresh_customer_session(
    response: Response,
    refresh_token: str | None = Cookie(default=None, alias=COOKIE_NAME),
    db: Session = Depends(get_db),
):
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Session expired.")

    session = db.scalar(
        select(CustomerSessionToken)
        .where(CustomerSessionToken.token_hash == _hash_token(refresh_token))
        .with_for_update()
    )

    if session is None or session.revoked_at is not None:
        raise HTTPException(status_code=401, detail="Session expired.")

    expires_at = session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    now = datetime.now(timezone.utc)
    if expires_at <= now:
        session.revoked_at = now
        db.commit()
        raise HTTPException(status_code=401, detail="Session expired.")

    user_id = session.user_id
    session.revoked_at = now

    new_refresh_token = _new_refresh_token(db, user_id)
    db.commit()

    _set_cookie(response, new_refresh_token)
    return _token_response(user_id)


@router.post("/logout")
def logout_customer(
    response: Response,
    refresh_token: str | None = Cookie(default=None, alias=COOKIE_NAME),
    db: Session = Depends(get_db),
):
    if refresh_token:
        session = db.scalar(
            select(CustomerSessionToken).where(
                CustomerSessionToken.token_hash == _hash_token(refresh_token)
            )
        )
        if session is not None and session.revoked_at is None:
            session.revoked_at = datetime.now(timezone.utc)
            db.commit()

    _clear_cookie(response)
    return {"message": "Signed out"}
