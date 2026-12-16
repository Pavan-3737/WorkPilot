"""Focused persistence tests for the SQLite confirmation store."""

from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from confirmation_store import (
    ConfirmationCapacityError,
    ConfirmationConfigurationError,
    ConfirmationNotFoundError,
    ConfirmationStorageError,
    DuplicateConfirmationError,
    SQLiteConfirmationStore,
    ScheduleVersionConflictError,
    TransitionDecision,
    confirmation_database_path,
    create_store_from_environment,
)

TEST_HMAC_KEY = b"unit-test-confirmation-storage-key-0001"
REQUEST_REF = "WP-ABCDEF123456"


class MutableClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current


class SQLiteConfirmationStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "confirmation.sqlite3"
        self.clock = MutableClock(datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc))
        self.store = self.make_store()

    def tearDown(self) -> None:
        self.store.close()
        self.temp_dir.cleanup()

    def make_store(self, **overrides) -> SQLiteConfirmationStore:
        options = {
            "db_path": self.db_path,
            "hmac_key": TEST_HMAC_KEY,
            "clock": self.clock,
        }
        options.update(overrides)
        return SQLiteConfirmationStore(**options)

    @staticmethod
    def sample_state(status: str = "awaiting_customer_decision") -> dict:
        return {
            "status": status,
            "request_ref": REQUEST_REF,
            "proposal": {
                "status": "ready_for_review",
                "request": {"service": "washing_machine", "location": "Example Street"},
            },
            "alternatives": [],
            "pending_confirmation": None,
        }

    def test_create_and_read_record(self) -> None:
        created = self.store.create("agent1q-customer-a", REQUEST_REF, self.sample_state())

        self.assertEqual(created.request_ref, REQUEST_REF)
        self.assertEqual(created.state, self.sample_state())
        self.assertEqual(created.version, 1)
        self.assertEqual(created.created_at, self.clock.current)
        self.assertEqual(created.expires_at, self.clock.current + timedelta(minutes=30))
        self.assertEqual(
            self.store.get("agent1q-customer-a", REQUEST_REF),
            created,
        )
        self.assertEqual(self.store.count_active(), 1)

    def test_sender_and_reference_are_both_required_for_isolation(self) -> None:
        other_ref = "WP-123456ABCDEF"
        self.store.create("agent1q-customer-a", REQUEST_REF, self.sample_state())
        self.store.create("agent1q-customer-b", REQUEST_REF, self.sample_state())
        self.store.create("agent1q-customer-a", other_ref, self.sample_state())

        self.assertIsNotNone(self.store.get("agent1q-customer-a", REQUEST_REF))
        self.assertIsNotNone(self.store.get("agent1q-customer-b", REQUEST_REF))
        self.assertIsNotNone(self.store.get("agent1q-customer-a", other_ref))
        self.assertIsNone(self.store.get("agent1q-customer-b", other_ref))

        connection = sqlite3.connect(self.db_path)
        try:
            rows = connection.execute(
                "SELECT sender_key, request_ref FROM confirmation_requests"
            ).fetchall()
        finally:
            connection.close()
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(len(sender_key) == 64 for sender_key, _ in rows))
        self.assertTrue(
            all("agent1q-customer" not in sender_key for sender_key, _ in rows)
        )

    def test_duplicate_live_sender_reference_is_rejected(self) -> None:
        self.store.create("agent1q-customer-a", REQUEST_REF, self.sample_state())

        with self.assertRaises(DuplicateConfirmationError):
            self.store.create("agent1q-customer-a", REQUEST_REF, self.sample_state())

    def test_expiry_uses_utc_and_reads_do_not_extend_it(self) -> None:
        created = self.store.create("agent1q-customer-a", REQUEST_REF, self.sample_state())
        self.clock.current += timedelta(minutes=29, seconds=59)
        self.assertIsNotNone(self.store.get("agent1q-customer-a", REQUEST_REF))

        self.clock.current = created.expires_at
        self.assertIsNone(self.store.get("agent1q-customer-a", REQUEST_REF))
        self.assertEqual(self.store.count_active(), 0)
        self.assertEqual(self.store.prune_expired(), 1)

    def test_state_transition_refreshes_expiry(self) -> None:
        self.store.create("agent1q-customer-a", REQUEST_REF, self.sample_state())
        self.clock.current += timedelta(minutes=10)
        result = self.store.transition(
            "agent1q-customer-a",
            REQUEST_REF,
            lambda current: TransitionDecision(
                {**current, "status": "pending_business_confirmation"},
                value="accepted",
            ),
        )

        self.assertTrue(result.changed)
        self.assertEqual(result.value, "accepted")
        self.assertEqual(result.record.version, 2)
        self.assertEqual(
            result.record.expires_at,
            self.clock.current + timedelta(minutes=30),
        )

    def test_noop_transition_does_not_change_version_or_expiry(self) -> None:
        created = self.store.create("agent1q-customer-a", REQUEST_REF, self.sample_state())
        self.clock.current += timedelta(minutes=5)
        result = self.store.transition(
            "agent1q-customer-a",
            REQUEST_REF,
            lambda current: TransitionDecision(None, value="already handled"),
        )

        self.assertFalse(result.changed)
        self.assertEqual(result.value, "already handled")
        self.assertEqual(result.record.version, created.version)
        self.assertEqual(result.record.expires_at, created.expires_at)

    def test_restart_recovers_unexpired_record_with_same_key(self) -> None:
        self.store.create("agent1q-customer-a", REQUEST_REF, self.sample_state())
        self.store.close()
        reopened = self.make_store()
        try:
            recovered = reopened.get("agent1q-customer-a", REQUEST_REF)
            self.assertIsNotNone(recovered)
            self.assertEqual(recovered.state, self.sample_state())
            self.assertEqual(recovered.version, 1)
            self.assertIsNone(
                reopened.get(
                    "agent1q-customer-a",
                    "WP-123456ABCDEF",
                )
            )
        finally:
            reopened.close()

    def test_wrong_hmac_key_cannot_read_another_store_identity(self) -> None:
        self.store.create("agent1q-customer-a", REQUEST_REF, self.sample_state())
        other_key_store = self.make_store(hmac_key=b"another-unit-test-key-that-is-32-bytes")
        try:
            self.assertIsNone(other_key_store.get("agent1q-customer-a", REQUEST_REF))
        finally:
            other_key_store.close()

    def test_database_errors_are_wrapped_without_sensitive_details(self) -> None:
        private_detail = str(self.db_path)
        error = sqlite3.OperationalError(f"cannot open {private_detail}")
        with patch("confirmation_store.sqlite3.connect", side_effect=error):
            with self.assertRaises(ConfirmationStorageError) as raised:
                self.store.get("agent1q-customer-a", REQUEST_REF)

        self.assertEqual(
            str(raised.exception),
            "Confirmation storage is temporarily unavailable.",
        )
        self.assertNotIn(private_detail, str(raised.exception))

    def test_closed_store_fails_safely(self) -> None:
        self.store.close()
        with self.assertRaisesRegex(ConfirmationStorageError, "unavailable"):
            self.store.count_active()

    def test_capacity_failure_does_not_evict_an_active_request(self) -> None:
        limited = self.make_store(max_sessions=1)
        try:
            limited.create("agent1q-customer-a", REQUEST_REF, self.sample_state())
            with self.assertRaises(ConfirmationCapacityError):
                limited.create(
                    "agent1q-customer-b",
                    "WP-123456ABCDEF",
                    self.sample_state(),
                )
            self.assertIsNotNone(limited.get("agent1q-customer-a", REQUEST_REF))
            self.assertEqual(limited.count_active(), 1)
        finally:
            limited.close()

    def test_repeated_cancellation_does_not_consume_capacity_or_extend_expiry(self) -> None:
        limited = self.make_store(max_sessions=2)
        try:
            canceled = limited.create(
                "agent1q-customer-canceled", REQUEST_REF, self.sample_state()
            )
            first_cancel = limited.transition(
                "agent1q-customer-canceled",
                REQUEST_REF,
                lambda current: TransitionDecision(
                    {**current, "status": "cancelled", "pending_confirmation": None}
                ),
            )
            canceled_expiry = first_cancel.record.expires_at
            self.assertEqual(limited.count_active(), 0)

            for _ in range(5):
                self.clock.current += timedelta(minutes=1)
                repeated_cancel = limited.transition(
                    "agent1q-customer-canceled",
                    REQUEST_REF,
                    lambda current: TransitionDecision(
                        {**current, "status": "cancelled", "pending_confirmation": None}
                    ),
                )
                self.assertFalse(repeated_cancel.changed)
                self.assertEqual(repeated_cancel.record.expires_at, canceled_expiry)

            # Canceled rows remain available for the cancellation safeguard,
            # but never count against active capacity for other customers.
            limited.create(
                "agent1q-customer-b", "WP-123456ABCDEF", self.sample_state()
            )
            limited.create(
                "agent1q-customer-c", "WP-654321ABCDEF", self.sample_state()
            )
            self.assertEqual(limited.count_active(), 2)
            self.assertIsNotNone(
                limited.get("agent1q-customer-canceled", REQUEST_REF)
            )
        finally:
            limited.close()

    def test_concurrent_accept_and_cancel_leave_cancellation_terminal(self) -> None:
        self.store.create("agent1q-customer-a", REQUEST_REF, self.sample_state())
        second_store = self.make_store()
        barrier = threading.Barrier(2)

        def accept_transform(current: dict) -> TransitionDecision:
            if current["status"] == "cancelled":
                return TransitionDecision(None, value="cancelled")
            updated = {
                **current,
                "status": "pending_business_confirmation",
                "pending_confirmation": {"booking_created": False},
            }
            return TransitionDecision(updated, value="accepted_pending")

        def cancel_transform(current: dict) -> TransitionDecision:
            updated = {
                **current,
                "status": "cancelled",
                "pending_confirmation": None,
                "alternatives": [],
            }
            return TransitionDecision(updated, value="cancelled")

        def run(store: SQLiteConfirmationStore, transform):
            barrier.wait(timeout=3)
            return store.transition("agent1q-customer-a", REQUEST_REF, transform)

        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                accepted = executor.submit(run, self.store, accept_transform)
                cancelled = executor.submit(run, second_store, cancel_transform)
                accept_result = accepted.result(timeout=5)
                cancel_result = cancelled.result(timeout=5)

            final = self.store.get("agent1q-customer-a", REQUEST_REF)
            self.assertEqual(final.state["status"], "cancelled")
            self.assertIsNone(final.state["pending_confirmation"])
            self.assertIn(accept_result.value, {"accepted_pending", "cancelled"})
            self.assertEqual(cancel_result.value, "cancelled")
        finally:
            second_store.close()

    def test_transition_of_expired_record_is_not_found(self) -> None:
        created = self.store.create("agent1q-customer-a", REQUEST_REF, self.sample_state())
        self.clock.current = created.expires_at
        with self.assertRaises(ConfirmationNotFoundError):
            self.store.transition(
                "agent1q-customer-a",
                REQUEST_REF,
                lambda current: TransitionDecision(
                    {**current, "status": "cancelled"}
                ),
            )

    def test_transition_rechecks_expiry_after_waiting_for_sqlite_write_lock(self) -> None:
        sender = "agent1q-lock-expiry"
        created = self.store.create(sender, REQUEST_REF, self.sample_state())
        lock_connection = sqlite3.connect(self.db_path, timeout=5, isolation_level=None)
        lock_connection.execute("BEGIN IMMEDIATE")
        connection_opened = threading.Event()
        original_connection = self.store._connection

        @contextmanager
        def observe_connection():
            with original_connection() as connection:
                connection_opened.set()
                yield connection

        def transition():
            return self.store.transition(
                sender,
                REQUEST_REF,
                lambda current: TransitionDecision(
                    {**current, "status": "pending_business_confirmation"}
                ),
            )

        try:
            with patch.object(self.store, "_connection", observe_connection):
                with ThreadPoolExecutor(max_workers=1) as executor:
                    pending = executor.submit(transition)
                    self.assertTrue(connection_opened.wait(timeout=3))
                    # The external writer still owns BEGIN IMMEDIATE here.
                    self.clock.current = created.expires_at
                    lock_connection.commit()
                    with self.assertRaises(ConfirmationNotFoundError):
                        pending.result(timeout=5)
        finally:
            if lock_connection.in_transaction:
                lock_connection.rollback()
            lock_connection.close()

        self.assertEqual(self.store.count_active(), 0)

    def test_schedule_version_guard_is_atomic_for_create_and_transition(self) -> None:
        version_one = "1" * 64
        version_two = "2" * 64
        self.store.activate_schedule_version(version_one)
        with self.assertRaises(ScheduleVersionConflictError):
            self.store.create(
                "agent1q-schedule-a",
                REQUEST_REF,
                self.sample_state(),
                expected_schedule_version=version_two,
            )
        self.assertIsNone(self.store.get("agent1q-schedule-a", REQUEST_REF))

        created = self.store.create(
            "agent1q-schedule-a",
            REQUEST_REF,
            self.sample_state(),
            expected_schedule_version=version_one,
        )
        self.store.activate_schedule_version(version_two)
        with self.assertRaises(ScheduleVersionConflictError):
            self.store.transition(
                "agent1q-schedule-a",
                REQUEST_REF,
                lambda current: TransitionDecision(
                    {**current, "status": "pending_business_confirmation"}
                ),
                expected_schedule_version=version_one,
            )
        after = self.store.get("agent1q-schedule-a", REQUEST_REF)
        self.assertEqual(after.state, created.state)
        self.assertEqual(after.version, created.version)
        self.assertEqual(after.expires_at, created.expires_at)

    def test_active_schedule_version_survives_store_restart(self) -> None:
        active_version = "a" * 64
        self.store.activate_schedule_version(active_version)
        self.store.close()
        self.store = self.make_store()
        self.assertEqual(self.store.active_schedule_version(), active_version)

    def test_schedule_registry_migration_preserves_existing_requests(self) -> None:
        self.store.create("agent1q-migration", REQUEST_REF, self.sample_state())
        self.store.close()
        connection = sqlite3.connect(self.db_path)
        try:
            connection.execute("DROP TABLE active_schedule_version")
            connection.execute("PRAGMA user_version = 1")
            connection.commit()
        finally:
            connection.close()

        self.store = self.make_store()
        self.assertIsNone(self.store.active_schedule_version())
        self.assertEqual(
            self.store.get("agent1q-migration", REQUEST_REF).state,
            self.sample_state(),
        )

    def test_initialization_prunes_expired_but_retains_unexpired_records(self) -> None:
        expired_ref = REQUEST_REF
        active_ref = "WP-123456ABCDEF"
        self.store.create("agent1q-expired", expired_ref, self.sample_state())
        self.clock.current += timedelta(minutes=5)
        self.store.create("agent1q-active", active_ref, self.sample_state())
        expired_at_us = int((self.clock.current - timedelta(seconds=1)).timestamp() * 1_000_000)
        connection = sqlite3.connect(self.db_path)
        try:
            connection.execute(
                "UPDATE confirmation_requests SET expires_at_us = ? WHERE request_ref = ?",
                (expired_at_us, expired_ref),
            )
            connection.commit()
        finally:
            connection.close()

        self.store.close()
        reopened = self.make_store()
        try:
            self.assertIsNone(reopened.get("agent1q-expired", expired_ref))
            self.assertIsNotNone(reopened.get("agent1q-active", active_ref))
            connection = sqlite3.connect(self.db_path)
            try:
                refs = {
                    row[0]
                    for row in connection.execute(
                        "SELECT request_ref FROM confirmation_requests"
                    )
                }
            finally:
                connection.close()
            self.assertEqual(refs, {active_ref})
        finally:
            reopened.close()

    def test_runtime_configuration_loads_hex_key_without_exposing_it(self) -> None:
        key = b"runtime-configuration-test-key-00001"
        configured_path = self.db_path
        store = create_store_from_environment(
            {
                "WORKPILOT_CONFIRMATION_HMAC_KEY_HEX": key.hex(),
                "WORKPILOT_CONFIRMATION_DB": str(configured_path),
            },
            project_root=Path(self.temp_dir.name) / "checkout",
        )
        try:
            store.create("agent1q-configured", REQUEST_REF, self.sample_state())
            self.assertIsNotNone(store.get("agent1q-configured", REQUEST_REF))
        finally:
            store.close()

    def test_missing_or_invalid_runtime_key_fails_closed_without_echoing_value(self) -> None:
        for configured_key in ("", "this-is-not-hex", "abcd"):
            with self.subTest(configured_key_length=len(configured_key)):
                with self.assertRaises(ConfirmationConfigurationError) as raised:
                    create_store_from_environment(
                        {
                            "WORKPILOT_CONFIRMATION_HMAC_KEY_HEX": configured_key,
                            "WORKPILOT_CONFIRMATION_DB": str(self.db_path),
                        },
                        project_root=Path(self.temp_dir.name) / "checkout",
                    )
                if configured_key:
                    self.assertNotIn(configured_key, str(raised.exception))

    def test_default_database_path_uses_os_state_directory(self) -> None:
        windows_path = confirmation_database_path(
            {"LOCALAPPDATA": str(Path(self.temp_dir.name) / "LocalAppData")},
            platform="win32",
            home=self.temp_dir.name,
            project_root=Path(self.temp_dir.name) / "checkout",
        )
        linux_path = confirmation_database_path(
            {"XDG_STATE_HOME": str(Path(self.temp_dir.name) / "state")},
            platform="linux",
            home=self.temp_dir.name,
            project_root=Path(self.temp_dir.name) / "checkout",
        )
        self.assertEqual(
            windows_path,
            (Path(self.temp_dir.name) / "LocalAppData" / "WorkPilot" / "confirmation.sqlite3").resolve(),
        )
        self.assertEqual(
            linux_path,
            (Path(self.temp_dir.name) / "state" / "workpilot" / "confirmation.sqlite3").resolve(),
        )

    def test_database_path_rejects_project_and_onedrive_locations(self) -> None:
        project_path = Path(self.temp_dir.name) / "checkout"
        onedrive_paths = (
            Path(self.temp_dir.name) / "OneDrive" / "confirmation.sqlite3",
            Path(self.temp_dir.name) / "OneDrive - Example Company" / "confirmation.sqlite3",
            Path(self.temp_dir.name) / "onedrive - Personal" / "confirmation.sqlite3",
        )
        for path in (project_path / "data.sqlite3", *onedrive_paths):
            with self.subTest(path_kind=path.parent.name):
                with self.assertRaises(ConfirmationConfigurationError):
                    confirmation_database_path(
                        {"WORKPILOT_CONFIRMATION_DB": str(path)},
                        project_root=project_path,
                    )


if __name__ == "__main__":
    unittest.main(verbosity=2)
