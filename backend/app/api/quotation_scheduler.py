import hmac

from fastapi import APIRouter, Header, HTTPException, status

from backend.app.core.config import get_settings
from backend.app.db.session import SessionLocal
from backend.app.workers.quotation_followup_scheduler import (
    process_due_followups,
)


router = APIRouter(
    prefix="/api/v1/internal/quotation-followups",
    tags=["Internal Scheduler"],
)


@router.post("/run")
def run_quotation_followup_scheduler(
    scheduler_token: str | None = Header(
        default=None,
        alias="X-WorkPilot-Scheduler-Token",
    ),
):
    settings = get_settings()
    configured_secret = settings.quotation_scheduler_secret

    if configured_secret is None or not configured_secret.get_secret_value():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Scheduler authentication is not configured.",
        )

    expected_token = configured_secret.get_secret_value()

    if (
        not scheduler_token
        or not hmac.compare_digest(scheduler_token, expected_token)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid scheduler authentication.",
        )

    db = SessionLocal()
    try:
        return process_due_followups(db)
    finally:
        db.close()
