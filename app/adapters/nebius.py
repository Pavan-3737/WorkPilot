"""Nebius extraction boundary, intentionally offline in the first version."""

from typing import Any, Protocol


class RequestExtractor(Protocol):
    def extract(self, message: str) -> dict[str, Any]:
        """Return service, issue, location, preferred_time and missing fields."""


class NebiusExtractor:
    """Placeholder adapter contract for a future Nebius Token Factory client.

    The first version accepts explicit structured fields, so this class makes no
    network calls. Implement the provider-specific request here when approved.
    """

    def extract(self, message: str) -> dict[str, Any]:
        raise NotImplementedError(
            "Nebius is not connected in the offline first version; submit structured fields."
        )
