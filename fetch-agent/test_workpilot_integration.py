"""Offline tests for the WorkPilot-to-Fetch agent bridge."""

from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import agent
import workpilot_bridge
from app.workflow import availability as availability_module
from confirmation_store import (
    ConfirmationStorageError,
    SQLiteConfirmationStore,
)

TEST_STORAGE_KEY = b"bridge-integration-storage-key-00001"


class _TestClock:
    def __init__(self) -> None:
        self.current = datetime.now(timezone.utc)

    def __call__(self) -> datetime:
        return self.current


class _UnlockedLock:
    """Let SQLite, rather than the bridge's process lock, serialize test races."""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False


class WorkPilotBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "bridge-confirmations.sqlite3"
        self.clock = _TestClock()
        self.schedule_source = Path(self.temp_dir.name) / "availability.simulated.json"
        self.schedule_source.write_bytes(
            (workpilot_bridge.PROJECT_ROOT / "app" / "data" / "availability.simulated.json").read_bytes()
        )
        self.schedule_template = self.schedule_source.read_bytes()
        self.store = self._new_store()
        workpilot_bridge.activate_schedule_from_source(
            self.store,
            source_path=self.schedule_source,
            artifact_dir=self.db_path.parent / "schedule-snapshots",
        )
        workpilot_bridge.configure_confirmation_store(self.store)

    def tearDown(self):
        workpilot_bridge.configure_confirmation_store(None)
        self.temp_dir.cleanup()

    def _new_store(self):
        return SQLiteConfirmationStore(
            self.db_path,
            hmac_key=TEST_STORAGE_KEY,
            clock=self.clock,
        )

    def completion_for(self, extracted_fields: dict[str, str]):
        def completion(_text: str, *, system_prompt: str) -> dict:
            self.assertIn("Return only a JSON object with exactly", system_prompt)
            self.assertIn("service, issue, location, preferred_time, requester_email", system_prompt)
            return {
                "text": json.dumps(extracted_fields),
                "model": "offline-test-model",
                "latency_ms": 4,
            }

        return completion

    def test_complete_request_uses_existing_workflow_and_simulated_data(self):
        result = workpilot_bridge._run_workpilot_task_sync(
            "The washer is not draining at 12 Example Street, Dec 15 at 10 AM.",
            completion=self.completion_for(
                {
                    "service": "washing_machine",
                    "issue": "Washer is not draining",
                    "location": "12 Example Street",
                    "preferred_time": f"{(date.today() + timedelta(days=1)).isoformat()}T10:00",
                }
            ),
        )
        proposal = result["proposal"]

        self.assertEqual(result["title"], "WorkPilot Repair Proposal")
        self.assertEqual(result["model"], "offline-test-model")
        self.assertEqual(proposal["status"], "ready_for_review")
        self.assertEqual(proposal["quotation"]["minimum"], 600)
        self.assertTrue(proposal["availability"]["requested_time_available"])
        self.assertTrue(proposal["simulated_data"])
        self.assertFalse(proposal["booking_created"])
        self.assertIn("**Service:** Washing machine repair", result["text"])
        self.assertIn("**Problem:** Washer is not draining", result["text"])
        self.assertIn("**Address:** 12 Example Street", result["text"])
        self.assertIn("**Estimated price:** INR 600 to INR 1,800", result["text"])
        self.assertIn("available in the simulated schedule", result["text"])
        self.assertNotIn("**Other simulated times to ask about:**", result["text"])
        self.assertIn("No appointment has been booked", result["text"])
        self.assertIn("Prices and availability are simulated", result["text"])
        self.assertNotIn('"booking_created"', result["text"])

    def test_unavailable_request_shows_formatted_alternatives(self):
        requested_time = f"{(date.today() + timedelta(days=1)).isoformat()}T12:00"
        result = workpilot_bridge._run_workpilot_task_sync(
            "The washer is not draining at 12 Example Street tomorrow at noon.",
            completion=self.completion_for(
                {
                    "service": "washing_machine",
                    "issue": "Washer is not draining",
                    "location": "12 Example Street",
                    "preferred_time": requested_time,
                }
            ),
        )

        self.assertFalse(result["proposal"]["availability"]["requested_time_available"])
        self.assertIn("not listed as available in the simulated schedule", result["text"])
        self.assertIn("**Other simulated times to ask about:**", result["text"])
        alternatives_text = result["text"].split("**Other simulated times to ask about:**\n", 1)[1]
        alternatives_text = alternatives_text.split("\n\nNo appointment", 1)[0]
        self.assertNotIn("12:00 PM", alternatives_text)
        self.assertFalse(result["proposal"]["booking_created"])

    def _start_session_proposal(self, session_id: str, preferred_time: str | None = None):
        return workpilot_bridge._run_workpilot_task_sync(
            "The washer is not draining at 12 Example Street.",
            session_id=session_id,
            completion=self.completion_for(
                {
                    "service": "washing_machine",
                    "issue": "Washer is not draining",
                    "location": "12 Example Street",
                    "preferred_time": preferred_time or f"{(date.today() + timedelta(days=1)).isoformat()}T10:00",
                }
            ),
        )

    def _start_time_selection(self, session_id: str):
        proposal = self._start_session_proposal(session_id)
        response = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Show me another available time", proposal),
            session_id=session_id,
        )
        self.assertEqual(response["status"], "awaiting_time_selection")
        return proposal, self._session_state(session_id, proposal)["alternatives"]

    def _run_bridge_race_in_order(
        self,
        sender: str,
        first_message: str,
        second_message: str,
    ):
        """Hold the second transition until the first has committed."""
        local = threading.local()
        start_barrier = threading.Barrier(2)
        second_waiting = threading.Event()
        first_committed = threading.Event()
        original_transition = self.store.transition

        def ordered_transition(sender_id, request_ref, transform, **kwargs):
            if local.action == "first":
                if not second_waiting.wait(timeout=5):
                    raise TimeoutError("Second action did not reach its transition.")
                result = original_transition(sender_id, request_ref, transform, **kwargs)
                first_committed.set()
                return result
            second_waiting.set()
            if not first_committed.wait(timeout=5):
                raise TimeoutError("First action did not commit its transition.")
            return original_transition(sender_id, request_ref, transform, **kwargs)

        def run(action: str, message: str):
            local.action = action
            start_barrier.wait(timeout=3)
            return workpilot_bridge._run_workpilot_task_sync(
                message, session_id=sender
            )

        frozen_now = self.clock.current.astimezone().replace(tzinfo=None)
        with (
            patch.object(workpilot_bridge, "_CONFIRMATION_FLOW_LOCK", _UnlockedLock()),
            patch.object(workpilot_bridge, "_current_datetime", return_value=frozen_now),
            patch.object(self.store, "transition", side_effect=ordered_transition),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            first = executor.submit(run, "first", first_message)
            second = executor.submit(run, "second", second_message)
            return first.result(timeout=8), second.result(timeout=8)

    @staticmethod
    def _reply_with_reference(text: str, proposal_result: dict) -> str:
        return f"{text} ({proposal_result['request_ref']})"

    @staticmethod
    def _session_state(session_id: str, proposal_result: dict) -> dict:
        record = workpilot_bridge._confirmation_store().get(
            session_id,
            proposal_result["request_ref"],
        )
        return record.state if record else None

    def test_acceptance_submits_pending_request_to_v3(self):
        session_id = "customer-v3-success"
        proposal = self._start_session_proposal(session_id)
        response = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"id": "v3-request-123", "status": "pending"},
        )

        with patch.dict(
            os.environ,
            {
                "WORKPILOT_API_BASE_URL": "https://workpilot.example",
                "WORKPILOT_AGENT_TOKEN": "test-token",
            },
        ), patch.object(
            workpilot_bridge.httpx,
            "post",
            return_value=response,
        ) as post:
            result = workpilot_bridge._run_workpilot_task_sync(
                self._reply_with_reference("Yes, I want this appointment.", proposal),
                session_id=session_id,
            )

        self.assertEqual(result["status"], "pending_business_confirmation")
        self.assertIn("pending business review", result["text"])
        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(
            args[0],
            "https://workpilot.example/api/v1/fetch-agent/repair-requests",
        )
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-token")
        self.assertEqual(
            kwargs["json"]["external_reference"],
            proposal["request_ref"],
        )

        state = self._session_state(session_id, proposal)
        self.assertEqual(state["pending_confirmation"]["v3_submission_status"], "submitted")
        self.assertEqual(state["pending_confirmation"]["v3_request_id"], "v3-request-123")
        self.assertEqual(state["pending_confirmation"]["v3_status"], "pending")
        self.assertFalse(state["pending_confirmation"]["booking_created"])

    def test_v3_submission_failure_remains_retryable(self):
        session_id = "customer-v3-retry"
        proposal = self._start_session_proposal(session_id)

        with patch.dict(
            os.environ,
            {
                "WORKPILOT_API_BASE_URL": "https://workpilot.example",
                "WORKPILOT_AGENT_TOKEN": "test-token",
            },
        ), patch.object(
            workpilot_bridge.httpx,
            "post",
            side_effect=workpilot_bridge.httpx.ConnectError("offline"),
        ) as post:
            result = workpilot_bridge._run_workpilot_task_sync(
                self._reply_with_reference("Yes, I want this appointment.", proposal),
                session_id=session_id,
            )

        self.assertEqual(result["status"], "pending_business_confirmation")
        self.assertIn("reply Yes", result["text"])
        post.assert_called_once()

        state = self._session_state(session_id, proposal)
        self.assertEqual(state["pending_confirmation"]["v3_submission_status"], "failed")
        self.assertFalse(state["pending_confirmation"]["booking_created"])

    def test_v3_retry_reuses_reference_and_does_not_resubmit_after_success(self):
        session_id = "customer-v3-idempotent-retry"
        proposal = self._start_session_proposal(session_id)
        response = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"id": "v3-request-retried", "status": "pending"},
        )

        with patch.dict(
            os.environ,
            {
                "WORKPILOT_API_BASE_URL": "https://workpilot.example",
                "WORKPILOT_AGENT_TOKEN": "test-token",
            },
        ), patch.object(
            workpilot_bridge.httpx,
            "post",
            side_effect=[
                workpilot_bridge.httpx.ConnectError("offline"),
                response,
            ],
        ) as post:
            first = workpilot_bridge._run_workpilot_task_sync(
                self._reply_with_reference("Yes, I want this appointment.", proposal),
                session_id=session_id,
            )
            second = workpilot_bridge._run_workpilot_task_sync(
                self._reply_with_reference("Yes, I want this appointment.", proposal),
                session_id=session_id,
            )
            third = workpilot_bridge._run_workpilot_task_sync(
                self._reply_with_reference("Yes, I want this appointment.", proposal),
                session_id=session_id,
            )

        self.assertIn("reply Yes", first["text"])
        self.assertIn("pending business review", second["text"])
        self.assertEqual(second["status"], "pending_business_confirmation")
        self.assertEqual(third["status"], "pending_business_confirmation")
        self.assertEqual(post.call_count, 2)
        self.assertEqual(
            post.call_args_list[0].kwargs["json"]["external_reference"],
            proposal["request_ref"],
        )
        self.assertEqual(
            post.call_args_list[1].kwargs["json"]["external_reference"],
            proposal["request_ref"],
        )

        state = self._session_state(session_id, proposal)
        self.assertEqual(state["pending_confirmation"]["v3_submission_status"], "submitted")
        self.assertEqual(state["pending_confirmation"]["v3_request_id"], "v3-request-retried")
        self.assertFalse(state["pending_confirmation"]["booking_created"])
    def test_acceptance_records_pending_confirmation_without_booking(self):
        proposal = self._start_session_proposal("customer-accept")
        reply = self._reply_with_reference("Yes, I want this appointment.", proposal)

        with patch.dict(
            os.environ,
            {"WORKPILOT_API_BASE_URL": "", "WORKPILOT_AGENT_TOKEN": ""},
        ):
            result = workpilot_bridge._run_workpilot_task_sync(
                reply,
                session_id="customer-accept",
            )
            retry = workpilot_bridge._run_workpilot_task_sync(
                reply,
                session_id="customer-accept",
            )

        self.assertEqual(result["status"], "pending_business_confirmation")
        self.assertIn("confirmation is saved in this chat", result["text"])
        self.assertIn("not connected to the business WorkPilot account", result["text"])
        self.assertIn("No WorkPilot repair request has been submitted", result["text"])
        self.assertIn("no appointment has been booked", result["text"].lower())
        self.assertIn("not connected to the business WorkPilot account", retry["text"])

        state = self._session_state("customer-accept", proposal)
        self.assertEqual(state["status"], "pending_business_confirmation")
        self.assertFalse(state["pending_confirmation"]["booking_created"])
        self.assertNotEqual(
            state["pending_confirmation"].get("v3_submission_status"),
            "submitting",
        )
        self.assertNotIn(
            "v3_submission_attempt_id",
            state["pending_confirmation"],
        )
    def test_exact_live_acceptance_message_records_pending_confirmation(self):
        session_id = "customer-live-acceptance"
        proposal = self._start_session_proposal(session_id)
        state = self._session_state(session_id, proposal)
        failed_reference = "WP-3907272073C5"
        state["request_ref"] = failed_reference
        self.store.create(session_id, failed_reference, state)

        result = workpilot_bridge._run_workpilot_task_sync(
            "Yes, I want this appointment. WP-3907272073C5",
            session_id=session_id,
        )

        self.assertEqual(result["status"], "pending_business_confirmation")
        self.assertEqual(result["request_ref"], failed_reference)
        self.assertIn("No appointment has been booked", result["text"])
        pending = self.store.get(session_id, failed_reference).state
        self.assertEqual(pending["status"], "pending_business_confirmation")
        self.assertFalse(pending["pending_confirmation"]["booking_created"])

    def test_bridge_recovers_request_after_store_restart(self):
        sender = "customer-restart-recovery"
        proposal = self._start_session_proposal(sender)
        original_ref = proposal["request_ref"]

        self.store.close()
        self.store = self._new_store()
        workpilot_bridge.configure_confirmation_store(self.store)

        accepted = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Yes, I want this appointment.", proposal),
            session_id=sender,
        )
        self.assertEqual(accepted["status"], "pending_business_confirmation")
        self.assertEqual(accepted["request_ref"], original_ref)
        self.assertFalse(
            self._session_state(sender, proposal)["pending_confirmation"]["booking_created"]
        )

    def test_expired_bridge_request_is_not_accepted_or_cancelled(self):
        sender = "customer-expired-request"
        proposal = self._start_session_proposal(sender)
        self.clock.current += timedelta(minutes=30)

        result = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Cancel my request.", proposal),
            session_id=sender,
        )

        self.assertEqual(result["status"], "request_context_not_found")
        self.assertNotIn("canceled this repair request", result["text"])
        self.assertNotIn("pending business confirmation", result["text"])

    def test_bridge_storage_errors_never_claim_success(self):
        sender_accept = "customer-accept-storage-failure"
        proposal_accept = self._start_session_proposal(sender_accept)
        with patch.object(
            self.store,
            "transition",
            side_effect=ConfirmationStorageError("internal database details"),
        ):
            accepted = workpilot_bridge._run_workpilot_task_sync(
                self._reply_with_reference("Yes, I want this appointment.", proposal_accept),
                session_id=sender_accept,
            )
        self.assertEqual(accepted["status"], "storage_unavailable")
        self.assertNotIn("pending business confirmation", accepted["text"])
        self.assertNotIn("internal database details", accepted["text"])
        self.assertEqual(
            self._session_state(sender_accept, proposal_accept)["status"],
            "awaiting_customer_decision",
        )

        sender_cancel = "customer-cancel-storage-failure"
        proposal_cancel = self._start_session_proposal(sender_cancel)
        with patch.object(
            self.store,
            "transition",
            side_effect=ConfirmationStorageError("internal database details"),
        ):
            canceled = workpilot_bridge._run_workpilot_task_sync(
                self._reply_with_reference("Cancel my request.", proposal_cancel),
                session_id=sender_cancel,
            )
        self.assertEqual(canceled["status"], "storage_unavailable")
        self.assertNotIn("canceled this repair request", canceled["text"])
        self.assertEqual(
            self._session_state(sender_cancel, proposal_cancel)["status"],
            "awaiting_customer_decision",
        )

    def test_proposal_is_not_followup_capable_when_initial_store_write_fails(self):
        with patch.object(
            self.store,
            "create",
            side_effect=ConfirmationStorageError("private path and sqlite details"),
        ):
            result = workpilot_bridge._run_workpilot_task_sync(
                "The washer is not draining at 12 Example Street.",
                session_id="customer-initial-write-failure",
                completion=self.completion_for(
                    {
                        "service": "washing_machine",
                        "issue": "Washer is not draining",
                        "location": "12 Example Street",
                        "preferred_time": f"{(date.today() + timedelta(days=1)).isoformat()}T10:00",
                    }
                ),
            )

        self.assertEqual(result["status"], "storage_unavailable")
        self.assertNotIn("proposal", result)
        self.assertNotIn("request_ref", result)
        self.assertNotIn("Reply 'Yes, I want this appointment'", result["text"])
        self.assertNotIn("private path", result["text"])

    def test_concurrent_bridge_accept_and_cancel_leave_request_cancelled(self):
        sender = "customer-accept-cancel-race"
        proposal = self._start_session_proposal(sender)
        barrier = threading.Barrier(2)

        def act(message: str) -> dict:
            barrier.wait(timeout=3)
            return workpilot_bridge._run_workpilot_task_sync(
                self._reply_with_reference(message, proposal),
                session_id=sender,
            )

        with ThreadPoolExecutor(max_workers=2) as executor:
            accept_future = executor.submit(act, "Yes, I want this appointment.")
            cancel_future = executor.submit(act, "Cancel my request.")
            accepted = accept_future.result(timeout=5)
            canceled = cancel_future.result(timeout=5)

        self.assertIn(
            accepted["status"],
            {"pending_business_confirmation", "cancelled"},
        )
        self.assertEqual(canceled["status"], "cancelled")
        final = self._session_state(sender, proposal)
        self.assertEqual(final["status"], "cancelled")
        self.assertIsNone(final["pending_confirmation"])
        self.assertFalse(proposal["proposal"]["booking_created"])

    def test_agent_chat_protocol_content_to_bridge_acceptance_path(self):
        sender = "agent1q-live-path-sender"
        completion = self.completion_for(
            {
                "service": "washing_machine",
                "issue": "Washer is not draining",
                "location": "12 Example Street",
                "preferred_time": f"{(date.today() + timedelta(days=1)).isoformat()}T10:00",
            }
        )
        text_content = lambda text: [SimpleNamespace(type="text", text=text)]
        with (
            patch.object(workpilot_bridge, "complete_sync", completion),
            patch.object(workpilot_bridge.secrets, "token_hex", return_value="5434C20D40F1"),
            self.assertLogs("shipmas.fetch_agent", level="INFO") as agent_logs,
            self.assertLogs("workpilot.confirmation", level="INFO") as bridge_logs,
        ):
            proposal_reply = asyncio.run(
                agent.handle_workpilot_chat_message(
                    text_content("The washer is not draining at 12 Example Street."), sender
                )
            )
            request_ref = re.search(r"WP-[A-F0-9]{12}", proposal_reply).group(0)
            self.assertEqual(request_ref, "WP-5434C20D40F1")
            self.assertEqual(
                workpilot_bridge.classify_reply("Context: Yes, I want this appointment WP-5434C20D40F1"),
                "accept",
            )
            acceptance_reply = asyncio.run(
                agent.handle_workpilot_chat_message(
                    text_content("Context: Yes, I want this appointment WP-5434C20D40F1"), sender
                )
            )

        self.assertIn("status: pending_business_confirmation", acceptance_reply)
        self.assertIn("No appointment has been booked", acceptance_reply)
        state = self._session_state(
            sender,
            {"request_ref": request_ref},
        )
        self.assertEqual(state["status"], "pending_business_confirmation")
        self.assertFalse(state["pending_confirmation"]["booking_created"])

        sender_fp = workpilot_bridge.confirmation_diagnostic_fields(sender, "")["sender_fp"]
        agent_events = "\n".join(agent_logs.output)
        bridge_events = "\n".join(bridge_logs.output)
        self.assertIn(f"sender_fp={sender_fp}", agent_events)
        self.assertIn(f"sender_fp={sender_fp}", bridge_events)
        self.assertIn("event=proposal_state_stored", bridge_events)
        self.assertIn("event=pending_state_lookup", bridge_events)
        self.assertIn(f"request_ref={request_ref}", bridge_events)
        self.assertIn("matched=True", bridge_events)
        self.assertIn("intent=accept", bridge_events)
        self.assertIn("classifier_branch=accept_phrase_suffix", bridge_events)
        self.assertIn("normalized_shape=[redacted] yes i want this appointment", bridge_events)
        self.assertIn("message_chars=53", bridge_events)
        self.assertIn("normalized_shape=[redacted] yes i want this appointment", agent_events)
        self.assertIn("state_status=awaiting_customer_decision", bridge_events)
        self.assertIn("result_status=pending_business_confirmation", bridge_events)
        self.assertIn(f"pid={os.getpid()}", agent_events + bridge_events)
        self.assertIn("request_ref=missing", agent_events)
        self.assertIn("storage_backend=SQLiteConfirmationStore", agent_events)
        self.assertIn("storage_backend=SQLiteConfirmationStore", bridge_events)
        self.assertNotIn(sender, agent_events + bridge_events)

    def test_yes_please_confirm_variation_is_accepted_but_unrelated_question_is_not(self):
        proposal = self._start_session_proposal("customer-confirm-variation")
        result = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Yes, please confirm.", proposal),
            session_id="customer-confirm-variation",
        )
        self.assertEqual(result["status"], "pending_business_confirmation")

        unrelated_proposal = self._start_session_proposal("customer-unrelated-confirm")
        unrelated = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Can you confirm whether this time is available?", unrelated_proposal),
            session_id="customer-unrelated-confirm",
        )
        self.assertEqual(unrelated["status"], "needs_clarification")
        self.assertEqual(
            self._session_state("customer-unrelated-confirm", unrelated_proposal)["status"],
            "awaiting_customer_decision",
        )

    def test_acceptance_with_zero_width_chat_formatting_is_recognized(self):
        self.assertEqual(
            workpilot_bridge.classify_reply(
                "Yes, I want this appoint\u200bment. WP-C8D6499D763B"
            ),
            "accept",
        )

    def test_acceptance_with_unicode_combining_format_mark_is_recognized(self):
        message = "Yes, I want this appoint\ufe0fment WP-5434C20D40F1"
        self.assertEqual(workpilot_bridge.classify_reply(message), "accept")
        diagnostic = workpilot_bridge.intent_diagnostic(message)
        self.assertEqual(diagnostic["normalized_shape"], "yes i want this appointment")

    def test_normalized_acceptance_phrase_with_live_prefix_is_recognized(self):
        self.assertEqual(
            workpilot_bridge.classify_reply_with_branch(
                "Context: Yes, I want this appointment"
            ),
            ("accept", "accept_phrase_suffix"),
        )

    def test_explicitly_negated_acceptance_remains_unclear(self):
        self.assertIsNone(
            workpilot_bridge.classify_reply("No, yes I want this appointment")
        )

    def test_intent_diagnostics_redact_non_action_words(self):
        diagnostic = workpilot_bridge.intent_diagnostic(
            "Yes, I want this appointment for Alice at 12 Example Street WP-5434C20D40F1"
        )
        self.assertNotIn("Alice", diagnostic["normalized_shape"])
        self.assertNotIn("Example", diagnostic["normalized_shape"])
        self.assertIn("[redacted]", diagnostic["normalized_shape"])

    def test_another_time_shows_unique_future_simulated_options(self):
        proposal = self._start_session_proposal("customer-alternatives")
        result = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Show me another available time.", proposal), session_id="customer-alternatives"
        )

        self.assertEqual(result["status"], "awaiting_time_selection")
        self.assertIn("simulated schedule", result["text"])
        alternatives = self._session_state("customer-alternatives", proposal)["alternatives"]
        self.assertTrue(alternatives)
        self.assertEqual(len(alternatives), len(set(alternatives)))
        self.assertTrue(all(datetime.fromisoformat(slot) > datetime.now() for slot in alternatives))

        selected = alternatives[0]
        choice_result = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference(workpilot_bridge._display_slot(selected), proposal), session_id="customer-alternatives"
        )
        self.assertEqual(choice_result["status"], "awaiting_customer_decision")
        accepted = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Yes, I want this appointment.", proposal), session_id="customer-alternatives"
        )
        self.assertEqual(accepted["status"], "pending_business_confirmation")
        self.assertEqual(
            self._session_state("customer-alternatives", proposal)["pending_confirmation"]["requested_time"],
            selected,
        )

    def test_natural_date_and_weekday_selection_match_stored_alternatives(self):
        date_sender = "customer-natural-date-choice"
        date_proposal, date_alternatives = self._start_time_selection(date_sender)
        date_choice = date_alternatives[0]
        date_message = (
            "I prefer " + workpilot_bridge._display_slot(date_choice) + ". "
            + date_proposal["request_ref"]
        )
        date_result = workpilot_bridge._run_workpilot_task_sync(
            date_message, session_id=date_sender
        )
        self.assertEqual(date_result["status"], "awaiting_customer_decision")
        self.assertEqual(
            self._session_state(date_sender, date_proposal)["selected_time"],
            date_choice,
        )

        weekday_sender = "customer-weekday-choice"
        weekday_proposal, weekday_alternatives = self._start_time_selection(weekday_sender)
        weekday_choice = weekday_alternatives[0]
        weekday = datetime.fromisoformat(weekday_choice).strftime("%A")
        weekday_result = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference(f"{weekday} works for me.", weekday_proposal),
            session_id=weekday_sender,
        )
        self.assertEqual(weekday_result["status"], "awaiting_customer_decision")
        self.assertEqual(
            self._session_state(weekday_sender, weekday_proposal)["selected_time"],
            weekday_choice,
        )

    def test_copied_bullet_selection_matches_stored_alternative(self):
        sender = "customer-copied-bullet-choice"
        proposal, alternatives = self._start_time_selection(sender)
        selected = alternatives[0]
        copied_bullet = "- " + workpilot_bridge._display_slot(selected)
        result = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference(copied_bullet, proposal), session_id=sender
        )

        self.assertEqual(result["status"], "awaiting_customer_decision")
        self.assertEqual(self._session_state(sender, proposal)["selected_time"], selected)

    def test_ordinal_selection_recovers_after_restart_and_acceptance_is_idempotent(self):
        sender = "customer-ordinal-restart-choice"
        proposal, alternatives = self._start_time_selection(sender)
        selected = alternatives[1]

        self.store.close()
        self.store = self._new_store()
        workpilot_bridge.configure_confirmation_store(self.store)
        selection = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("I would like the second option.", proposal),
            session_id=sender,
        )
        self.assertEqual(selection["status"], "awaiting_customer_decision")
        self.assertEqual(self._session_state(sender, proposal)["selected_time"], selected)

        accept_message = self._reply_with_reference(
            "Yes, I want this appointment.", proposal
        )
        with patch.dict(
            os.environ,
            {
                "WORKPILOT_API_BASE_URL": "",
                "WORKPILOT_AGENT_TOKEN": "",
            },
        ):
            first_acceptance = workpilot_bridge._run_workpilot_task_sync(
                accept_message, session_id=sender
            )
            pending_record = self.store.get(sender, proposal["request_ref"])
            repeated_acceptance = workpilot_bridge._run_workpilot_task_sync(
                accept_message, session_id=sender
            )
            repeated_record = self.store.get(sender, proposal["request_ref"])

        self.assertEqual(first_acceptance["status"], "pending_business_confirmation")
        self.assertEqual(repeated_acceptance["status"], "pending_business_confirmation")
        self.assertEqual(repeated_record.version, pending_record.version)
        self.assertEqual(repeated_record.state["pending_confirmation"], pending_record.state["pending_confirmation"])
        self.assertFalse(repeated_record.state["pending_confirmation"]["booking_created"])

    def test_unlisted_expired_and_wrong_identity_selections_are_rejected(self):
        sender = "customer-invalid-slot-choice"
        proposal, alternatives = self._start_time_selection(sender)
        unlisted = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference(
                "December 31, 2099 at 10:00 AM", proposal
            ),
            session_id=sender,
        )
        premature_acceptance = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Yes, I want this appointment.", proposal),
            session_id=sender,
        )
        wrong_sender = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference(
                workpilot_bridge._display_slot(alternatives[0]), proposal
            ),
            session_id="different-customer",
        )
        wrong_reference = workpilot_bridge._run_workpilot_task_sync(
            "Friday, December 18, 2026 at 10:00 AM WP-ABCDEF123456",
            session_id=sender,
        )

        self.assertEqual(unlisted["status"], "needs_clarification")
        self.assertEqual(premature_acceptance["status"], "awaiting_time_selection")
        self.assertIn("choose one of the listed times", premature_acceptance["text"])
        self.assertEqual(wrong_sender["status"], "request_context_not_found")
        self.assertEqual(wrong_reference["status"], "request_context_not_found")
        self.assertEqual(
            self._session_state(sender, proposal)["status"], "awaiting_time_selection"
        )

        self.clock.current += timedelta(minutes=30)
        expired = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference(
                workpilot_bridge._display_slot(alternatives[0]), proposal
            ),
            session_id=sender,
        )
        self.assertEqual(expired["status"], "request_context_not_found")

    def test_alternative_that_passes_before_selection_is_rejected_atomically(self):
        sender = "customer-past-alternative-choice"
        proposal, alternatives = self._start_time_selection(sender)
        selected = alternatives[0]
        frozen_after_slot = datetime.fromisoformat(selected) + timedelta(seconds=1)

        with patch.object(
            workpilot_bridge, "_current_datetime", return_value=frozen_after_slot
        ):
            result = workpilot_bridge._run_workpilot_task_sync(
                self._reply_with_reference(
                    workpilot_bridge._display_slot(selected), proposal
                ),
                session_id=sender,
            )

        self.assertEqual(result["status"], "alternative_time_expired")
        state = self._session_state(sender, proposal)
        self.assertEqual(state["status"], "awaiting_time_selection")
        self.assertIn(selected, state["alternatives"])
        self.assertIsNone(state["pending_confirmation"])

    def test_removed_schedule_slot_is_rejected_before_and_after_restart(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                sender = f"customer-removed-slot-{restart}"
                self.schedule_source.write_bytes(self.schedule_template)
                workpilot_bridge.activate_schedule_from_source(
                    self.store,
                    source_path=self.schedule_source,
                    artifact_dir=self.db_path.parent / "schedule-snapshots",
                )
                proposal, alternatives = self._start_time_selection(sender)
                selected = alternatives[0]
                before = self.store.get(sender, proposal["request_ref"])
                if restart:
                    self.store.close()
                schedule_doc = json.loads(self.schedule_source.read_text(encoding="utf-8"))
                for slot in schedule_doc["slots"]:
                    slot["services"] = [
                        service for service in slot["services"]
                        if service != "washing_machine"
                    ]
                schedule_doc["slots"] = [
                    slot for slot in schedule_doc["slots"] if slot["services"]
                ]
                self.schedule_source.write_text(
                    json.dumps(schedule_doc), encoding="utf-8"
                )
                if restart:
                    self.store = self._new_store()
                    workpilot_bridge.configure_confirmation_store(self.store)
                workpilot_bridge.activate_schedule_from_source(
                    self.store,
                    source_path=self.schedule_source,
                    artifact_dir=self.db_path.parent / "schedule-snapshots",
                )
                result = workpilot_bridge._run_workpilot_task_sync(
                    self._reply_with_reference(
                        workpilot_bridge._display_slot(selected), proposal
                    ),
                    session_id=sender,
                )

                self.assertEqual(result["status"], "alternative_time_unavailable")
                self.assertIn("no longer available", result["text"])
                state = self._session_state(sender, proposal)
                self.assertEqual(state["status"], "awaiting_time_selection")
                self.assertIn(selected, state["alternatives"])
                self.assertIsNone(state["pending_confirmation"])
                after = self.store.get(sender, proposal["request_ref"])
                self.assertEqual(after.version, before.version)
                self.assertEqual(after.state, before.state)

    def test_schedule_version_change_before_selection_transition_is_rejected(self):
        sender = "customer-stale-schedule-selection"
        proposal, alternatives = self._start_time_selection(sender)
        before = self.store.get(sender, proposal["request_ref"])
        snapshot = workpilot_bridge._active_schedule_snapshot(self.store)
        activate_then_transition = self.store.transition

        def activate_new_version(*args, **kwargs):
            self.store.activate_schedule_version("f" * 64)
            return activate_then_transition(*args, **kwargs)

        with (
            patch.object(workpilot_bridge, "_active_schedule_snapshot", return_value=snapshot),
            patch.object(self.store, "transition", side_effect=activate_new_version),
        ):
            result = workpilot_bridge._run_workpilot_task_sync(
                self._reply_with_reference(
                    workpilot_bridge._display_slot(alternatives[0]), proposal
                ),
                session_id=sender,
            )

        after = self.store.get(sender, proposal["request_ref"])
        self.assertEqual(result["status"], "schedule_changed")
        self.assertEqual(after.state, before.state)
        self.assertEqual(after.version, before.version)
        self.assertEqual(after.expires_at, before.expires_at)

    def test_schedule_version_change_before_alternative_generation_is_rejected(self):
        sender = "customer-stale-schedule-alternatives"
        proposal = self._start_session_proposal(sender)
        before = self.store.get(sender, proposal["request_ref"])
        snapshot = workpilot_bridge._active_schedule_snapshot(self.store)
        original_transition = self.store.transition

        def activate_before_transition(*args, **kwargs):
            self.store.activate_schedule_version("d" * 64)
            return original_transition(*args, **kwargs)

        with (
            patch.object(workpilot_bridge, "_active_schedule_snapshot", return_value=snapshot),
            patch.object(self.store, "transition", side_effect=activate_before_transition),
        ):
            result = workpilot_bridge._run_workpilot_task_sync(
                self._reply_with_reference("Show me another available time", proposal),
                session_id=sender,
            )

        after = self.store.get(sender, proposal["request_ref"])
        self.assertEqual(result["status"], "schedule_changed")
        self.assertEqual(after.state, before.state)
        self.assertEqual(after.version, before.version)

    def test_schedule_version_change_before_acceptance_is_rejected(self):
        sender = "customer-stale-schedule-acceptance"
        proposal, alternatives = self._start_time_selection(sender)
        selected = alternatives[0]
        selected_reply = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference(
                workpilot_bridge._display_slot(selected), proposal
            ),
            session_id=sender,
        )
        self.assertEqual(selected_reply["status"], "awaiting_customer_decision")
        before = self.store.get(sender, proposal["request_ref"])
        snapshot = workpilot_bridge._active_schedule_snapshot(self.store)
        original_transition = self.store.transition

        def activate_before_transition(*args, **kwargs):
            self.store.activate_schedule_version("c" * 64)
            return original_transition(*args, **kwargs)

        with (
            patch.object(workpilot_bridge, "_active_schedule_snapshot", return_value=snapshot),
            patch.object(self.store, "transition", side_effect=activate_before_transition),
        ):
            result = workpilot_bridge._run_workpilot_task_sync(
                self._reply_with_reference("Yes, I want this appointment", proposal),
                session_id=sender,
            )

        after = self.store.get(sender, proposal["request_ref"])
        self.assertEqual(result["status"], "schedule_changed")
        self.assertEqual(after.state, before.state)
        self.assertEqual(after.version, before.version)
        self.assertIsNone(after.state["pending_confirmation"])

    def test_schedule_version_change_before_proposal_persistence_is_rejected(self):
        sender = "customer-stale-schedule-proposal"
        count_before = self.store.count_active()
        snapshot = workpilot_bridge._active_schedule_snapshot(self.store)
        original_create = self.store.create

        def activate_before_create(*args, **kwargs):
            self.store.activate_schedule_version("e" * 64)
            return original_create(*args, **kwargs)

        with (
            patch.object(workpilot_bridge, "_active_schedule_snapshot", return_value=snapshot),
            patch.object(self.store, "create", side_effect=activate_before_create),
        ):
            result = workpilot_bridge._run_workpilot_task_sync(
                "The washer is not draining at 12 Example Street.",
                session_id=sender,
                completion=self.completion_for(
                    {
                        "service": "washing_machine",
                        "issue": "Washer is not draining",
                        "location": "12 Example Street",
                        "preferred_time": f"{(date.today() + timedelta(days=1)).isoformat()}T10:00",
                    }
                ),
            )

        self.assertEqual(result["status"], "schedule_changed")
        self.assertEqual(self.store.count_active(), count_before)

    def test_hash_mismatched_schedule_fails_closed_but_cancellation_stays_available(self):
        sender = "customer-hash-mismatch"
        proposal, alternatives = self._start_time_selection(sender)
        version = self.store.active_schedule_version()
        artifact = self.db_path.parent / "schedule-snapshots" / f"{version}.json"
        artifact.write_text("{}", encoding="utf-8")

        before = self.store.get(sender, proposal["request_ref"])
        rejected = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference(
                workpilot_bridge._display_slot(alternatives[0]), proposal
            ),
            session_id=sender,
        )
        after = self.store.get(sender, proposal["request_ref"])
        self.assertEqual(rejected["status"], "availability_unavailable")
        self.assertEqual(after.state, before.state)
        self.assertEqual(after.version, before.version)

        canceled = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Cancel my request", proposal),
            session_id=sender,
        )
        self.assertEqual(canceled["status"], "cancelled")
        self.assertEqual(
            self._session_state(sender, proposal)["status"], "cancelled"
        )

    def test_missing_schedule_deactivates_version_and_blocks_proposal_persistence(self):
        sender = "customer-missing-schedule"
        self.schedule_source.unlink()
        self.assertIsNone(
            workpilot_bridge.activate_schedule_from_source(
                self.store,
                source_path=self.schedule_source,
                artifact_dir=self.db_path.parent / "schedule-snapshots",
            )
        )
        self.assertIsNone(self.store.active_schedule_version())
        result = workpilot_bridge._run_workpilot_task_sync(
            "The washer is not draining at 12 Example Street.",
            session_id=sender,
            completion=self.completion_for(
                {
                    "service": "washing_machine",
                    "issue": "Washer is not draining",
                    "location": "12 Example Street",
                    "preferred_time": f"{(date.today() + timedelta(days=1)).isoformat()}T10:00",
                }
            ),
        )
        self.assertEqual(result["status"], "availability_unavailable")
        self.assertEqual(self.store.count_active(), 0)

    def test_failed_atomic_schedule_publish_never_activates_new_version(self):
        original_version = self.store.active_schedule_version()
        schedule_doc = json.loads(self.schedule_source.read_text(encoding="utf-8"))
        schedule_doc["label"] = "updated simulated schedule"
        self.schedule_source.write_text(json.dumps(schedule_doc), encoding="utf-8")

        with patch.object(
            availability_module,
            "_atomic_replace",
            side_effect=OSError("simulated publication failure"),
        ):
            result_version = workpilot_bridge.activate_schedule_from_source(
                self.store,
                source_path=self.schedule_source,
                artifact_dir=self.db_path.parent / "schedule-snapshots",
            )

        self.assertIsNone(result_version)
        self.assertIsNone(self.store.active_schedule_version())
        self.assertNotEqual(self.store.active_schedule_version(), original_version)

    def test_acceptance_fails_closed_when_active_artifact_is_corrupt(self):
        sender = "customer-corrupt-schedule-acceptance"
        proposal = self._start_session_proposal(sender)
        version = self.store.active_schedule_version()
        artifact = self.db_path.parent / "schedule-snapshots" / f"{version}.json"
        artifact.write_text("{malformed", encoding="utf-8")
        before = self.store.get(sender, proposal["request_ref"])

        result = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Yes, I want this appointment", proposal),
            session_id=sender,
        )

        after = self.store.get(sender, proposal["request_ref"])
        self.assertEqual(result["status"], "availability_unavailable")
        self.assertEqual(after.state, before.state)
        self.assertEqual(after.version, before.version)
        self.assertIsNone(after.state["pending_confirmation"])

    def test_acceptance_after_selected_slot_passes_is_not_recorded(self):
        sender = "customer-past-selected-acceptance"
        proposal, alternatives = self._start_time_selection(sender)
        selected = alternatives[0]
        selection = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference(
                workpilot_bridge._display_slot(selected), proposal
            ),
            session_id=sender,
        )
        self.assertEqual(selection["status"], "awaiting_customer_decision")

        frozen_after_slot = datetime.fromisoformat(selected) + timedelta(seconds=1)
        with patch.object(
            workpilot_bridge, "_current_datetime", return_value=frozen_after_slot
        ):
            accepted = workpilot_bridge._run_workpilot_task_sync(
                self._reply_with_reference(
                    "Yes, I want this appointment.", proposal
                ),
                session_id=sender,
            )

        self.assertEqual(accepted["status"], "time_unavailable")
        self.assertIn("time has passed", accepted["text"])
        state = self._session_state(sender, proposal)
        self.assertEqual(state["status"], "awaiting_customer_decision")
        self.assertIsNone(state["pending_confirmation"])

    def test_ordinal_outside_stored_options_is_rejected(self):
        sender = "customer-out-of-range-ordinal"
        proposal, alternatives = self._start_time_selection(sender)
        self.assertGreaterEqual(len(alternatives), 2)
        self.store.transition(
            sender,
            proposal["request_ref"],
            lambda current: workpilot_bridge.TransitionDecision(
                {**current, "alternatives": current["alternatives"][:1]}
            ),
        )

        result = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("I would like the second option", proposal),
            session_id=sender,
        )

        self.assertEqual(result["status"], "needs_clarification")
        state = self._session_state(sender, proposal)
        self.assertEqual(state["status"], "awaiting_time_selection")
        self.assertEqual(state["alternatives"], alternatives[:1])

    def test_ambiguous_weekday_is_rejected_without_changing_state(self):
        sender = "customer-ambiguous-weekday"
        proposal, alternatives = self._start_time_selection(sender)
        first = datetime.fromisoformat(alternatives[0])
        second_same_weekday = (first + timedelta(days=7)).isoformat(timespec="minutes")
        ambiguous_options = [alternatives[0], second_same_weekday]
        self.store.transition(
            sender,
            proposal["request_ref"],
            lambda current: workpilot_bridge.TransitionDecision(
                {**current, "alternatives": ambiguous_options}
            ),
        )

        result = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference(
                f"{first.strftime('%A')} works for me.", proposal
            ),
            session_id=sender,
        )

        self.assertEqual(result["status"], "needs_clarification")
        state = self._session_state(sender, proposal)
        self.assertEqual(state["status"], "awaiting_time_selection")
        self.assertEqual(state["alternatives"], ambiguous_options)

    def test_selection_racing_with_cancellation_cannot_revive_request(self):
        for first_message, second_message in (
            ("selection", "cancel"),
            ("cancel", "selection"),
        ):
            with self.subTest(first=first_message):
                sender = f"customer-selection-cancel-race-{first_message}"
                proposal, alternatives = self._start_time_selection(sender)
                selection_text = self._reply_with_reference(
                    workpilot_bridge._display_slot(alternatives[0]), proposal
                )
                cancel_text = self._reply_with_reference("Cancel my request", proposal)
                first_result, second_result = self._run_bridge_race_in_order(
                    sender,
                    selection_text if first_message == "selection" else cancel_text,
                    cancel_text if first_message == "selection" else selection_text,
                )
                state = self._session_state(sender, proposal)
                self.assertEqual(state["status"], "cancelled")
                self.assertIsNone(state["pending_confirmation"])
                if first_message == "cancel":
                    self.assertEqual(first_result["status"], "cancelled")
                    self.assertNotEqual(second_result["status"], "awaiting_customer_decision")
                else:
                    self.assertEqual(first_result["status"], "awaiting_customer_decision")
                    self.assertEqual(second_result["status"], "cancelled")

    def test_selection_racing_with_acceptance_requires_committed_valid_selection(self):
        for first_message, second_message in (
            ("selection", "accept"),
            ("accept", "selection"),
        ):
            with self.subTest(first=first_message):
                sender = f"customer-selection-accept-race-{first_message}"
                proposal, alternatives = self._start_time_selection(sender)
                selected = alternatives[0]
                selection_text = self._reply_with_reference(
                    workpilot_bridge._display_slot(selected), proposal
                )
                accept_text = self._reply_with_reference(
                    "Yes, I want this appointment", proposal
                )
                first_result, second_result = self._run_bridge_race_in_order(
                    sender,
                    selection_text if first_message == "selection" else accept_text,
                    accept_text if first_message == "selection" else selection_text,
                )
                state = self._session_state(sender, proposal)
                self.assertEqual(state["selected_time"], selected)
                if first_message == "selection":
                    self.assertEqual(state["status"], "pending_business_confirmation")
                    self.assertEqual(
                        state["pending_confirmation"]["requested_time"], selected
                    )
                    self.assertFalse(state["pending_confirmation"]["booking_created"])
                else:
                    self.assertEqual(state["status"], "awaiting_customer_decision")
                    self.assertIsNone(state["pending_confirmation"])

    def test_cancel_acknowledges_and_blocks_later_acceptance(self):
        proposal = self._start_session_proposal("customer-cancel")
        canceled = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Cancel my request.", proposal), session_id="customer-cancel"
        )
        accepted = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Yes, I want this appointment.", proposal), session_id="customer-cancel"
        )

        self.assertEqual(canceled["status"], "cancelled")
        self.assertIn("I’ve canceled this repair request", canceled["text"])
        self.assertIn(proposal["request_ref"], canceled["text"])
        self.assertEqual(accepted["status"], "cancelled")
        self.assertNotIn("pending business confirmation", accepted["text"])
        state = self._session_state("customer-cancel", proposal)
        self.assertEqual(state["status"], "cancelled")
        self.assertIsNone(state["pending_confirmation"])

    def test_unclear_reply_asks_for_clarification_without_changing_request(self):
        proposal = self._start_session_proposal("customer-unclear")
        result = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Maybe later.", proposal), session_id="customer-unclear"
        )

        self.assertEqual(result["status"], "needs_clarification")
        self.assertIn("Reply 'Yes, I want this appointment'", result["text"])
        self.assertEqual(
            self._session_state("customer-unclear", proposal)["status"],
            "awaiting_customer_decision",
        )

    def test_separate_customer_sessions_keep_separate_requests(self):
        proposal_one = self._start_session_proposal("shared-sender")
        proposal_two = self._start_session_proposal(
            "shared-sender", f"{(date.today() + timedelta(days=1)).isoformat()}T14:00"
        )
        workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Yes, I want this appointment.", proposal_one), session_id="shared-sender"
        )
        workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Show me another available time.", proposal_two), session_id="shared-sender"
        )

        first = self._session_state("shared-sender", proposal_one)
        second = self._session_state("shared-sender", proposal_two)
        self.assertEqual(first["status"], "pending_business_confirmation")
        self.assertEqual(first["proposal"]["request"]["preferred_time"], f"{(date.today() + timedelta(days=1)).isoformat()}T10:00")
        self.assertEqual(second["status"], "awaiting_time_selection")
        self.assertEqual(second["proposal"]["request"]["preferred_time"], f"{(date.today() + timedelta(days=1)).isoformat()}T14:00")

    def test_action_without_session_context_does_not_accept_any_request(self):
        proposal = self._start_session_proposal("customer-isolated")
        result = workpilot_bridge._run_workpilot_task_sync(
            self._reply_with_reference("Yes, I want this appointment.", proposal)
        )

        self.assertEqual(result["status"], "needs_clarification")
        self.assertNotEqual(
            self._session_state("customer-isolated", proposal)["status"],
            "pending_business_confirmation",
        )

    def test_action_without_request_reference_does_not_change_active_request(self):
        proposal = self._start_session_proposal("shared-sender")
        result = workpilot_bridge._run_workpilot_task_sync(
            "Yes, I want this appointment.", session_id="shared-sender"
        )

        self.assertEqual(result["status"], "needs_clarification")
        self.assertIn("include the request reference", result["text"])
        self.assertEqual(
            self._session_state("shared-sender", proposal)["status"],
            "awaiting_customer_decision",
        )

    def test_request_reference_is_scoped_to_authenticated_sender(self):
        proposal = self._start_session_proposal("sender-one")
        with self.assertLogs("workpilot.confirmation", level="INFO") as logs:
            result = workpilot_bridge._run_workpilot_task_sync(
                self._reply_with_reference("Cancel my request.", proposal),
                session_id="sender-two",
            )

        self.assertEqual(result["status"], "request_context_not_found")
        self.assertIn("couldn’t find an active repair request", result["text"])
        self.assertEqual(self._session_state("sender-one", proposal)["status"], "awaiting_customer_decision")
        self.assertIn("matched=False", "\n".join(logs.output))
        self.assertNotIn("sender-one", "\n".join(logs.output))
        self.assertNotIn("sender-two", "\n".join(logs.output))

    def test_missing_details_can_be_completed_with_the_same_request_reference(self):
        reference = workpilot_bridge._run_workpilot_task_sync(
            "A plumbing repair is needed.",
            session_id="customer-details",
            completion=self.completion_for(
                {"service": "plumbing", "issue": "Leaking tap", "location": "", "preferred_time": ""}
            ),
        )
        follow_up = workpilot_bridge._run_workpilot_task_sync(
            f"12 Example Street, tomorrow at 10 AM ({reference['request_ref']})",
            session_id="customer-details",
            completion=self.completion_for(
                {
                    "service": "plumbing",
                    "issue": "Leaking tap",
                    "location": "12 Example Street",
                    "preferred_time": f"{(date.today() + timedelta(days=1)).isoformat()}T10:00",
                }
            ),
        )

        self.assertEqual(follow_up["proposal"]["status"], "ready_for_review")
        self.assertEqual(follow_up["request_ref"], reference["request_ref"])
        self.assertEqual(follow_up["proposal"]["request"]["location"], "12 Example Street")

    def test_missing_fields_are_preserved_as_follow_up_details(self):
        result = workpilot_bridge._run_workpilot_task_sync(
            "A plumbing repair is needed.",
            completion=self.completion_for(
                {
                    "service": "plumbing repair",
                    "issue": "Leaking tap",
                    "location": "",
                    "preferred_time": "",
                }
            ),
        )
        proposal = result["proposal"]

        self.assertEqual(proposal["status"], "needs_details")
        self.assertEqual(proposal["request"]["service"], "plumbing")
        self.assertEqual(proposal["request"]["missing_details"], ["location", "preferred_time"])
        self.assertEqual(proposal["quotation"]["minimum"], 500)
        self.assertFalse(proposal["booking_created"])

    def test_malformed_extraction_fails_closed(self):
        with self.assertRaises(ValueError):
            workpilot_bridge._decode_extraction("not JSON")

    def test_fetch_query_path_uses_bridge_without_sending_telemetry(self):
        completion = self.completion_for(
            {
                "service": "air_conditioner",
                "issue": "Unit is not cooling",
                "location": "8 Example Road",
                "preferred_time": "2026-12-14T14:00",
            }
        )
        with (
            patch.object(workpilot_bridge, "complete_sync", completion),
            patch.object(agent, "track_shipmas_user") as telemetry,
        ):
            reply = asyncio.run(
                agent.handle_user_query(
                    "AC not cooling at 8 Example Road, Dec 14 2 PM",
                    sender="offline-test-sender",
                    worker=workpilot_bridge.run_workpilot_task,
                    track_usage=False,
                )
            )

        self.assertIn("WorkPilot Repair Proposal", reply)
        self.assertIn("No appointment has been booked", reply)
        self.assertIn("Prices and availability are simulated", reply)
        self.assertNotIn('"booking_created"', reply)
        self.assertIn("status: ready_for_review", reply)
        telemetry.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
