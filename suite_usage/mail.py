"""Name what a Mail request did, without keeping anything a person wrote.

`describe` answers an event name with a few properties, or None for a request that is not
worth a row. Properties are counts, flags, folder roles and action names only: never a
subject, body, address, custom folder or rule name, or message id.

Mail reloads lists and searches after almost every action, so those reads carry a `_once`
key: capture logs each at most once a window per person (see `capture.first_time`). The key
is hashed there and never stored.

Mail also prefetches conversations with the same call that opens one, so an open is not
logged; opening an unread conversation marks it read with its message ids, and that is
logged as `conversation_read`. All Inboxes marks it read with the same call as the "mark as
read" action instead, so a read of exactly the conversation open on the page that sent it
(its `Referer`) is an open there too.

A reaction someone else sent makes no request when it arrives. It is read from the conversation
it comes back with, prefetched or opened, and counts once for each person who gets it.

The list call names a folder by its id. `_finish` looks up its role after the response has
gone, so the lookup never slows the request.
"""

from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import unquote

import frappe

from suite_usage.forms import as_dict, as_list, bucket, email, flag, guests, page_segments, word

Props = dict[str, Any]
Described = tuple[str, Props]
Form = Mapping[str, Any]

RPC_PREFIXES = ("/api/v2/method/", "/api/v1/method/", "/api/method/")
API = "suite.mail.api."
FOLDERS = frozenset(
    {"inbox", "sent", "drafts", "archive", "junk", "trash", "snoozed", "important", "scheduled", "starred"}
)
FILTERS = frozenset({"unread", "starred", "flagged", "attachments", "unscreened"})
TABS = frozenset({"primary", "updates", "forums", "promotions", "social"})
PAGE_AREAS = {
    "compose": "compose",
    "profile": "settings",
    "screener": "screener",
    "outbox": "outbox",
    "contacts": "contacts",
    "address-books": "contacts",
    "print": "print",
}
SEARCH_WINDOW = 5 * 60


def describe(method: str, path: str, form: Form, user: str) -> Described | None:
    """Answer the event a request stands for, or None when it is not one we log."""

    if method == "GET" and (path == "/mail" or path.startswith("/mail/")):
        area = _page_area(path.strip("/").split("/")[1:])
        return ("mail_opened", {"area": area}) if area else None

    for prefix in RPC_PREFIXES:
        if path.startswith(prefix) and path.removeprefix(prefix).startswith(API):
            reader = RPC.get(path.removeprefix(prefix).removeprefix(API))
            return reader(form, user) if reader else None
    return None


def reads_conversation(path: str) -> bool:
    return any(path == f"{prefix}{API}mail.open_conversation" for prefix in RPC_PREFIXES)


def received_reactions(answer: Any, user: str) -> list[tuple[str, Props]]:
    """The reactions other people left in a conversation, each with a key that tells it from the
    rest. The key names the message, person and emoji: capture hashes it and never stores it."""

    received = []
    for message in as_list(as_dict(as_dict(answer).get("message")).get("index")):
        for reaction in as_list(as_dict(message).get("reactions")):
            others, external = guests([email(as_dict(reaction).get("from_email"))], user)
            if others:
                key = f"{message.get('id')}:{others[0]}:{reaction.get('emoji')}"
                received.append((key, {"external": external}))
    return received


def _page_area(segments: list[str]) -> str | None:
    match segments:
        case []:
            return "default"
        case ["login" | "signup" | "reset-password", *_]:
            return None
        case ["all", _]:
            return "all_inboxes"
        case ["all", *_] | ["all-inboxes", *_]:
            return "thread" if len(segments) > 2 else "all_inboxes"
        case ["account", _, "mailbox", _]:
            return "mailbox"
        case ["account", _, "mailbox", _, _]:
            return "thread"
        case ["account", _, area, *_] if area in PAGE_AREAS:
            return PAGE_AREAS[area]
        case [exchanges, *_] if exchanges.endswith("-exchanges"):
            return "import_export"
    return "other"


def _folder(value: Any) -> str:
    """A standard folder's role; a folder of the person's own is just "folder"."""

    value = str(value or "").lower()
    return value if value in FOLDERS else "folder" if value else "none"


def _choice(value: Any, choices: frozenset[str]) -> str:
    value = str(value or "").lower()
    return value if value in choices else "other" if value else "none"


def role_of(mailboxes: list[dict], mailbox_id: Any) -> str:
    """The standard role of the mailbox with this id, or "folder" for one of the person's own."""

    for mailbox in mailboxes:
        if mailbox.get("id") == mailbox_id:
            return _folder(mailbox.get("role")) if mailbox.get("role") else "folder"
    return "folder"


def _role_finder(account: str, mailbox_id: Any) -> Callable[[Props], Props]:
    def finish(props: Props) -> Props:
        from suite.mail.jmap import get_cached_mailboxes

        return {**props, "folder": role_of(get_cached_mailboxes(account), mailbox_id)}

    return finish


def _list_viewed(all_inboxes: bool) -> Callable[[Form, str], Described]:
    def read(form: Form, user: str) -> Described:
        folder = form.get("folder") if all_inboxes else form.get("mailbox")
        more = bool(str(form.get("start") or "0") != "0" or form.get("cursor"))
        props: Props = {
            "folder": _folder(folder),
            "filter": _choice(form.get("filter_by"), FILTERS),
            "tab": _choice(form.get("category"), TABS),
            "all_inboxes": all_inboxes,
            "more": more,
        }
        once = (form.get("account"), folder, form.get("filter_by"), form.get("category"), more)
        props["_once"] = repr(once)
        if props["folder"] == "folder" and not all_inboxes:
            props["_finish"] = _role_finder(str(form.get("account") or ""), folder)
        return "mail_list_viewed", props

    return read


def _seen(form: Form, user: str) -> Described:
    """Opening an unread conversation marks its messages read; marking unread is a choice."""

    if flag(form.get("seen")):
        return "conversation_read", {"messages": bucket(len(as_list(form.get("ids"))))}
    return "mail_acted", {
        "action": "unread",
        "count": bucket(len(as_list(form.get("ids"))) or 1),
        "via": "message",
    }


def _searched(form: Form, user: str) -> Described | None:
    if str(form.get("start") or "0") != "0":
        return None
    # The command palette asks for five results as people type; the mailbox search for a page.
    where = "palette" if int(str(form.get("limit") or 5)) <= 5 else "mailbox"
    return "mail_searched", {
        "where": where,
        "all_accounts": flag(form.get("all_accounts")),
        "filters": sorted({word(key) for key in as_dict(form.get("filter"))}),
        "_once": where,
        "_window": SEARCH_WINDOW,
    }


def _sent(from_draft: bool) -> Callable[[Form, str], Described | None]:
    def read(form: Form, user: str) -> Described | None:
        if from_draft and not flag(form.get("submit")):
            return None
        if not from_draft and flag(form.get("save_as_draft")):
            return None
        recipients = [
            email(recipient) for field in ("to", "cc", "bcc") for recipient in as_list(form.get(field))
        ]
        others, external = guests(recipients, email(form.get("from_email")) or user)
        if from_draft:
            kind = "draft"
        elif form.get("forwarded_from_id"):
            kind = "forward"
        elif form.get("in_reply_to") or form.get("in_reply_to_id"):
            kind = "reply"
        else:
            kind = "new"
        props: Props = {
            "kind": kind,
            "recipients": bucket(len(others)),
            "external": external,
            "cc": bool(as_list(form.get("cc"))),
            "bcc": bool(as_list(form.get("bcc"))),
            "attachments": bucket(len(as_list(form.get("attachments")))),
            "scheduled": bool(form.get("send_at")),
            "undo_send": flag(form.get("undo_send")),
            "reminder": bool(form.get("remind_at")),
        }
        if from_draft:
            props["_finish"] = _draft_kind_finder(str(form.get("account") or ""), str(form.get("id") or ""))
        return "mail_sent", props

    return read


def draft_kind(account: str, draft_id: str) -> str:
    """Whether a draft that was just sent began as new mail, a reply or a forward.

    Sending a draft queues it with the reply it answers, and the queue row that first saved
    a forward kept what it forwarded, under the same Message-ID. Answers "draft" when the
    sent row cannot be found."""

    sent = frappe.db.get_value(
        "Mail Queue",
        {"account": account, "id": draft_id, "save_as_draft": 0},
        ["message_id", "in_reply_to"],
        as_dict=True,
        order_by="creation desc",
    )
    if not sent:
        return "draft"
    if sent.in_reply_to:
        return "reply"
    forwarded = sent.message_id and frappe.db.exists(
        "Mail Queue", {"message_id": sent.message_id, "forwarded_from_id": ("is", "set")}
    )
    return "forward" if forwarded else "new"


def _draft_kind_finder(account: str, draft_id: str) -> Callable[[Props], Props]:
    def finish(props: Props) -> Props:
        return {**props, "kind": draft_kind(account, draft_id)}

    return finish


def _conversations_acted(form: Form, user: str) -> Described | None:
    """Opening an unread conversation in All Inboxes marks it read with this call."""

    if word(form.get("action")) == "read" and as_list(form.get("thread_ids")) == [_open_in_all_inboxes()]:
        return "conversation_read", {"all_inboxes": True}
    return _ACTED_ON_CONVERSATIONS(form, user)


def _open_in_all_inboxes() -> str | None:
    """The conversation open in All Inboxes on the page that sent this request, if any."""

    match page_segments():
        case ["mail", "all", _, "account", _, thread]:
            return unquote(thread)
    return None


def _acted(via: str, action: str | None = None, ids: str = "ids") -> Callable[[Form, str], Described | None]:
    """Something done to mail, by hand: marking read here is the row or keyboard action."""

    def read(form: Form, user: str) -> Described | None:
        name = action or word(form.get("action"))
        count = len(as_list(form.get(ids))) or 1
        return "mail_acted", {"action": name, "count": bucket(count), "via": via}

    return read


def _toggled(field: str, on: str, off: str) -> Callable[[Form, str], Described | None]:
    def read(form: Form, user: str) -> Described | None:
        return _acted("message", on if flag(form.get(field)) else off)(form, user)

    return read


def _screened(verdict: str | None, emails: str = "from_emails") -> Callable[[Form, str], Described]:
    def read(form: Form, user: str) -> Described:
        name = verdict or word(form.get("action") or "spam")
        count = len(as_list(form.get(emails))) or 1
        props: Props = {"verdict": name, "count": bucket(count)}
        if verdict == "allow":
            props["destination"] = _folder(form.get("destination") or "inbox")
        return "senders_screened", props

    return read


def _exchange(kind: str, direction: str) -> Callable[[Form, str], Described]:
    def read(form: Form, user: str) -> Described:
        return "import_export_started", {
            "kind": kind,
            "direction": direction,
            "format": word(form.get("format")),
        }

    return read


def _with(event: str, **props: Any) -> Callable[[Form, str], Described]:
    return lambda form, user: (event, dict(props))


def _counted(event: str, field: str) -> Callable[[Form, str], Described]:
    return lambda form, user: (event, {"count": bucket(len(as_list(form.get(field))))})


_ACTED_ON_CONVERSATIONS = _acted("conversation", ids="thread_ids")

RPC: dict[str, Callable[[Form, str], Described | None]] = {
    # Reading
    "mail.get_threads": _list_viewed(all_inboxes=False),
    "mail.get_unified_threads": _list_viewed(all_inboxes=True),
    "mail.search_mails": _searched,
    # Writing
    "mail.create_mail": _sent(from_draft=False),
    "mail.update_draft_mail": _sent(from_draft=True),
    "mail.react": _with("reaction_sent"),
    "mail.remind_if_no_reply": _with("reply_reminder_set"),
    "mail.cancel_reply_reminder": _with("reply_reminder_cancelled"),
    "scheduled.reschedule_mail": _with("scheduled_mail_changed", action="reschedule"),
    "scheduled.send_scheduled_mail_now": _with("scheduled_mail_changed", action="send_now"),
    "scheduled.cancel_scheduled_mail": _with("scheduled_mail_changed", action="cancel"),
    "scheduled.retry_failed_mail": _with("scheduled_mail_changed", action="retry"),
    "scheduled.dismiss_failed_mail": _with("scheduled_mail_changed", action="dismiss"),
    # Acting on mail
    "mail.act_on_conversations": _conversations_acted,
    "mail.file_mails": _acted("message"),
    "mail.snooze_mails": _acted("message", "snooze"),
    "mail.unsnooze_mails": _acted("message", "unsnooze"),
    "mail.move_mails": _acted("message", "move"),
    "mail.set_mails_mailboxes": _acted("message", "move", ids="mails"),
    "mail.delete_mail": _acted("message", "delete"),
    "mail.add_mails_to_mailbox": _acted("message", "add_to_folder"),
    "mail.remove_mails_from_mailbox": _acted("message", "remove_from_folder"),
    "mail.restore_returned_mail": _acted("message", "restore_returned"),
    "mail.dismiss_returned_mail": _acted("conversation", "dismiss_returned", ids="thread_ids"),
    "mail.set_mails_spam_status": _toggled("spam", "junk", "not_junk"),
    "mail.set_flagged": _toggled("flagged", "star", "unstar"),
    "mail.pin_mails": _toggled("pinned", "pin", "unpin"),
    "mail.set_mails_seen": _seen,
    "mail.undo_conversation_action": _with("action_undone"),
    "mail.clear_list": lambda form, user: (
        "list_cleared",
        {"action": word(form.get("action")), "all_inboxes": bool(form.get("folder"))},
    ),
    "mail.unsubscribe_mail": _with("unsubscribed"),
    # Screener
    "mail.screen_email_address": _screened(None, emails="email"),
    "mail.screen_email_addresses": _screened(None, emails="emails"),
    "mail.screen_out_senders": _screened("out"),
    "mail.allow_screening_senders": _screened("allow"),
    "mail.block_senders": _screened("block"),
    "mail.junk_senders_inbox_mail": _screened("junk"),
    "mail.undo_screening_verdict": _screened("undo"),
    "mail.unscreen_email_addresses": _screened("unscreen", emails="emails"),
    # Organising
    "mail.create_mailbox": _with("folder_created"),
    "mail.update_mailbox": _with("folder_edited"),
    "mail.delete_mailbox": _with("folder_deleted"),
    "sieve.create_sieve_script": _with("rule_created"),
    "sieve.create_automation_script": _with("rule_created"),
    "sieve.update_sieve_script": _with("rule_edited"),
    "sieve.delete_sieve_script": _with("rule_deleted"),
    "account.set_signature": _with("signature_set"),
    "account.create_mail_import": _exchange("mail", "import"),
    "account.create_mail_export": _exchange("mail", "export"),
    "account.create_calendar_import": _exchange("calendar", "import"),
    "account.create_calendar_export": _exchange("calendar", "export"),
    "account.create_contacts_import": _exchange("contacts", "import"),
    "account.create_contacts_export": _exchange("contacts", "export"),
    # Attachments
    "mail.fetch_attachments_as_zip": _counted("attachments_zipped", "attachments"),
    "mail.get_attachment_preview": _with("attachment_previewed"),
    "mail.attach_drive_files": _counted("drive_files_attached", "nodes"),
}
