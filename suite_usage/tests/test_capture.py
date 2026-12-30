import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import frappe
import suite.mail.api.mail  # noqa: F401  (loaded, as Frappe has by the time a call fails)
from frappe.tests import IntegrationTestCase
from werkzeug.wrappers import Response as Page

from suite_usage.capture import _row, after_request, platform

ME = "Administrator"
BOOKING_PAGE = "/api/suite/calendar/booking-pages/maya-30"


class Request:
    """The parts of a Werkzeug request the hook reads, after Suite's router has run."""

    def __init__(self, method: str, path: str, original_path: str | None = None) -> None:
        self.method = method
        self.path = path
        self.environ = {"suite.original_path": original_path} if original_path else {}
        self.headers = {"User-Agent": "Mozilla/5.0 (Macintosh)"}
        self.after_response = Queue()


class Queue:
    def __init__(self) -> None:
        self.functions: list = []

    def add(self, function) -> None:
        self.functions.append(function)


class Response:
    def __init__(self, status_code: int = 200) -> None:
        self.status_code = status_code


def rewritten(method: str, original_path: str) -> Request:
    return Request(method, "/api/v2/method/suite.calendar.http.routes.handler", original_path)


class TestCapture(IntegrationTestCase):
    def setUp(self) -> None:
        frappe.local.form_dict = frappe._dict()

    def tearDown(self) -> None:
        frappe.set_user(ME)

    def test_a_resource_call_is_logged_under_the_path_the_client_sent(self) -> None:
        row = _row(Response(), rewritten("POST", "/api/suite/calendar/frappe-account/leave"))
        self.assertEqual((row["event"], row["user"]), ("leave_applied", ME))

    def test_someone_not_signed_in_is_logged_only_for_booking_actions_that_worked(self) -> None:
        frappe.set_user("Guest")
        self.assertIsNone(_row(Response(), Request("GET", "/calendar/anything")))
        self.assertIsNone(_row(Response(404), rewritten("GET", "/api/suite/calendar/booking-pages/junk")))
        self.assertIsNone(_row(Response(429), rewritten("GET", BOOKING_PAGE)))
        self.assertEqual(_row(Response(), rewritten("GET", BOOKING_PAGE))["event"], "booking_page_viewed")

    def test_arguments_the_mapping_cannot_read_queue_nothing_and_never_raise(self) -> None:
        start = datetime(2026, 11, 1)
        frappe.local.form_dict = frappe._dict(
            from_date=start.isoformat(), to_date=(start + timedelta(days=150)).replace(tzinfo=UTC).isoformat()
        )
        request = Request("POST", "/api/method/suite.calendar.api.get_calendar_events_with_shared")
        after_request(Response(), request)
        self.assertEqual(request.after_response.functions, [])

    def test_mail_reloads_count_once_per_window(self) -> None:
        frappe.local.form_dict = frappe._dict(
            account=f"acct-{frappe.generate_hash(length=8)}", mailbox="inbox", limit=20
        )
        listed = Request("POST", "/api/method/suite.mail.api.mail.get_threads")
        first, again = _row(Response(), listed), _row(Response(), listed)
        self.assertEqual((first["app"], first["event"]), ("mail", "mail_list_viewed"))
        self.assertNotIn("_once", first["properties"])
        self.assertIsNone(again)

        frappe.local.form_dict.mailbox = "sent"
        self.assertIsNotNone(_row(Response(), listed))

    def test_each_reaction_someone_else_left_counts_once_and_keeps_none_of_its_details(self) -> None:
        frappe.cache.delete_keys("suite_usage:")  # nosemgrep: frappe-cache-breaks-multitenancy
        frappe.db.delete("Usage Event", {"event": "reaction_received"})
        frappe.set_user("test@example.com")

        def reaction(emoji: str, sender: str) -> dict:
            return {"emoji": emoji, "from_name": "Maya", "from_email": sender}

        def read(*reactions: dict) -> list[str]:
            index = [{"id": "m1", "reactions": list(reactions)}, {"id": "m2"}]
            answer = Page(json.dumps({"message": {"subject": "Pay", "index": index}}))
            request = Request("POST", "/api/method/suite.mail.api.mail.open_conversation")
            after_request(answer, request)
            for write in request.after_response.functions:
                write()
            rows = frappe.get_all("Usage Event", {"event": "reaction_received"}, pluck="properties")
            return sorted((json.loads(row) for row in rows), key=str)

        first = [reaction("👍", "maya@example.com"), reaction("🎉", "test@example.com")]
        with patch.object(frappe.db, "commit"):
            self.assertEqual(read(), [])
            self.assertEqual(read(*first), [{"external": False}])
            self.assertEqual(read(*first), [{"external": False}])
            later = read(*first, reaction("👍", "sam@gmail.com"))
        self.assertEqual(later, [{"external": False}, {"external": True}])

    def test_a_failed_call_nothing_else_logs_is_named_by_its_method_once_a_window(self) -> None:
        frappe.cache.delete_keys("suite_usage:")  # nosemgrep: frappe-cache-breaks-multitenancy
        counts = Request(
            "GET", "/api/v2/method/suite.mail.api.mail.get_tab_counts", "/api/suite/mail/tab-counts"
        )
        self.assertIsNone(_row(Response(), counts))
        self.assertIsNone(_row(Response(401), counts))
        self.assertIsNone(_row(Response(500), Request("POST", "/api/method/frappe.client.get_list")))
        self.assertIsNone(_row(Response(417), Request("POST", "/api/method/suite.mail.api.mail.made_up")))

        failed = _row(Response(500), counts)
        self.assertEqual(
            (failed["app"], failed["event"], failed["properties"], failed["ok"], failed["status_code"]),
            ("mail", "request_failed", {"method": "mail.api.mail.get_tab_counts"}, 0, 500),
        )
        self.assertIsNone(_row(Response(500), counts))
        self.assertEqual(_row(Response(417), counts)["status_code"], 417)

    def test_a_quick_create_choice_is_logged_once_per_double_click(self) -> None:
        frappe.cache.delete_keys("suite_usage:")  # nosemgrep: frappe-cache-breaks-multitenancy
        report = Request("GET", "/api/method/suite_usage.pages.quick_create")
        frappe.local.form_dict = frappe._dict(choice="anything", kind="event")
        self.assertIsNone(_row(Response(), report))
        frappe.local.form_dict.update(choice="more", kind="anything")
        self.assertIsNone(_row(Response(), report))

        frappe.local.form_dict.kind = "event"
        more = _row(Response(), report)
        self.assertEqual(
            (more["app"], more["event"], more["properties"]),
            ("calendar", "quick_create_used", {"choice": "more", "kind": "event"}),
        )
        self.assertIsNone(_row(Response(), report))
        frappe.local.form_dict.kind = "time_off"
        self.assertEqual(_row(Response(), report)["properties"], {"choice": "more", "kind": "time_off"})
        frappe.local.form_dict.choice = "create"
        self.assertEqual(_row(Response(), report)["properties"], {"choice": "create", "kind": "time_off"})

    def test_a_move_inside_calendar_counts_once_per_view_in_a_window(self) -> None:
        frappe.cache.delete_keys("suite_usage:")  # nosemgrep: frappe-cache-breaks-multitenancy
        moved = Request("GET", "/api/method/suite_usage.pages.seen")
        frappe.local.form_dict = frappe._dict(path="/calendar/account/a1/week/2026/12/17")
        first = _row(Response(), moved)
        self.assertEqual((first["app"], first["event"]), ("calendar", "calendar_view_shown"))
        self.assertEqual(first["properties"], {"view": "week"})

        frappe.local.form_dict.path = "/calendar/account/a1/week/2026/12/24"
        self.assertIsNone(_row(Response(), moved))
        frappe.local.form_dict.path = "/calendar/account/a1/day"
        self.assertEqual(_row(Response(), moved)["properties"], {"view": "day"})

    def test_coming_into_calendar_logs_the_view_it_opens_to_once_it_has_one(self) -> None:
        frappe.cache.delete_keys("suite_usage:")  # nosemgrep: frappe-cache-breaks-multitenancy
        moved = Request("GET", "/api/method/suite_usage.pages.seen")
        frappe.local.form_dict = frappe._dict(path="/calendar", entered="1")
        self.assertIsNone(_row(Response(), moved))

        frappe.local.form_dict.path = "/calendar/account/a1/agenda"
        opened = _row(Response(), moved)
        self.assertEqual((opened["event"], opened["properties"]), ("calendar_entered", {"view": "agenda"}))

    def test_only_suite_pages_for_someone_signed_in_get_the_route_script(self) -> None:
        def page() -> Page:
            return Page("<html><head></head><body></body></html>", mimetype="text/html")

        calendar_page, desk, signed_out = page(), page(), page()
        after_request(calendar_page, Request("GET", "/calendar/account/a1/month"))
        after_request(desk, Request("GET", "/app/user"))
        frappe.set_user("Guest")
        after_request(signed_out, Request("GET", "/mail"))

        self.assertEqual(calendar_page.get_data().count(b"suite_usage.pages.seen"), 1)
        self.assertNotIn(b"<script>", desk.get_data())
        self.assertNotIn(b"<script>", signed_out.get_data())

    def test_phones_are_told_apart_from_desktops(self) -> None:
        iphone = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148"
        android = (
            "Mozilla/5.0 (Linux; Android 15; Pixel 10) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36"
        )
        mac = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15"
        self.assertEqual([platform(iphone), platform(android), platform(mac)], ["phone", "phone", "desktop"])
