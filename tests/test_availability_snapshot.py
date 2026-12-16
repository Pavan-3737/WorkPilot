"""Schedule snapshot validation and atomic publication tests."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from app.workflow.availability import (
    ScheduleUnavailableError,
    load_published_schedule,
    publish_schedule_snapshot,
)


class ScheduleSnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.source = self.root / "source.json"
        self.artifacts = self.root / "schedule-snapshots"
        self.document = {
            "label": "SIMULATED",
            "slots": [
                {
                    "starts_at": "2026-12-17T10:00",
                    "services": ["washing_machine", "plumbing"],
                }
            ],
        }
        self.source.write_text(json.dumps(self.document), encoding="utf-8")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_published_snapshot_is_immutable_and_hash_verified(self) -> None:
        published = publish_schedule_snapshot(self.source, self.artifacts)
        loaded = load_published_schedule(self.artifacts, published.version)
        self.assertEqual(loaded, published)
        self.assertEqual(
            loaded.slots_for("washing_machine", date(2026, 12, 17))[0],
            "2026-12-17T10:00",
        )

        # Source edits do not mutate an already-published artifact.
        self.document["slots"][0]["services"] = ["plumbing"]
        self.source.write_text(json.dumps(self.document), encoding="utf-8")
        self.assertIn(
            "2026-12-17T10:00",
            load_published_schedule(self.artifacts, published.version).slots_for(
                "washing_machine", date(2026, 12, 17)
            ),
        )

    def test_malformed_source_does_not_publish_an_artifact(self) -> None:
        self.source.write_text('{"slots":[{"starts_at":"bad"}]}', encoding="utf-8")
        with self.assertRaises(ScheduleUnavailableError):
            publish_schedule_snapshot(self.source, self.artifacts)
        self.assertFalse(self.artifacts.exists())

    def test_missing_source_fails_closed(self) -> None:
        self.source.unlink()
        with self.assertRaises(ScheduleUnavailableError):
            publish_schedule_snapshot(self.source, self.artifacts)
        self.assertFalse(self.artifacts.exists())

    def test_hash_mismatch_is_rejected(self) -> None:
        published = publish_schedule_snapshot(self.source, self.artifacts)
        (self.artifacts / f"{published.version}.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(ScheduleUnavailableError):
            load_published_schedule(self.artifacts, published.version)


if __name__ == "__main__":
    unittest.main()
