import httpx

from backend.app.core.config import get_settings


RESEND_API_URL = "https://api.resend.com/emails"


class EmailDeliveryError(Exception):
    pass


def send_email(to: str, subject: str, html: str) -> dict:
    settings = get_settings()

    if not settings.resend_api_key:
        raise EmailDeliveryError("Resend API key is not configured.")

    if not settings.email_from:
        raise EmailDeliveryError("Email sender address is not configured.")

    try:
        response = httpx.post(
            RESEND_API_URL,
            headers={
                "Authorization": (
                    f"Bearer {settings.resend_api_key.get_secret_value()}"
                ),
                "Content-Type": "application/json",
            },
            json={
                "from": settings.email_from,
                "to": [to],
                "subject": subject,
                "html": html,
            },
            timeout=10.0,
        )
        response.raise_for_status()
        return response.json()

    except httpx.HTTPError as exc:
        raise EmailDeliveryError("Unable to deliver email through Resend.") from exc
