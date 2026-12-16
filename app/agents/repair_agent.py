"""Deterministic specialist workflow shared by the local app and Fetch agent."""

from app.models.requests import RepairRequest
from app.workflow.availability import ScheduleSnapshot, check_availability
from app.workflow.intake import extract_request
from app.workflow.proposal import build_proposal
from app.workflow.quotation import calculate_quotation


class RepairSpecialist:
    def handle(
        self,
        payload: dict,
        *,
        schedule_snapshot: ScheduleSnapshot | None = None,
        now=None,
    ) -> dict:
        request = extract_request(RepairRequest.from_payload(payload))
        quotation = calculate_quotation(request)
        availability = check_availability(request, now=now, snapshot=schedule_snapshot)
        return build_proposal(request, quotation, availability)
