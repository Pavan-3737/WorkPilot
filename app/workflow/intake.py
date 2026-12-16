"""Normalize request fields and identify details needed to proceed."""

from dataclasses import dataclass

from app.models.requests import RepairRequest

REQUIRED_FIELDS = ("service", "issue", "location", "preferred_time")


@dataclass(frozen=True)
class NormalizedRequest:
    service: str
    issue: str
    location: str
    preferred_time: str
    missing_details: list[str]

    def to_dict(self) -> dict:
        return {
            "service": self.service,
            "issue": self.issue,
            "location": self.location,
            "preferred_time": self.preferred_time,
            "missing_details": self.missing_details,
        }


def extract_request(request: RepairRequest) -> NormalizedRequest:
    """Extract supplied structured fields without guessing or inventing values."""
    values = {
        field: getattr(request, field).strip()
        for field in REQUIRED_FIELDS
    }
    missing = [field for field, value in values.items() if not value]
    return NormalizedRequest(**values, missing_details=missing)
