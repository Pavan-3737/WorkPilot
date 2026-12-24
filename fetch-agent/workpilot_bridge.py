"""Connect Fetch chat text to WorkPilot's existing deterministic workflow."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx

# The starter runs from fetch-agent/, while the existing application package is
# in its parent directory. Keep both project areas intact and import WorkPilot
# from this checkout rather than duplicating its business logic.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.agents.repair_agent import RepairSpecialist  # noqa: E402
from app.workflow.availability import (  # noqa: E402
    DATA_DIR,
    ScheduleSnapshot,
    ScheduleUnavailableError,
    _same_slot,
    _upcoming_service_slots,
    check_availability,
    load_published_schedule,
    load_source_schedule,
    publish_schedule_snapshot,
)
from confirmation_store import (  # noqa: E402
    ConfirmationConflictError,
    ConfirmationNotFoundError,
    ConfirmationRecord,
    ConfirmationStorageError,
    ConfirmationStore,
    ScheduleVersionConflictError,
    SQLiteConfirmationStore,
    TransitionDecision,
    create_store_from_environment,
)
from confirmation_flow import (  # noqa: E402
    classify_reply,
    classify_reply_with_branch,
    intent_diagnostic,
    intent_fingerprint,
    looks_like_new_repair_request,
    normalize_intent_text,
    sender_fingerprint,
)
from llm_client import complete_sync  # noqa: E402

_EXTRACTION_PROMPT = """Extract the repair request. Return only a JSON object with exactly
these string fields: service, issue, location, preferred_time, requester_email.
Set service to washing_machine, air_conditioner, plumbing, or "" when unclear.
Use "" for missing or unclear values. Preserve the requested time as written.
Capture requester_email only when the customer explicitly provides an email address.
Otherwise use "". Email is optional and must not block request completion.
Do not invent details, prices, availability, or booking confirmations."""

_FIELDS = ("service", "issue", "location", "preferred_time", "requester_email")
_SERVICE_ALIASES = {
    "washing machine repair": "washing_machine",
    "washing machine": "washing_machine",
    "washer repair": "washing_machine",
    "air conditioner repair": "air_conditioner",
    "air conditioner": "air_conditioner",
    "ac repair": "air_conditioner",
    "plumbing repair": "plumbing",
    "plumbing": "plumbing",
}
_SERVICE_NAMES = {
    "washing_machine": "Washing machine repair",
    "air_conditioner": "Air conditioner repair",
    "plumbing": "Plumbing repair",
}
_CONFIRMATION_STORE: ConfirmationStore | None = None
_CONFIRMATION_FLOW_LOCK = threading.RLock()
LOGGER = logging.getLogger("workpilot.confirmation")
_SCHEDULE_SOURCE = DATA_DIR / "availability.simulated.json"


def _current_datetime() -> datetime:
    """Provide a patchable local wall clock for deterministic slot validation."""
    return datetime.now()


def _slot_is_future(slot: str, now: datetime) -> bool:
    try:
        slot_time = datetime.fromisoformat(slot)
    except (TypeError, ValueError):
        return False
    if slot_time.tzinfo is not None:
        slot_time = slot_time.astimezone().replace(tzinfo=None)
    if now.tzinfo is not None:
        now = now.astimezone().replace(tzinfo=None)
    return slot_time > now


def configure_confirmation_store(store: ConfirmationStore | None) -> None:
    """Install the persistent store; passing None closes and removes it."""
    global _CONFIRMATION_STORE
    previous = _CONFIRMATION_STORE
    _CONFIRMATION_STORE = store
    if previous is not None and previous is not store:
        previous.close()


def initialize_confirmation_store() -> SQLiteConfirmationStore:
    """Load required process configuration and install SQLite storage."""
    store = create_store_from_environment()
    try:
        activate_schedule_from_source(store)
    except ConfirmationStorageError:
        store.close()
        raise
    configure_confirmation_store(store)
    return store


def activate_schedule_from_source(
    store: SQLiteConfirmationStore,
    *,
    source_path: Path | None = None,
    artifact_dir: Path | None = None,
) -> str | None:
    """Publish a validated snapshot, then atomically mark it active in SQLite."""
    target_dir = artifact_dir or store.database_path.parent / "schedule-snapshots"
    try:
        snapshot = publish_schedule_snapshot(
            source_path or _SCHEDULE_SOURCE,
            target_dir,
        )
    except ScheduleUnavailableError:
        # A missing or invalid source must never leave an older schedule active.
        store.activate_schedule_version(None)
        return None
    store.activate_schedule_version(snapshot.version)
    return snapshot.version


def reload_simulated_schedule() -> str | None:
    """Validate and activate the current schedule source without file I/O in a request transaction."""
    store = _confirmation_store()
    return activate_schedule_from_source(store)


def _active_schedule_snapshot(store: ConfirmationStore) -> ScheduleSnapshot:
    version = store.active_schedule_version()
    if version is None:
        raise ScheduleUnavailableError("Simulated availability data is unavailable.")
    database_path = getattr(store, "database_path", None)
    if database_path is None:
        raise ConfirmationStorageError("Confirmation storage is unavailable.")
    return load_published_schedule(
        Path(database_path).parent / "schedule-snapshots",
        version,
    )


def _confirmation_store() -> ConfirmationStore:
    store = _CONFIRMATION_STORE
    if store is None:
        raise ConfirmationStorageError(
            "Persistent confirmation storage is not initialized."
        )
    return store


def _storage_unavailable_result() -> dict[str, Any]:
    return _flow_result(
        "I couldn’t save or retrieve this request right now. No action has been taken. Please try again shortly.",
        status="storage_unavailable",
    )


def _schedule_unavailable_result() -> dict[str, Any]:
    return _flow_result(
        "I can’t verify the simulated schedule right now, so I haven’t changed or confirmed your appointment request. You can cancel your request, or try availability again later.",
        status="availability_unavailable",
    )


def _schedule_changed_result() -> dict[str, Any]:
    return _flow_result(
        "The simulated schedule changed while I was checking. No appointment or confirmation request was created. Please ask for available times again.",
        status="schedule_changed",
    )


def _display_slot(value: str) -> str:
    try:
        slot = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return value
    return slot.strftime("%A, %B %d, %Y at %I:%M %p").replace(" 0", " ")


def _format_customer_response(proposal: dict[str, Any]) -> str:
    """Render the deterministic proposal as a readable customer-facing message."""
    request = proposal["request"]
    quotation = proposal.get("quotation")
    availability = proposal["availability"]
    service = request.get("service", "")
    service_name = _SERVICE_NAMES.get(service, service.replace("_", " ").title() or "Repair service")

    lines = [
        "Here is a summary of your repair request:",
        "",
        f"**Service:** {service_name}",
        f"**Problem:** {request.get('issue') or 'Not provided'}",
        f"**Address:** {request.get('location') or 'Not provided'}",
        f"**Preferred appointment:** {_display_slot(request.get('preferred_time') or '') or 'Not provided'}",
    ]

    if quotation:
        minimum = f"{quotation['currency']} {quotation['minimum']:,}"
        maximum = f"{quotation['currency']} {quotation['maximum']:,}"
        lines.append(f"**Estimated price:** {minimum} to {maximum}")
    else:
        lines.append("**Estimated price:** I can provide an estimate once the service is clear.")

    preferred_time = request.get("preferred_time")
    if preferred_time and availability.get("requested_time_available"):
        lines.append("**Appointment availability:** This time appears available in the simulated schedule.")
    elif preferred_time:
        lines.append("**Appointment availability:** This time is not listed as available in the simulated schedule.")
        alternatives = availability.get("suggested_alternatives", [])
        if alternatives:
            lines.append("**Other simulated times to ask about:**")
            lines.extend(f"- {_display_slot(slot)}" for slot in alternatives)
        else:
            lines.append("There are no future simulated alternatives to suggest right now.")
    else:
        lines.append("**Appointment availability:** I can check this once you share a preferred time.")

    missing = request.get("missing_details", [])
    if missing:
        friendly_fields = {
            "service": "the repair service",
            "issue": "the problem",
            "location": "your address",
            "preferred_time": "a preferred appointment time",
        }
        needed = [friendly_fields.get(field, field.replace("_", " ")) for field in missing]
        lines.extend(["", f"Please share {', '.join(needed)} so I can complete the proposal."])

    lines.extend(
        [
            "",
            "No appointment has been booked. The business must confirm the price and availability before booking.",
            "Prices and availability are simulated; please confirm them with the business.",
        ]
    )
    return "\n".join(lines)


_REQUEST_REF_PATTERN = re.compile(r"\bWP-[A-F0-9]{12}\b", re.IGNORECASE)


def confirmation_diagnostic_fields(session_id: str | None, text: str) -> dict[str, str | int]:
    """Safe correlation fields without querying storage or logging its path."""
    request_ref_match = _REQUEST_REF_PATTERN.search(text or "")
    store = _CONFIRMATION_STORE
    return {
        "sender_fp": sender_fingerprint(session_id),
        "request_ref": request_ref_match.group(0).upper() if request_ref_match else "missing",
        "pid": os.getpid(),
        "storage_backend": type(store).__name__ if store is not None else "unavailable",
    }


def _remove_request_ref(text: str) -> str:
    return " ".join(_REQUEST_REF_PATTERN.sub(" ", text or "").split()).strip(" ()[]{}.,:;")


def _resolve_alternative_selection(
    text: str,
    alternatives: list[str],
) -> str | None:
    """Resolve a natural selection only to one of this request's stored slots."""
    if not alternatives:
        return None

    text = re.sub(r"^\s*@\w+\s*", "", text or "")
    normalized = normalize_intent_text(text)
    selection = normalized
    for prefix in (
        "i would like ",
        "i prefer ",
        "i want ",
        "i choose ",
        "i select ",
        "i ll take ",
        "please choose ",
        "please select ",
    ):
        if selection.startswith(prefix):
            selection = selection[len(prefix):]
            break

    selection = re.sub(r"\s+(?:please|thanks|thank you)$", "", selection)
    ordinal = re.fullmatch(
        r"(?:the )?(first|second|third|1st|2nd|3rd|one|two|three|1|2|3) "
        r"(?:option|time|appointment)",
        selection,
    )
    if ordinal:
        ordinal_index = {
            "first": 0, "1st": 0, "one": 0, "1": 0,
            "second": 1, "2nd": 1, "two": 1, "2": 1,
            "third": 2, "3rd": 2, "three": 2, "3": 2,
        }[ordinal.group(1)]
        return alternatives[ordinal_index] if ordinal_index < len(alternatives) else None

    weekday = re.fullmatch(
        r"(?:the )?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
        r"(?: works(?: for me)?| is (?:good|fine)(?: for me)?| please)?",
        selection,
    )
    if weekday:
        matching_weekdays = [
            slot
            for slot in alternatives
            if datetime.fromisoformat(slot).strftime("%A").casefold() == weekday.group(1)
        ]
        return matching_weekdays[0] if len(matching_weekdays) == 1 else None

    # Remove a copied list marker and a short allowlist of polite framing. The
    # resulting date/time still has to match an exact stored alternative.
    cleaned = re.sub(r"^\s*(?:[-*•]\s*)+", "", text or "")
    cleaned = re.sub(
        r"^(?:I would like|I prefer|I want|I choose|I select|I['’]ll take|"
        r"please choose|please select)\s+(?:the\s+)?",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = cleaned.strip(" \t\r\n-*•_.,;:!?")
    for slot in alternatives:
        if _same_slot(cleaned, slot):
            return slot
    return None



def _submit_pending_confirmation_to_v3(
    request_ref: str,
    pending_confirmation: dict[str, Any],
) -> dict[str, Any]:
    """Submit a customer-confirmed repair request to the connected V3 business."""
    base_url = os.getenv("WORKPILOT_API_BASE_URL", "").strip().rstrip("/")
    token = os.getenv("WORKPILOT_AGENT_TOKEN", "").strip()
    if not base_url or not token:
        return {"status": "not_configured"}

    request = pending_confirmation.get("request") or {}
    service = str(request.get("service") or "").strip()
    title = _SERVICE_NAMES.get(
        service, service.replace("_", " ").title()
    ).strip()
    if len(title) < 3:
        title = "Repair service"

    details = [
        ("Issue", request.get("issue")),
        ("Location", request.get("location")),
        ("Customer preferred time", request.get("preferred_time")),
    ]
    description = "\n".join(
        f"{label}: {str(value).strip()}"
        for label, value in details
        if value and str(value).strip()
    )[:5000]

    try:
        response = httpx.post(
            f"{base_url}/api/v1/fetch-agent/repair-requests",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "external_reference": request_ref,
                "title": title,
                "description": description or None,
                "requester_email": request.get("requester_email") or None,
            },
            timeout=httpx.Timeout(3.0),
        )
        response.raise_for_status()
        data = response.json()
        if (
            not isinstance(data, dict)
            or not data.get("id")
            or data.get("status") != "pending"
        ):
            return {"status": "failed", "reason": "invalid_response"}
        return {
            "status": "submitted",
            "request_id": str(data["id"]),
            "v3_status": data["status"],
        }
    except httpx.TimeoutException:
        return {"status": "failed", "reason": "timeout"}
    except httpx.HTTPStatusError as exc:
        LOGGER.warning(
            "event=v3_submission_failed request_ref=%s http_status=%s",
            request_ref,
            exc.response.status_code,
        )
        return {"status": "failed", "reason": "http_error"}
    except (httpx.RequestError, ValueError, TypeError):
        LOGGER.warning(
            "event=v3_submission_failed request_ref=%s reason=connection_or_response_error",
            request_ref,
        )
        return {"status": "failed", "reason": "connection_or_response_error"}


def _claim_v3_submission(
    session_id: str,
    request_ref: str,
) -> dict[str, Any]:
    """Atomically reserve one V3 submission with abandoned-claim recovery."""
    store = _confirmation_store()
    now = datetime.now(timezone.utc)
    attempt_id = secrets.token_urlsafe(18)

    def claim(current: dict[str, Any]) -> TransitionDecision:
        if current.get("status") != "pending_business_confirmation":
            return TransitionDecision(None, value={"status": "state_changed"})

        pending = current.get("pending_confirmation")
        if not isinstance(pending, dict):
            return TransitionDecision(None, value={"status": "state_changed"})

        status = pending.get("v3_submission_status")
        if status == "submitted":
            return TransitionDecision(None, value={"status": "submitted"})

        if status == "submitting":
            try:
                started = datetime.fromisoformat(
                    pending.get("v3_submission_started_at", "")
                )
                if started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                age = (now - started).total_seconds()
            except (TypeError, ValueError):
                age = 30

            if 0 <= age < 30:
                return TransitionDecision(None, value={"status": "in_progress"})

        updated_pending = {
            **pending,
            "v3_submission_status": "submitting",
            "v3_submission_attempt_id": attempt_id,
            "v3_submission_started_at": now.isoformat(),
        }
        return TransitionDecision(
            {**current, "pending_confirmation": updated_pending},
            value={"status": "claimed", "attempt_id": attempt_id},
        )

    try:
        result = store.transition(session_id, request_ref, claim)
        return result.value or {"status": "state_changed"}
    except (ConfirmationNotFoundError, ConfirmationConflictError):
        return {"status": "state_changed"}


def _record_v3_submission_result(
    session_id: str,
    request_ref: str,
    result: dict[str, Any],
    attempt_id: str,
) -> dict[str, Any]:
    """Persist an outcome only while this attempt owns the claim."""
    store = _confirmation_store()

    def record(current: dict[str, Any]) -> TransitionDecision:
        if current.get("status") != "pending_business_confirmation":
            return TransitionDecision(None, value={"status": "state_changed"})

        pending = current.get("pending_confirmation")
        if not isinstance(pending, dict):
            return TransitionDecision(None, value={"status": "state_changed"})

        if pending.get("v3_submission_status") == "submitted":
            return TransitionDecision(None, value={"status": "submitted"})

        if pending.get("v3_submission_attempt_id") != attempt_id:
            return TransitionDecision(None, value={"status": "claim_lost"})

        updated_pending = {
            **pending,
            "v3_submission_status": result["status"],
        }
        updated_pending.pop("v3_submission_attempt_id", None)
        updated_pending.pop("v3_submission_started_at", None)

        if result["status"] == "submitted":
            updated_pending["v3_request_id"] = result["request_id"]
            updated_pending["v3_status"] = result["v3_status"]
            updated_pending.pop("v3_error", None)
        else:
            updated_pending["v3_error"] = result.get("reason", "unknown")
            updated_pending.pop("v3_request_id", None)
            updated_pending.pop("v3_status", None)

        return TransitionDecision(
            {**current, "pending_confirmation": updated_pending},
            value={"status": result["status"]},
        )

    try:
        transition = store.transition(session_id, request_ref, record)
        return transition.value or {"status": "state_changed"}
    except (ConfirmationNotFoundError, ConfirmationConflictError):
        LOGGER.warning(
            "event=v3_submission_result_not_saved request_ref=%s",
            request_ref,
        )
        return {"status": "state_changed"}


def _with_reference(text: str, request_ref: str | None) -> str:
    if not request_ref:
        return text
    return f"{text}\n\nRequest reference: {request_ref}"


def _flow_result(
    text: str,
    *,
    status: str,
    proposal: dict[str, Any] | None = None,
    actions: list[str] | None = None,
    request_ref: str | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "text": text,
        "title": "WorkPilot Repair Request",
        "actions": actions or [],
        "status": status,
        "model": "workpilot-workflow",
        "latency_ms": 0,
    }
    if request_ref:
        result["request_ref"] = request_ref
    if proposal is not None:
        result["proposal"] = proposal
    return result


def _reply_to_unclear(
    state: dict[str, Any] | None,
    request_ref: str | None = None,
) -> dict[str, Any]:
    if state and state.get("status") == "cancelled":
        return _flow_result(
            _with_reference("This request was canceled, and no appointment was booked. If you need a new repair proposal, please describe the repair.", request_ref),
            status="cancelled",
            proposal=state.get("proposal"),
            request_ref=request_ref,
        )
    if state:
        return _flow_result(
            _with_reference(
                f"I’m not sure what you’d like me to do. Reply 'Yes, I want this appointment', 'Show me another available time', or 'Cancel my request' and include reference {request_ref}.",
                request_ref,
            ),
            status="needs_clarification",
            proposal=state.get("proposal"),
            request_ref=request_ref,
        )
    return _flow_result(
        "I can’t match that reply to a repair request. Please send the repair details, or include the request reference from your proposal with your reply. No request has been accepted or canceled.",
        status="needs_clarification",
    )


def _handle_confirmation_reply(text: str, session_id: str | None) -> dict[str, Any] | None:
    # The process lock serializes local requests; SQLite transactions also
    # serialize actions arriving at different processes.
    with _CONFIRMATION_FLOW_LOCK:
        request_ref_match = _REQUEST_REF_PATTERN.search(text or "")
        request_ref = request_ref_match.group(0).upper() if request_ref_match else None
        try:
            result = _handle_confirmation_reply_locked(text, session_id)
        except ConfirmationNotFoundError:
            result = _flow_result(
                "I couldn’t find an active repair request with that reference for this chat. No action has been taken.",
                status="request_context_not_found",
                request_ref=request_ref,
            )
        except ScheduleVersionConflictError:
            result = _schedule_changed_result()
            result["request_ref"] = request_ref
        except ScheduleUnavailableError:
            result = _schedule_unavailable_result()
            result["request_ref"] = request_ref
        except ConfirmationStorageError:
            LOGGER.error(
                "event=confirmation_storage_failure sender_fp=%s outcome=no_action",
                sender_fingerprint(session_id),
            )
            return _storage_unavailable_result()
        if result is not None and request_ref and not result.get("request_ref"):
            result["text"] = _with_reference(result["text"], request_ref)
            result["request_ref"] = request_ref
        return result


def _handle_confirmation_reply_locked(text: str, session_id: str | None) -> dict[str, Any] | None:
    request_ref_match = _REQUEST_REF_PATTERN.search(text or "")
    request_ref = request_ref_match.group(0).upper() if request_ref_match else None
    action_text = _remove_request_ref(text)
    action, classifier_branch = classify_reply_with_branch(action_text)
    intent_diag = intent_diagnostic(text)
    if not session_id:
        if action:
            return _reply_to_unclear(None)
        return None if looks_like_new_repair_request(text) else _reply_to_unclear(None)
    if not request_ref:
        if action:
            return _flow_result(
                "For safety, please include the request reference from your proposal. No action has been taken.",
                status="needs_clarification",
            )
        return None if looks_like_new_repair_request(text) else _reply_to_unclear(None)

    store = _confirmation_store()
    record = store.get(session_id, request_ref)
    state = record.state if record is not None else None
    state_status_for_log = state.get("status", "unknown") if state is not None else "missing"
    LOGGER.info(
        "event=pending_state_lookup sender_fp=%s request_ref=%s pid=%s storage_backend=%s matched=%s intent=%s classifier_branch=%s intent_fp=%s message_chars=%s normalized_chars=%s normalized_shape=%s state_status=%s",
        sender_fingerprint(session_id),
        request_ref,
        os.getpid(),
        type(store).__name__,
        state is not None,
        action or "unclear",
        classifier_branch,
        intent_fingerprint(action_text),
        intent_diag["message_chars"],
        intent_diag["normalized_chars"],
        intent_diag["normalized_shape"],
        state_status_for_log,
    )
    if state is None:
        return _flow_result(
            "I couldn’t find an active repair request with that reference for this chat. No action has been taken.",
            status="request_context_not_found",
            request_ref=request_ref,
        )

    if state and state.get("status") == "awaiting_time_selection" and action is None:
        alternatives = state.get("alternatives", [])
        selected = _resolve_alternative_selection(action_text, alternatives)
        LOGGER.info(
            "event=alternative_selection_outer selected=%r alternatives=%r action_text=%r",
            selected,
            alternatives,
            action_text,
        )
        if selected:
            schedule_snapshot = _active_schedule_snapshot(store)
            def choose_time(current: dict[str, Any]) -> TransitionDecision:
                LOGGER.info(
                    "event=alternative_selection_debug status=%s alternatives=%r",
                    current.get("status"),
                    current.get("alternatives", []),
                )
                if current.get("status") != "awaiting_time_selection":
                    LOGGER.warning("event=alternative_selection_rejected reason=wrong_status")
                    return TransitionDecision(None)
                current_alternatives = current.get("alternatives", [])
                chosen = _resolve_alternative_selection(action_text, current_alternatives)
                LOGGER.info("event=alternative_selection_debug chosen=%r", chosen)
                if chosen is None:
                    LOGGER.warning("event=alternative_selection_rejected reason=no_match")
                    return TransitionDecision(None)
                if chosen is None:
                    return TransitionDecision(None)
                if schedule_snapshot is None:
                    return TransitionDecision(
                        None, value={"outcome": "schedule_unavailable"}
                    )
                now = _current_datetime()
                if not _slot_is_future(chosen, now):
                    return TransitionDecision(
                        None,
                        value={"outcome": "alternative_time_passed"},
                    )
                current_schedule = _upcoming_service_slots(
                    current["proposal"]["request"].get("service", ""),
                    now.date(),
                    snapshot=schedule_snapshot,
                )
                if chosen not in current_schedule:
                    return TransitionDecision(
                        None,
                        value={"outcome": "alternative_time_unavailable"},
                    )
                proposal = current["proposal"]
                proposal["request"]["preferred_time"] = chosen
                proposal["availability"]["requested_time"] = chosen
                proposal["availability"]["requested_time_available"] = True
                proposal["availability"]["suggested_alternatives"] = [
                    slot for slot in current_alternatives if slot != chosen
                ]
                updated = {
                    **current,
                    "status": "awaiting_customer_decision",
                    "proposal": proposal,
                    "selected_time": chosen,
                    "selected_schedule_version": schedule_snapshot.version,
                    "alternatives": [],
                }
                return TransitionDecision(updated, value=chosen)

            selection = store.transition(
                session_id,
                request_ref,
                choose_time,
                expected_schedule_version=schedule_snapshot.version,
            )
            if selection.value == {"outcome": "alternative_time_passed"}:
                return _flow_result(
                    "That simulated alternative has already passed. Please ask for another available time. No appointment has been booked.",
                    status="alternative_time_expired",
                    proposal=selection.record.state.get("proposal"),
                    request_ref=request_ref,
                )
            if selection.value == {"outcome": "alternative_time_unavailable"}:
                return _flow_result(
                    "That simulated time is no longer available. Please ask for another available time. No appointment has been booked.",
                    status="alternative_time_unavailable",
                    proposal=selection.record.state.get("proposal"),
                    request_ref=request_ref,
                )
            if selection.value == {"outcome": "schedule_unavailable"}:
                return _schedule_unavailable_result()
            if selection.value is None:
                return _reply_to_unclear(selection.record.state, request_ref)
            state = selection.record.state
            proposal = state["proposal"]
            return _flow_result(
                _with_reference(
                    f"{_display_slot(selection.value)} appears available in the simulated schedule. Reply 'Yes, I want this appointment', 'Show me another available time', or 'Cancel my request' and include reference {request_ref}. No booking has been made.",
                    request_ref,
                ),
                status="awaiting_customer_decision",
                proposal=proposal,
                request_ref=request_ref,
            )

    if action is None:
        if state is None:
            return None if looks_like_new_repair_request(text) else _reply_to_unclear(None)
        if state.get("status") == "cancelled":
            return _reply_to_unclear(state, request_ref)
        if state.get("proposal", {}).get("status") == "needs_details":
            return None
        if state and state.get("status") != "cancelled" and looks_like_new_repair_request(text):
            return _flow_result(
                "There is already a repair request active in this chat. Please accept it, ask for another time, or cancel it before starting a different request.",
                status="needs_clarification",
                proposal=state.get("proposal"),
            )
        if not looks_like_new_repair_request(text):
            return _reply_to_unclear(state, request_ref)
        return None

    proposal = state["proposal"]
    state_status = state.get("status")

    if action == "cancel":
        def cancel_request(current: dict[str, Any]) -> TransitionDecision:
            updated = {
                **current,
                "status": "cancelled",
                "alternatives": [],
                "pending_confirmation": None,
            }
            return TransitionDecision(updated)

        canceled_state = store.transition(
            session_id, request_ref, cancel_request
        ).record.state
        return _flow_result(
            "I’ve canceled this repair request. No appointment was booked, and this request will not be sent for confirmation.",
            status="cancelled",
            proposal=canceled_state["proposal"],
        )

    if state_status == "cancelled":
        return _reply_to_unclear(state, request_ref)

    if action == "another_time":
        schedule_snapshot = _active_schedule_snapshot(store)
        def request_another_time(current: dict[str, Any]) -> TransitionDecision:
            if current.get("status") == "cancelled":
                return TransitionDecision(None, value={"cancelled": True})
            current_proposal = current["proposal"]
            request = current_proposal["request"]
            fresh_availability = check_availability(
                SimpleNamespace(
                    service=request.get("service", ""),
                    preferred_time=request.get("preferred_time", ""),
                ),
                now=_current_datetime(),
                snapshot=schedule_snapshot,
            )
            alternatives = fresh_availability["suggested_alternatives"]
            updated = {
                **current,
                "status": "awaiting_time_selection",
                "alternatives": alternatives,
                "alternatives_schedule_version": schedule_snapshot.version,
                "pending_confirmation": None,
            }
            return TransitionDecision(updated, value={"alternatives": alternatives})

        time_result = store.transition(
            session_id,
            request_ref,
            request_another_time,
            expected_schedule_version=schedule_snapshot.version,
        )
        if time_result.value == {"cancelled": True}:
            return _reply_to_unclear(time_result.record.state, request_ref)
        state = time_result.record.state
        proposal = state["proposal"]
        alternatives = time_result.value["alternatives"]
        if not alternatives:
            return _flow_result(
                "I couldn’t find another future time in the simulated schedule. No appointment has been booked. You can cancel this request or try again later.",
                status="no_alternatives",
                proposal=proposal,
                request_ref=request_ref,
            )
        choices = "\n".join(f"- {_display_slot(slot)}" for slot in alternatives)
        return _flow_result(
            _with_reference(
                "Here are other unique future times from the simulated schedule:\n" + choices + f"\n\nTell me which time you prefer and include reference {request_ref}. I’ll ask before recording a business-confirmation request; these times are not bookings.",
                request_ref,
            ),
            status="awaiting_time_selection",
            proposal=proposal,
            request_ref=request_ref,
        )

    if action == "accept":
        schedule_snapshot = None
        if state_status not in {
            "cancelled",
            "pending_business_confirmation",
        }:
            try:
                schedule_snapshot = _active_schedule_snapshot(store)
            except ScheduleUnavailableError:
                # The atomic callback below still rechecks state and returns
                # without changing it when current schedule data is unavailable.
                schedule_snapshot = None

        def accept_request(current: dict[str, Any]) -> TransitionDecision:
            current_status = current.get("status")
            if current_status == "cancelled":
                return TransitionDecision(None, value={"outcome": "cancelled"})
            if current_status == "pending_business_confirmation":
                return TransitionDecision(None, value={"outcome": "already_pending"})
            if current_status == "awaiting_time_selection":
                return TransitionDecision(None, value={"outcome": "awaiting_time_selection"})
            current_proposal = current["proposal"]
            if current_proposal["status"] != "ready_for_review" or current_proposal.get("quotation") is None:
                return TransitionDecision(None, value={"outcome": "needs_details"})
            if not current_proposal["availability"].get("requested_time_available"):
                return TransitionDecision(None, value={"outcome": "time_unavailable"})
            if schedule_snapshot is None:
                return TransitionDecision(None, value={"outcome": "schedule_unavailable"})
            requested_time = current_proposal["availability"].get("requested_time", "")
            now = _current_datetime()
            current_schedule = _upcoming_service_slots(
                current_proposal["request"].get("service", ""),
                now.date(),
                snapshot=schedule_snapshot,
            )
            matching_slots = [
                slot for slot in current_schedule if _same_slot(requested_time, slot)
            ]
            if not matching_slots:
                return TransitionDecision(None, value={"outcome": "time_unavailable"})
            if not any(_slot_is_future(slot, now) for slot in matching_slots):
                return TransitionDecision(None, value={"outcome": "time_passed"})
            updated = {
                **current,
                "status": "pending_business_confirmation",
                "alternatives": [],
                "pending_confirmation": {
                    "request": current_proposal["request"],
                    "quotation": current_proposal["quotation"],
                    "requested_time": current_proposal["availability"]["requested_time"],
                    "booking_created": False,
                },
            }
            return TransitionDecision(
                updated,
                value={"outcome": "accepted", "prior_status": current_status},
            )

        transition_options = (
            {"expected_schedule_version": schedule_snapshot.version}
            if schedule_snapshot is not None
            else {}
        )
        accepted = store.transition(
            session_id, request_ref, accept_request, **transition_options
        )
        state = accepted.record.state
        proposal = state["proposal"]
        outcome = accepted.value["outcome"]
        if outcome == "cancelled":
            return _reply_to_unclear(state, request_ref)
        if outcome == "awaiting_time_selection":
            return _flow_result(
                "Please choose one of the listed times first. I will not choose an appointment time for you.",
                status="awaiting_time_selection",
                proposal=proposal,
                request_ref=request_ref,
            )
        if outcome == "needs_details":
            return _flow_result(
                "I still need the missing repair details before I can record a confirmation request. No booking has been made.",
                status="needs_details",
                proposal=proposal,
                request_ref=request_ref,
            )
        if outcome == "time_unavailable":
            return _flow_result(
                "That time is not available in the simulated schedule. Ask for another time or cancel this request. No booking has been made.",
                status="time_unavailable",
                proposal=proposal,
                request_ref=request_ref,
            )
        if outcome == "time_passed":
            return _flow_result(
                "That appointment time has passed in the simulated schedule. Ask for another available time. No confirmation request or appointment has been created.",
                status="time_unavailable",
                proposal=proposal,
                request_ref=request_ref,
            )
        if outcome == "schedule_unavailable":
            return _schedule_unavailable_result()
        if outcome not in {"accepted", "already_pending"}:
            return _reply_to_unclear(state, request_ref)

        if outcome == "accepted":
            LOGGER.info(
                "event=confirmation_transition sender_fp=%s request_ref=%s pid=%s storage_backend=%s intent=accept prior_status=%s result_status=pending_business_confirmation booking_created=False",
                sender_fingerprint(session_id),
                request_ref,
                os.getpid(),
                type(store).__name__,
                accepted.value["prior_status"],
            )

        pending_confirmation = state.get("pending_confirmation") or {}
        base_url = os.getenv("WORKPILOT_API_BASE_URL", "").strip()
        token = os.getenv("WORKPILOT_AGENT_TOKEN", "").strip()

        if not base_url or not token:
            message = (
                "Your confirmation is saved in this chat, but this Fetch agent is not connected to the business WorkPilot account yet. No WorkPilot repair request has been submitted, and no appointment has been booked."
            )
        else:
            claim = _claim_v3_submission(session_id, request_ref)

            if claim["status"] == "submitted":
                message = (
                    "Your repair request has already been sent to WorkPilot and is pending business review. No quotation has been approved and no appointment has been booked."
                )
            elif claim["status"] == "in_progress":
                message = (
                    "Your repair request is currently being sent to WorkPilot. Please wait briefly before trying again. No appointment has been booked."
                )
            elif claim["status"] != "claimed":
                message = (
                    "Your confirmation is saved, but its submission state could not be verified. Please try again shortly. No appointment has been booked."
                )
            else:
                submission = _submit_pending_confirmation_to_v3(
                    request_ref,
                    pending_confirmation,
                )
                recorded = _record_v3_submission_result(
                    session_id,
                    request_ref,
                    submission,
                    claim["attempt_id"],
                )

                if recorded.get("status") == "submitted":
                    message = (
                        "Your repair request has been sent to WorkPilot and is now pending business review. No quotation has been approved and no appointment has been booked."
                    )
                else:
                    message = (
                        "Your confirmation is saved in this chat, but WorkPilot could not confirm receipt of the repair request. Please reply Yes with the same request reference to retry. No appointment has been booked."
                    )
        return _flow_result(
            _with_reference(message, request_ref),
            status="pending_business_confirmation",
            proposal=proposal,
            request_ref=request_ref,
        )
    return _reply_to_unclear(state, request_ref)


def _decode_extraction(raw_text: str) -> dict[str, str]:
    """Validate model output before passing extracted fields to WorkPilot."""
    text = (raw_text or "").strip()
    if text.startswith("```") and text.endswith("```"):
        text = text[3:-3].strip()
        if text[:4].lower() == "json":
            text = text[4:].strip()
    try:
        value = json.loads(text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Request extraction did not return valid JSON.") from exc
    if not isinstance(value, dict):
        raise ValueError("Request extraction must be a JSON object.")

    fields: dict[str, str] = {}
    for field in _FIELDS:
        item = value.get(field, "")
        if item is None:
            item = ""
        if not isinstance(item, str):
            raise ValueError(f"Extracted field {field!r} must be text.")
        fields[field] = item.strip()

    service_key = fields["service"].casefold()
    fields["service"] = _SERVICE_ALIASES.get(service_key, service_key)
    return fields


def _run_workpilot_task_sync(
    user_text: str,
    *,
    completion=None,
    specialist: RepairSpecialist | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Extract fields, then use the existing catalogue/availability workflow."""
    confirmation_reply = _handle_confirmation_reply(user_text, session_id)
    if confirmation_reply is not None:
        return confirmation_reply

    request_ref_match = _REQUEST_REF_PATTERN.search(user_text or "")
    reply_ref = request_ref_match.group(0).upper() if request_ref_match else None
    store = None
    previous_state = None
    if session_id:
        try:
            store = _confirmation_store()
            previous_record = (
                store.get(session_id, reply_ref) if reply_ref else None
            )
            previous_state = previous_record.state if previous_record else None
        except ConfirmationStorageError:
            LOGGER.error(
                "event=confirmation_storage_failure sender_fp=%s outcome=no_action",
                sender_fingerprint(session_id),
            )
            return _storage_unavailable_result()
    completion = completion or complete_sync
    extraction_text = user_text
    if previous_state and previous_state.get("proposal", {}).get("status") == "needs_details":
        known_fields = previous_state["proposal"]["request"]
        extraction_text = (
            "Known request details: "
            + json.dumps({field: known_fields.get(field, "") for field in _FIELDS}, ensure_ascii=False)
            + "\nCustomer's new details: "
            + _remove_request_ref(user_text)
        )
    extracted = completion(extraction_text, system_prompt=_EXTRACTION_PROMPT)
    if not isinstance(extracted, dict):
        raise ValueError("Request extraction returned an unexpected response.")
    request_fields = _decode_extraction(str(extracted.get("text", "")))
    if previous_state and previous_state.get("proposal", {}).get("status") == "needs_details":
        known_fields = previous_state["proposal"]["request"]
        request_fields = {
            field: request_fields[field] or known_fields.get(field, "")
            for field in _FIELDS
        }
    try:
        schedule_snapshot = (
            _active_schedule_snapshot(store)
            if store is not None
            else load_source_schedule()
        )
    except ScheduleUnavailableError:
        return _schedule_unavailable_result()
    except ConfirmationStorageError:
        LOGGER.error(
            "event=confirmation_storage_failure sender_fp=%s outcome=no_action",
            sender_fingerprint(session_id),
        )
        return _storage_unavailable_result()
    proposal = (specialist or RepairSpecialist()).handle(
        request_fields,
        schedule_snapshot=schedule_snapshot,
        now=_current_datetime(),
    )

    request_ref = previous_state.get("request_ref") if previous_state else None
    if session_id:
        request_ref = request_ref or f"WP-{secrets.token_hex(6).upper()}"
        new_state = {
                "status": "awaiting_customer_decision",
                "request_ref": request_ref,
                "proposal": proposal,
                "selected_time": proposal["availability"].get("requested_time"),
                "schedule_version": schedule_snapshot.version,
                "alternatives": [],
                "pending_confirmation": None,
            }
        try:
            if previous_state is None:
                store.create(
                    session_id,
                    request_ref,
                    new_state,
                    expected_schedule_version=schedule_snapshot.version,
                )
            else:
                def complete_missing_details(current: dict[str, Any]) -> TransitionDecision:
                    if current != previous_state:
                        return TransitionDecision(None, value="state_changed")
                    if current.get("status") == "cancelled":
                        return TransitionDecision(None, value="cancelled")
                    if current.get("proposal", {}).get("status") != "needs_details":
                        return TransitionDecision(None, value="state_changed")
                    return TransitionDecision(new_state, value="stored")

                update_result = store.transition(
                    session_id,
                    request_ref,
                    complete_missing_details,
                    expected_schedule_version=schedule_snapshot.version,
                )
                if update_result.value != "stored":
                    return _reply_to_unclear(update_result.record.state, request_ref)
        except ScheduleVersionConflictError:
            return _schedule_changed_result()
        except ConfirmationStorageError:
            LOGGER.error(
                "event=confirmation_storage_failure sender_fp=%s outcome=no_action",
                sender_fingerprint(session_id),
            )
            return _storage_unavailable_result()
        except ScheduleUnavailableError:
            return _schedule_unavailable_result()
        LOGGER.info(
            "event=proposal_state_stored sender_fp=%s request_ref=%s pid=%s storage_backend=%s stored=True",
            sender_fingerprint(session_id),
            request_ref,
            os.getpid(),
            type(store).__name__,
        )

    if proposal["status"] == "needs_details":
        actions = [
            "Please share the missing details so I can complete the proposal.",
        ]
    else:
        actions = [
            "Please ask the business to confirm the estimate and appointment if you would like to proceed.",
        ]

    response_text = _format_customer_response(proposal)
    if request_ref:
        response_text += (
            f"\n\nRequest reference: {request_ref}\n"
            "Include this reference in your replies so I can keep requests separate. It remains active for 30 minutes."
        )
        if proposal["status"] == "needs_details":
            response_text += f"\nPlease include {request_ref} when you send the missing details."
        else:
            response_text += (
                f"\nReply 'Yes, I want this appointment' with {request_ref} to request business confirmation, "
                f"'Show me another available time' with {request_ref}, or 'Cancel my request' with {request_ref}."
            )
    else:
        response_text += (
            "\n\nThis chat did not provide a reliable sender identity, so follow-up actions cannot be associated safely."
        )

    return {
        "text": response_text,
        "proposal": proposal,
        "request_ref": request_ref,
        "title": "WorkPilot Repair Proposal",
        "actions": actions,
        "status": proposal["status"],
        "model": str(extracted.get("model") or "unconfigured"),
        "latency_ms": int(extracted.get("latency_ms") or 0),
    }


async def run_workpilot_task(user_text: str, *, session_id: str | None = None) -> dict[str, Any]:
    """Async worker passed to the starter's existing SLA-guarded handler."""
    return await asyncio.to_thread(_run_workpilot_task_sync, user_text, session_id=session_id)
