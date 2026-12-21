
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

# WorkPilot password recovery
from urllib.parse import quote

from backend.app.schemas.password_reset import (
    PasswordResetRequest,
    PasswordResetConfirm,
)
from backend.app.models.password_reset_token import PasswordResetToken
from backend.app.services.password_reset_service import (
    can_request_password_reset,
    create_password_reset_token,
    reset_user_password,
)


@router.post("/forgot-password")
def forgot_password(
    request_data: PasswordResetRequest,
    db: Session = Depends(get_db),
):
    normalized_email = str(request_data.email).lower().strip()

    user = db.scalar(
        select(User).where(User.email == normalized_email)
    )

    # Always return the same response to avoid revealing registered accounts.
    if (
        user is not None
        and user.is_active
        and user.is_verified
        and can_request_password_reset(db, user)
    ):
        token = create_password_reset_token(db, user)
        settings = get_settings()

        reset_url = (
            settings.app_base_url.rstrip("/")
            + "/api/v1/auth/reset-password?token="
            + quote(token)
        )

        subject = "Reset your WorkPilot password"
        safe_name = escape(user.full_name)

        html = f"""
        <!DOCTYPE html>
        <html>
        <body style="font-family:Arial,sans-serif;color:#252a40;padding:25px;">
            <h2>Reset your WorkPilot password</h2>
            <p>Hello {safe_name},</p>
            <p>We received a request to reset your password.</p>
            <p>
                <a href="{escape(reset_url, quote=True)}"
                   style="display:inline-block;background:#5267df;color:white;
                   padding:13px 22px;text-decoration:none;border-radius:8px;">
                   Reset password
                </a>
            </p>
            <p>This link expires in {settings.password_reset_expire_minutes} minutes
               and can only be used once.</p>
            <p>If you did not request this, you can ignore this email.</p>
            <p>WorkPilot Team</p>
        </body>
        </html>
        """

        try:
            send_email(user.email, subject, html)
        except EmailDeliveryError:
            # Do not expose account existence or email delivery details.
            pass

    return {
        "message": (
            "If an eligible account exists, password reset instructions "
            "will be sent to its registered email address."
        )
    }


@router.get("/forgot-password", response_class=HTMLResponse)
def forgot_password_page():
    return HTMLResponse("""
    <!DOCTYPE html>
    <html>
    <head>
      <meta charset="UTF-8">
      <meta name="viewport" content="width=device-width,initial-scale=1">
      <title>Forgot Password | WorkPilot</title>
      <style>
        body{font-family:Arial;background:#f7f8fc;display:grid;
        place-items:center;min-height:100vh;margin:0;padding:20px;color:#252a40}
        main{background:white;padding:35px;border-radius:18px;
        width:min(390px,100%);box-shadow:0 8px 28px #232d5a10}
        h2{margin-top:0}.muted{color:#7c8299;font-size:14px;line-height:1.6}
        input{width:100%;padding:13px;border:1px solid #e9ebf2;
        border-radius:9px;box-sizing:border-box;margin:10px 0}
        button{width:100%;padding:13px;background:#5267df;color:white;
        border:0;border-radius:9px;cursor:pointer;font-weight:bold}
        a{color:#5267df;text-decoration:none}
        #result{font-size:14px;line-height:1.5}
      </style>
    </head>
    <body>
      <main>
        <h2>Forgot your password?</h2>
        <p class="muted">Enter your registered email address. If the account is eligible, we'll send you a reset link.</p>
        <form id="form">
          <input id="email" type="email" required placeholder="Email address">
          <button id="submit" type="submit">Send reset link</button>
        </form>
        <p id="result" class="muted"></p>
        <p><a href="/dashboard">Back to login</a></p>
      </main>
      <script>
        document.getElementById("form").addEventListener("submit",async e=>{
          e.preventDefault();
          const button=document.getElementById("submit");
          const result=document.getElementById("result");
          button.disabled=true;
          button.textContent="Sending...";
          try{
            const response=await fetch("/api/v1/auth/forgot-password",{
              method:"POST",
              headers:{"Content-Type":"application/json"},
              body:JSON.stringify({email:document.getElementById("email").value.trim()})
            });
            const data=await response.json();
            if(!response.ok) throw new Error(data.detail||"Request failed.");
            result.textContent=data.message;
          }catch(error){result.textContent=error.message;}
          finally{button.disabled=false;button.textContent="Send reset link";}
        });
      </script>
    </body>
    </html>
    """)


@router.get("/reset-password", response_class=HTMLResponse)
def reset_password_page():
    return HTMLResponse("""
    <!DOCTYPE html>
    <html>
    <head>
      <meta charset="UTF-8">
      <meta name="viewport" content="width=device-width,initial-scale=1">
      <title>Reset Password | WorkPilot</title>
      <style>
        body{font-family:Arial;background:#f7f8fc;display:grid;
        place-items:center;min-height:100vh;margin:0;padding:20px;color:#252a40}
        main{background:white;padding:35px;border-radius:18px;
        width:min(390px,100%);box-shadow:0 8px 28px #232d5a10}
        h2{margin-top:0}.muted{color:#7c8299;font-size:14px;line-height:1.6}
        input{width:100%;padding:13px;border:1px solid #e9ebf2;
        border-radius:9px;box-sizing:border-box;margin:10px 0}
        button{width:100%;padding:13px;background:#5267df;color:white;
        border:0;border-radius:9px;cursor:pointer;font-weight:bold}
        #result{font-size:14px;line-height:1.5}
        a{color:#5267df;text-decoration:none}
      </style>
    </head>
    <body>
      <main>
        <h2>Create a new password</h2>
        <p class="muted">Choose a password with at least 12 characters, including a letter and a number.</p>
        <form id="form">
          <input id="password" type="password" required minlength="12"
            maxlength="128" autocomplete="new-password" placeholder="New password">
          <input id="confirm" type="password" required minlength="12"
            maxlength="128" autocomplete="new-password" placeholder="Confirm new password">
          <button id="submit" type="submit">Update password</button>
        </form>
        <p id="result" class="muted"></p>
        <p><a href="/dashboard">Back to login</a></p>
      </main>
      <script>
        const token=new URLSearchParams(location.search).get("token")||"";
        document.getElementById("form").addEventListener("submit",async e=>{
          e.preventDefault();
          const password=document.getElementById("password").value;
          const confirm=document.getElementById("confirm").value;
          const result=document.getElementById("result");
          if(password!==confirm){result.textContent="Passwords do not match.";return;}
          if(!token){result.textContent="Reset link is missing. Request a new one.";return;}
          const button=document.getElementById("submit");
          button.disabled=true;
          button.textContent="Updating...";
          try{
            const response=await fetch("/api/v1/auth/reset-password",{
              method:"POST",
              headers:{"Content-Type":"application/json"},
              body:JSON.stringify({token:token,new_password:password})
            });
            const data=await response.json();
            if(!response.ok) throw new Error(data.detail||"Reset failed.");
            result.textContent="Password updated successfully. You can now sign in.";
            document.getElementById("form").remove();
          }catch(error){result.textContent=error.message;}
          finally{button.disabled=false;button.textContent="Update password";}
        });
      </script>
    </body>
    </html>
    """)


@router.post("/reset-password")
def reset_password(
    request_data: PasswordResetConfirm,
    db: Session = Depends(get_db),
):
    success = reset_user_password(
        db,
        request_data.token,
        request_data.new_password,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This reset link is invalid, expired, or already used. Please request a new one.",
        )

    return {"message": "Password updated successfully. You can now sign in."}
