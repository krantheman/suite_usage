import json
from datetime import UTC, datetime, timedelta

import frappe
from frappe.tests import UnitTestCase

from suite_usage.calendar import describe
from suite_usage.tests.test_mail import Page

ME = "maya@example.com"
EVENT = "/api/method/suite.calendar.doctype.calendar_event.calendar_event"
API = "/api/method/suite.calendar.api"


class TestDescribe(UnitTestCase):
    def test_a_new_event_is_described_by_counts_and_flags_not_its_content(self) -> None:
        body = {
            "title": "Salary review",
            "description": "private notes",
            "participants": [
                {"email": f"mailto:{ME.upper()}"},
                {"email": "sofia@example.com"},
                {"email": "lee@partner.org"},
            ],
            "links": [{"href": "https://example.com/meet/abc-defg-hij"}],
            "recurrence_rule": {"frequency": "weekly"},
            "use_default_alerts": True,
            "locations": [{"name": "Room 2"}],
            "send_scheduling_messages": True,
            "duration": "PT1H30M",
            "privacy": "Private",
        }
        expected = {
            "guests": "1-3",
            "external_guests": True,
            "recurring": True,
            "alerts": "default",
            "video": "meet",
            "has_location": True,
            "all_day": False,
            "draft": False,
            "sends_invites": True,
            "duration": "90m",
            "titled": True,
            "has_description": True,
            "privacy": "private",
            "free": False,
            "source": "unknown",
        }
        form_encoded = {
            key: json.dumps(value) if isinstance(value, dict | list) else value for key, value in body.items()
        }
        form_encoded["send_scheduling_messages"] = "1"
        form_encoded["use_default_alerts"] = "1"
        for label, form in (("json body", body), ("form-encoded body", form_encoded)):
            with self.subTest(label):
                event, props = describe("POST", f"{EVENT}.add_calendar_event", form, ME)
                self.assertEqual(event, "event_created")
                self.assertEqual(props, expected)
                self.assertNotIn("Salary", json.dumps(props))

    def test_a_new_event_says_which_app_it_was_made_in_and_no_more_of_the_address(self) -> None:
        pages = {
            "https://suite.example.com/mail/account/a1/mailbox/inbox/thread-9?category=updates": "mail",
            "https://suite.example.com/calendar/account/a1/week": "calendar",
            "https://suite.example.com/maya@example.com/notes": "other",
            "http://[broken": "unknown",
        }
        self.addCleanup(setattr, frappe.local, "request", getattr(frappe.local, "request", None))
        for address, source in pages.items():
            with self.subTest(address):
                frappe.local.request = Page(address)
                _event, props = describe("POST", f"{EVENT}.add_calendar_event", {"title": "Sync"}, ME)
                self.assertEqual(props["source"], source)
                self.assertNotRegex(json.dumps(props), "a1|thread-9|maya")

    def test_edits_and_deletes_say_which_occurrences_they_touched(self) -> None:
        cases = (
            ("POST", f"{EVENT}.update_calendar_event", "event_edited", "all"),
            ("POST", f"{EVENT}.update_calendar_event_instance", "event_edited", "this"),
            ("POST", f"{API}.split_calendar_event_series", "event_edited", "following"),
            ("POST", f"{EVENT}.delete_calendar_events", "event_deleted", "all"),
            ("POST", f"{EVENT}.delete_calendar_event_instance", "event_deleted", "this"),
            ("POST", f"{API}.delete_calendar_event_series_from", "event_deleted", "following"),
        )
        for method, path, event, scope in cases:
            with self.subTest(path):
                described = describe(method, path, {}, ME)
                self.assertEqual((described[0], described[1]["scope"]), (event, scope))

    def test_an_occurrence_edit_keeps_field_names_but_no_participant_ids(self) -> None:
        patch = {"start": "2026-12-18T10:00:00", "participants/sofia-id/participationStatus": "accepted"}
        _, props = describe(
            "POST", f"{EVENT}.update_calendar_event_instance", {"patch": json.dumps(patch)}, ME
        )
        self.assertEqual(props["changed"], ["participants", "start"])

    def test_only_the_grid_window_counts_as_loading_the_calendar(self) -> None:
        today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        path = f"{API}.get_calendar_events_with_shared"
        today_list = {"from_date": today.isoformat(), "to_date": (today + timedelta(hours=23)).isoformat()}
        self.assertIsNone(describe("POST", path, today_list, ME))

        # The grid asks for a month and a week before the month on screen, through three months after.
        shown = today.replace(day=1)
        grid = {
            "from_date": (shown - timedelta(days=38)).isoformat(),
            "to_date": (shown + timedelta(days=130)).isoformat(),
        }
        self.assertEqual(describe("POST", path, grid, ME), ("calendar_window_loaded", {"months_from_now": 0}))

    def test_a_guest_viewing_a_booking_page_is_not_a_host_editing_it(self) -> None:
        prefix = "/api/suite/calendar/booking-pages"
        self.assertEqual(
            describe("GET", f"{prefix}/maya-30", {}, "Guest"), ("booking_page_viewed", {"page": "maya-30"})
        )
        self.assertEqual(
            describe("POST", f"{prefix}/maya-30/bookings", {}, "Guest"), ("booking_made", {"page": "maya-30"})
        )
        self.assertEqual(
            describe("PATCH", f"{prefix}/bp-1", {"page": "bp-1", "title": "x", "duration": 30}, ME),
            ("booking_page_edited", {"changed": ["duration", "title"]}),
        )

    def test_answers_record_where_they_came_from(self) -> None:
        self.assertEqual(
            describe("POST", f"{API}.invites.rsvp_to_invite", {"response": "declined"}, ME),
            ("invite_answered", {"answer": "declined", "source": "mail"}),
        )
        self.assertEqual(
            describe(
                "POST", f"{API}.rsvp_calendar_event", {"response": "Accepted", "recurrence_id": "r1"}, ME
            ),
            ("invite_answered", {"answer": "accepted", "source": "calendar", "one_occurrence": True}),
        )

    def test_page_loads_name_the_view_and_other_requests_are_ignored(self) -> None:
        self.assertEqual(
            describe("GET", "/calendar/account/a/week/2026/12/17", {}, ME),
            ("calendar_opened", {"view": "week"}),
        )
        self.assertEqual(describe("GET", "/calendar", {}, ME), ("calendar_opened", {"view": "default"}))
        for method, path in (
            ("GET", "/mail"),
            ("POST", "/api/method/suite.mail.api.send"),
            ("GET", "/api/suite/calendar/events"),
        ):
            with self.subTest(path):
                self.assertIsNone(describe(method, path, {}, ME))

    def test_leave_is_described_by_its_shape_and_every_action_suite_offers(self) -> None:
        LEAVE = "/api/suite/calendar/frappe-account/leave"
        applied = {
            "leave_type": "Privilege Leave",
            "from_date": "2026-12-21",
            "to_date": "2026-12-24",
            "half_day_date": "2026-12-24",
            "reason": "Family wedding",
        }
        event, props = describe("POST", LEAVE, applied, ME)
        self.assertEqual(
            (event, props), ("leave_applied", {"days": "4-10", "half_day": True, "approver_picked": False})
        )
        self.assertNotIn("wedding", json.dumps(props))
        for action in ("approve", "cancel", "delete"):
            with self.subTest(action):
                self.assertEqual(
                    describe("POST", f"{LEAVE}/act", {"name": "HR-LAP-1", "action": action}, ME),
                    ("leave_acted", {"action": action}),
                )
        self.assertEqual(describe("GET", LEAVE, {"on": "2026-12-21"}, ME)[0], "leave_form_opened")

    def test_connecting_and_disconnecting_a_frappe_account_are_logged(self) -> None:
        self.assertEqual(
            describe("POST", "/api/suite/account/frappe/connect", {"return_to": "/calendar"}, ME),
            ("frappe_connect_started", {}),
        )
        self.assertEqual(describe("DELETE", "/api/suite/account/frappe", {}, ME), ("frappe_disconnected", {}))
        self.assertIsNone(describe("GET", "/api/suite/account/frappe", {}, ME))

    def test_an_edit_keeps_only_the_names_of_the_fields_it_changed(self) -> None:
        form = {
            "account": "a1",
            "id": "e1",
            "title": "Secret plan",
            "start": "2026-12-22T17:00:00",
            "time_zone": "Asia/Kolkata",
            "duration": "PT30M",
            "Lunch with Sofia": "1",
            "send_scheduling_messages": "1",
        }
        event, props = describe("POST", f"{API}.edit_calendar_event", form, ME)
        self.assertEqual(
            (event, props), ("event_edited", {"scope": "all", "changed": ["duration", "start", "title"]})
        )
        self.assertNotIn("Sofia", json.dumps(props))
