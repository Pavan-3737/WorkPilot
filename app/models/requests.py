"""Small standard-library data models for the repair workflow."""

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class RepairRequest:
    service: str = ""
    issue: str = ""
    location: str = ""
    preferred_time: str = ""

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "RepairRequest":
        return cls(**{
            field: str(payload.get(field) or "").strip()
            for field in ("service", "issue", "location", "preferred_time")
        })

    def to_dict(self) -> dict[str, str]:
        return asdict(self)
