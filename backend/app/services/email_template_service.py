from html import escape

from backend.app.core.config import get_settings


def build_verification_email(full_name: str, token: str) -> tuple[str, str]:
    settings = get_settings()

    verification_url = (
        f"{settings.app_base_url.rstrip('/')}"
        f"/api/v1/auth/verify-email?token={token}"
    )

    safe_name = escape(full_name)

    subject = "Verify your WorkPilot account"

    html = f"""
    <div style="font-family:Arial,sans-serif;max-width:600px;margin:auto;">
        <h2>Welcome to WorkPilot, {safe_name}!</h2>
        <p>Please verify your email address to activate your account.</p>
        <p>
            <a href="{verification_url}"
               style="background:#2563eb;color:white;padding:12px 20px;
                      text-decoration:none;border-radius:6px;">
                Verify my email
            </a>
        </p>
        <p>This link expires in
        {settings.email_verification_expire_minutes} minutes.</p>
        <p>If you did not create this account, you can ignore this email.</p>
    </div>
    """

    return subject, html
