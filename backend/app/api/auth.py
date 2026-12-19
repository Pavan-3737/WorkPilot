
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import HTMLResponse
from html import escape
from sqlalchemy import select
from sqlalchemy.orm import Session
from backend.app.models.user import User

from backend.app.core.config import get_settings
from backend.app.core.tokens import create_access_token
from backend.app.db.session import get_db
from backend.app.schemas.user import (
    UserCreate,
    UserResponse,
    UserLogin,
    TokenResponse,
    EmailVerificationResendRequest,
)
from backend.app.services.user_service import (
    EmailAlreadyRegistered,
    register_user,
    authenticate_user,
)


router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    user_data: UserCreate,
    db: Session = Depends(get_db),
):
    try:
        user = register_user(db, user_data)
        token = create_verification_token(db, user)
        subject, html = build_verification_email(user.full_name, token)

        try:
            send_email(user.email, subject, html)
        except EmailDeliveryError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Account created, but verification email could not be sent. Please try again later.",
            )

        return user
    except EmailAlreadyRegistered:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )


@router.post(
    "/login",
    response_model=TokenResponse,
)
def login(
    login_data: UserLogin,
    db: Session = Depends(get_db),
):
    user = authenticate_user(
        db,
        login_data.email,
        login_data.password,
    )

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    settings = get_settings()

    access_token = create_access_token(user.id)

    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=settings.access_token_expire_minutes * 60,
    )

from backend.app.schemas.user import EmailVerificationRequest
from backend.app.services.email_service import send_email, EmailDeliveryError
from backend.app.services.email_template_service import build_verification_email
from backend.app.services.email_verification_service import (
    can_resend_verification,
    create_verification_token,
    verify_email_token,
)




@router.get("/verify-email", response_class=HTMLResponse)
def verification_page(token: str):
    safe_token = escape(token, quote=True)

    return HTMLResponse(
        content=f"""
        <!DOCTYPE html>
        <html>
        <head><title>Verify WorkPilot Email</title></head>
        <body style="font-family:Arial;text-align:center;padding:60px;">
            <h2>Verify your WorkPilot account</h2>
            <p>Click below to confirm your email address.</p>
            <button id="verify"
                data-token="{safe_token}"
                style="padding:12px 24px;cursor:pointer;">
                Verify my email
            </button>
            <p id="result"></p>
            <script>
                document.getElementById("verify").onclick = async function () {{
                    const button = this;
                    button.disabled = true;
                    const token = button.dataset.token;
                    const response = await fetch("/api/v1/auth/verify-email/confirm", {{
                        method: "POST",
                        headers: {{ "Content-Type": "application/json" }},
                        body: JSON.stringify({{ token }})
                    }});
                    document.getElementById("result").textContent =
                        response.ok ? "Email verified successfully!" :
                        "Verification failed or link expired. Please request a new link.";
                }};
            </script>
        </body>
        </html>
        """
    )


@router.post("/verify-email/confirm")
def confirm_email(
    verification_data: EmailVerificationRequest,
    db: Session = Depends(get_db),
):
    verified = verify_email_token(db, verification_data.token)

    if not verified:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification link is invalid, expired, or already used.",
        )

    return {"message": "Email verified successfully."}





@router.post("/resend-verification")
def resend_verification(
    request_data: EmailVerificationResendRequest,
    db: Session = Depends(get_db),
):
    user = db.scalar(
        select(User).where(
            User.email == str(request_data.email).lower()
        )
    )

    if (
        user is not None
        and user.is_active
        and not user.is_verified
        and can_resend_verification(db, user)
    ):
        token = create_verification_token(db, user)
        subject, html = build_verification_email(user.full_name, token)

        try:
            send_email(user.email, subject, html)
        except EmailDeliveryError:
            pass

    return {
        "message": "If the account exists and needs verification, a verification email will be sent."
    }
