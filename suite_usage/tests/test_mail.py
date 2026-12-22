import json

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase

from suite_usage.mail import describe, draft_kind, role_of


class Page:
    """A request sent from a page of the app."""

    def __init__(self, address: str) -> None:
        self.headers = {"Referer": address}


ME = "maya@example.com"
MAIL = "/api/method/suite.mail.api.mail"


class TestDescribe(UnitTestCase):
    def test_sent_mail_is_described_by_counts_and_flags_not_its_content(self) -> None:
        body = {
            "from_email": ME,
            "to": [{"email": "sofia@example.com"}, {"email": "lee@partner.org"}],
            "cc": [{"email": ME}],
            "bcc": [],
            "subject": "Salary review",
            "html_body": "<p>private</p>",
            "attachments": [{"name": "offer.pdf"}],
            "in_reply_to_id": "m1",
            "send_at": "2026-12-18T09:00:00Z",
        }
        expected = {
            "kind": "reply",
            "recipients": "1-3",
            "external": True,
            "cc": True,
            "bcc": False,
            "attachments": "1-3",
            "scheduled": True,
            "undo_send": False,
            "reminder": False,
        }
        form_encoded = {
            key: json.dumps(value) if isinstance(value, list) else value for key, value in body.items()
        }
        for label, form in (("json body", body), ("form-encoded body", form_encoded)):
            with self.subTest(label):
                event, props = describe("POST", f"{MAIL}.create_mail", form, ME)
                self.assertEqual((event, props), ("mail_sent", expected))
                self.assertNotIn("Salary", json.dumps(props))
                self.assertNotIn("partner.org", json.dumps(props))

    def test_saving_a_draft_is_not_sending_it(self) -> None:
        self.assertIsNone(describe("POST", f"{MAIL}.create_mail", {"save_as_draft": "1"}, ME))
        self.assertIsNone(describe("POST", f"{MAIL}.update_draft_mail", {"submit": False}, ME))
        event, props = describe("POST", f"{MAIL}.update_draft_mail", {"submit": True}, ME)
        self.assertEqual((event, props["kind"]), ("mail_sent", "draft"))

    def test_a_folder_is_logged_by_its_role_and_never_by_its_name(self) -> None:
        _, inbox = describe(
            "POST", f"{MAIL}.get_threads", {"account": "a", "mailbox": "inbox", "category": "updates"}, ME
        )
        self.assertEqual((inbox["folder"], inbox["tab"]), ("inbox", "updates"))
        # The app names folders by id; the role is looked up once the response has gone.
        mailboxes = [{"id": "m1", "role": "Inbox", "name": "Inbox"}, {"id": "m9", "name": "Clients 2027"}]
        self.assertEqual(
            [role_of(mailboxes, mailbox) for mailbox in ("m1", "m9", "gone")], ["inbox", "folder", "folder"]
        )

    def test_a_read_is_an_unread_conversation_opened_and_prefetches_are_not_reads(self) -> None:
        self.assertIsNone(
            describe("POST", f"{MAIL}.open_conversation", {"account": "a", "thread_id": "t1"}, ME)
        )
        self.assertEqual(
            describe("POST", f"{MAIL}.set_mails_seen", {"seen": True, "ids": ["m1", "m2"]}, ME),
            ("conversation_read", {"messages": "1-3"}),
        )
        self.assertEqual(
            describe("POST", f"{MAIL}.set_mails_seen", {"seen": False, "ids": ["m1"]}, ME),
            ("mail_acted", {"action": "unread", "count": "1-3", "via": "message"}),
        )
        act = f"{MAIL}.act_on_conversations"
        self.assertEqual(
            describe("POST", act, {"action": "archive", "thread_ids": json.dumps(["t"] * 12)}, ME),
            ("mail_acted", {"action": "archive", "count": "10+", "via": "conversation"}),
        )

    def test_opening_unread_mail_in_all_inboxes_is_a_read_not_a_mark_as_read(self) -> None:
        act = f"{MAIL}.act_on_conversations"
        read = {"action": "read", "thread_ids": json.dumps(["t1"])}
        marked = ("mail_acted", {"action": "read", "count": "1-3", "via": "conversation"})
        self.addCleanup(setattr, frappe.local, "request", getattr(frappe.local, "request", None))

        frappe.local.request = Page("https://suite.frappe.io/mail/all/inbox/account/a1/t1")
        self.assertEqual(describe("POST", act, read, ME), ("conversation_read", {"all_inboxes": True}))
        self.assertEqual(describe("POST", act, {**read, "thread_ids": json.dumps(["t2"])}, ME), marked)
        frappe.local.request = Page("https://suite.frappe.io/mail/all/inbox")
        self.assertEqual(describe("POST", act, read, ME), marked)

    def test_screening_keeps_the_verdict_not_the_sender(self) -> None:
        props = describe(
            "POST", f"{MAIL}.screen_email_address", {"email": "lee@partner.org", "action": "Spam"}, ME
        )[1]
        self.assertEqual(props, {"verdict": "spam", "count": "1-3"})

    def test_search_keeps_which_filters_were_used_not_what_was_searched(self) -> None:
        search = f"{MAIL}.search_mails"
        palette = {"filter": json.dumps({"text": "salary", "from": "lee@partner.org"}), "limit": 5}
        event, props = describe("POST", search, palette, ME)
        self.assertEqual(
            (event, props["where"], props["filters"]), ("mail_searched", "palette", ["from", "text"])
        )
        self.assertNotIn("salary", json.dumps(props))
        self.assertEqual(describe("POST", search, {"limit": 50}, ME)[1]["where"], "mailbox")
        self.assertIsNone(describe("POST", search, {"limit": 50, "start": 50}, ME))

    def test_page_loads_name_the_area_and_sign_in_pages_are_ignored(self) -> None:
        for path, area in (
            ("/mail", "default"),
            ("/mail/account/a/mailbox/inbox", "mailbox"),
            ("/mail/account/a/mailbox/inbox/t1", "thread"),
            ("/mail/all/inbox", "all_inboxes"),
            ("/mail/account/a/profile", "settings"),
            ("/mail/mail-exchanges/x", "import_export"),
        ):
            with self.subTest(path):
                self.assertEqual(describe("GET", path, {}, ME), ("mail_opened", {"area": area}))
        for method, path in (
            ("GET", "/mail/login"),
            ("GET", "/mailbox"),
            ("POST", f"{MAIL}.get_mailboxes"),
            ("POST", "/api/method/suite.calendar.api.create_calendar"),
        ):
            with self.subTest(path):
                self.assertIsNone(describe(method, path, {}, ME))


class TestDraftKind(IntegrationTestCase):
    def queued(self, draft_id: str, message_id: str, draft: bool, **link: str) -> None:
        frappe.get_doc(
            {
                "doctype": "Mail Queue",
                "name": frappe.generate_hash(length=12),
                "account": "acct-drafts",
                "id": draft_id,
                "message_id": message_id,
                "save_as_draft": int(draft),
                **link,
            }
        ).db_insert()

    def test_a_sent_draft_is_told_apart_as_new_mail_a_reply_or_a_forward(self) -> None:
        self.queued("d-reply", "m-reply", draft=True, in_reply_to="original@x")
        self.queued("d-reply", "m-reply", draft=False, in_reply_to="original@x")
        self.queued("d-forward-1", "m-forward", draft=True, forwarded_from_id="M9")
        self.queued("d-forward-2", "m-forward", draft=False)
        self.queued("d-new", "m-new", draft=True)
        self.queued("d-new", "m-new", draft=False)

        for draft_id, kind in (
            ("d-reply", "reply"),
            ("d-forward-2", "forward"),
            ("d-new", "new"),
            ("gone", "draft"),
        ):
            with self.subTest(draft_id):
                self.assertEqual(draft_kind("acct-drafts", draft_id), kind)

    def test_sending_a_draft_finishes_its_row_with_the_kind(self) -> None:
        self.queued("d-sent", "m-sent", draft=False, in_reply_to="original@x")
        _, props = describe(
            "POST",
            f"{MAIL}.update_draft_mail",
            {"submit": True, "account": "acct-drafts", "id": "d-sent"},
            ME,
        )
        self.assertEqual(props.pop("_finish")(props)["kind"], "reply")
