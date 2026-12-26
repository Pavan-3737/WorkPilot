import argparse
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.db.session import SessionLocal
from backend.app.models.customer import Customer
from backend.app.models.quotation_followup import QuotationFollowup
from backend.app.models.quotation_followup_schedule import QuotationFollowupSchedule
from backend.app.models.service_request import ServiceRequest
from backend.app.models.user import User
from backend.app.services.quotation_followup_service import (
    build_quotation_followup_draft,
)


def process_due_followups(
    db: Session,
    now: datetime | None = None,
    batch_size: int = 100,
) -> dict[str, int]:
    """Create due follow-up drafts. This function never sends email."""
    now = now or datetime.now(timezone.utc)
    results = {"processed": 0, "created": 0, "cancelled": 0, "existing": 0}

    # Keep claiming, validation, draft creation, and completion in one
    # transaction. PostgreSQL SKIP LOCKED prevents overlapping workers
    # from claiming the same schedule.
    with db.begin():
        schedules = db.scalars(
            select(QuotationFollowupSchedule)
            .where(
                QuotationFollowupSchedule.status == "scheduled",
                QuotationFollowupSchedule.due_at <= now,
            )
            .order_by(QuotationFollowupSchedule.due_at)
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        ).all()

        for schedule in schedules:
            results["processed"] += 1

            request = db.scalar(
                select(ServiceRequest).where(
                    ServiceRequest.id == schedule.service_request_id,
                    ServiceRequest.business_id == schedule.business_id,
                )
                .with_for_update()
            )

            if request is None or request.status != "quoted":
                schedule.status = "cancelled"
                schedule.error_message = (
                    "Quotation is no longer active."
                )
                schedule.processed_at = now
                results["cancelled"] += 1
                continue

            if request.customer_id is None:
                schedule.status = "cancelled"
                schedule.error_message = (
                    "A verified linked customer is unavailable."
                )
                schedule.processed_at = now
                results["cancelled"] += 1
                continue

            customer = db.get(Customer, request.customer_id)
            if (
                customer is None
                or not customer.is_active
                or customer.business_id != request.business_id
                or customer.user_id is None
            ):
                schedule.status = "cancelled"
                schedule.error_message = (
                    "A verified linked customer is unavailable."
                )
                schedule.processed_at = now
                results["cancelled"] += 1
                continue

            user = db.get(User, customer.user_id)
            if (
                user is None
                or not user.is_active
                or not user.is_verified
                or not user.email
            ):
                schedule.status = "cancelled"
                schedule.error_message = (
                    "A verified linked customer is unavailable."
                )
                schedule.processed_at = now
                results["cancelled"] += 1
                continue

            existing = db.scalar(
                select(QuotationFollowup.id).where(
                    QuotationFollowup.service_request_id == request.id
                ).limit(1)
            )
            if existing is not None:
                schedule.status = "completed"
                schedule.error_message = None
                schedule.processed_at = now
                results["existing"] += 1
                continue

            db.add(build_quotation_followup_draft(request, customer, user))
            schedule.status = "completed"
            schedule.error_message = None
            schedule.processed_at = now
            results["created"] += 1

    return results


def main():
    parser = argparse.ArgumentParser(
        description="Create due quotation follow-up drafts without sending email."
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Process one batch and exit.",
    )
    args = parser.parse_args()

    if not args.once:
        parser.error("Use --once when running this worker from a cron job.")

    db = SessionLocal()
    try:
        result = process_due_followups(db)
        print(
            "Quotation follow-up scheduler: "
            f"processed={result['processed']} "
            f"created={result['created']} "
            f"cancelled={result['cancelled']} "
            f"existing={result['existing']}"
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
