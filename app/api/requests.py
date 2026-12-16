"""Request entry point shared by HTTP and local callers."""

from app.agents.repair_agent import RepairSpecialist

_specialist = RepairSpecialist()


def prepare_repair_proposal(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object.")
    return _specialist.handle(payload)
