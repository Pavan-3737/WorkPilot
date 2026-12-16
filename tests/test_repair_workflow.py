import unittest
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from app.api.requests import prepare_repair_proposal
from app.workflow.availability import check_availability


class RepairWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.complete_request = {
            "service": "washing_machine",
            "issue": "Washer does not drain",
            "location": "12 Example Street",
            "preferred_time": f"{(date.today() + timedelta(days=1)).isoformat()}T10:00",
        }

    def test_available_request_returns_simulated_quote_and_proposal(self):
        result = prepare_repair_proposal(self.complete_request)

        self.assertEqual(result["status"], "ready_for_review")
        self.assertEqual(result["quotation"]["minimum"], 600)
        self.assertTrue(result["quotation"]["simulated"])
        self.assertTrue(result["availability"]["requested_time_available"])
        self.assertFalse(result["booking_created"])
        self.assertFalse(result["booking_proposal"]["created"])

    def test_unavailable_time_suggests_alternatives(self):
        request = {**self.complete_request, "preferred_time": f"{(date.today() + timedelta(days=1)).isoformat()}T12:00"}
        result = prepare_repair_proposal(request)

        self.assertFalse(result["availability"]["requested_time_available"])
        self.assertEqual(len(result["availability"]["suggested_alternatives"]), 3)

    def test_natural_language_requested_slot_is_not_repeated_as_alternative(self):
        requested_date = date.today() + timedelta(days=1)
        request = {**self.complete_request, "preferred_time": f"{requested_date.strftime('%B %d')} at 10 AM"}
        result = prepare_repair_proposal(request)
        availability = result["availability"]

        self.assertTrue(availability["requested_time_available"])
        self.assertNotIn(f"{requested_date.isoformat()}T10:00", availability["suggested_alternatives"])

    def test_requested_available_slot_is_marked_available_and_not_suggested(self):
        now = datetime(2026, 12, 16, 9, 0)
        requested_slot = "2026-12-16T10:00"
        result = check_availability(
            SimpleNamespace(service="washing_machine", preferred_time=requested_slot),
            now=now,
        )

        self.assertTrue(result["requested_time_available"])
        self.assertNotIn(requested_slot, result["suggested_alternatives"])

    def test_december_17_2026_ten_am_request_is_not_returned_as_an_alternative(self):
        requested_slot = "2026-12-17T10:00"
        for preferred_time in (
            "December 17, 2026, at 10 AM",
            "December 17th, 2026, at 10 AM",
        ):
            with self.subTest(preferred_time=preferred_time):
                result = check_availability(
                    SimpleNamespace(service="washing_machine", preferred_time=preferred_time),
                    now=datetime(2026, 12, 16, 9, 0),
                )

                self.assertTrue(result["requested_time_available"])
                self.assertNotIn(requested_slot, result["suggested_alternatives"])

    def test_alternatives_are_unique_and_exclude_the_requested_slot(self):
        requested_slot = "2026-12-16T14:00"
        slots = [requested_slot, requested_slot, "2026-12-17T10:00", "2026-12-17T10:00"]
        with patch("app.workflow.availability._upcoming_service_slots", return_value=slots):
            result = check_availability(
                SimpleNamespace(service="plumbing", preferred_time=requested_slot),
                now=datetime(2026, 12, 16, 9, 0),
            )

        alternatives = result["suggested_alternatives"]
        self.assertEqual(alternatives, ["2026-12-17T10:00"])
        self.assertEqual(len(alternatives), len(set(alternatives)))
        self.assertNotIn(requested_slot, alternatives)
        self.assertTrue(result["requested_time_available"])

    def test_past_slot_is_unavailable_and_alternatives_are_strictly_future(self):
        now = datetime(2026, 12, 16, 12, 0)
        result = check_availability(
            SimpleNamespace(service="washing_machine", preferred_time="2026-12-16T10:00"),
            now=now,
        )

        self.assertFalse(result["requested_time_available"])
        alternatives = result["suggested_alternatives"]
        self.assertTrue(alternatives)
        self.assertTrue(all(datetime.fromisoformat(slot) > now for slot in alternatives))

    def test_alternatives_are_generated_from_the_supplied_current_date(self):
        now = datetime(2027, 1, 5, 9, 0)
        result = check_availability(
            SimpleNamespace(service="plumbing", preferred_time="2027-01-05T12:00"),
            now=now,
        )

        self.assertTrue(all(datetime.fromisoformat(slot) > now for slot in result["suggested_alternatives"]))
        self.assertIn("2027-01-05T10:00", result["suggested_alternatives"])

    def test_missing_details_are_reported_without_booking(self):
        result = prepare_repair_proposal({"service": "plumbing", "issue": "Leaking tap"})

        self.assertEqual(result["status"], "needs_details")
        self.assertEqual(result["request"]["missing_details"], ["location", "preferred_time"])
        self.assertEqual(result["quotation"]["minimum"], 500)
        self.assertFalse(result["booking_created"])

    def test_unknown_service_does_not_invent_a_quote(self):
        request = {**self.complete_request, "service": "roofing"}
        result = prepare_repair_proposal(request)

        self.assertIsNone(result["quotation"])
        self.assertFalse(result["booking_created"])

    def test_non_object_payload_is_rejected(self):
        with self.assertRaises(ValueError):
            prepare_repair_proposal([])


if __name__ == "__main__":
    unittest.main()
