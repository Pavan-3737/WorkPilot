"""Assemble a proposal only; this module never creates a real booking."""


def build_proposal(request, quotation: dict | None, availability: dict) -> dict:
    service_known = quotation is not None
    return {
        "status": "needs_details" if request.missing_details else "ready_for_review",
        "request": request.to_dict(),
        "quotation": quotation,
        "availability": availability,
        "booking_proposal": {
            "created": False,
            "requires_business_confirmation": True,
            "service_known": service_known,
        },
        "booking_created": False,
        "simulated_data": True,
        "disclaimer": "Demo only: catalogue, prices and availability are simulated; no booking was made.",
    }
