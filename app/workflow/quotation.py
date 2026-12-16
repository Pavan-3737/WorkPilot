"""Fixed-price quote lookup over the clearly simulated service catalogue."""

import json
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def _catalogue() -> dict:
    return json.loads((DATA_DIR / "service_catalogue.simulated.json").read_text(encoding="utf-8"))


def calculate_quotation(request) -> dict | None:
    # A catalogue estimate only needs a recognized service. Other missing
    # fields remain visible on the proposal for follow-up.
    if not request.service:
        return None
    service = _catalogue()["services"].get(request.service.casefold())
    if service is None:
        return None
    return {
        "currency": service["currency"],
        "minimum": service["minimum"],
        "maximum": service["maximum"],
        "simulated": True,
        "label": "SIMULATED ESTIMATE — confirm final price with the business",
    }
