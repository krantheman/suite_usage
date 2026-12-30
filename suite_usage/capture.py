"""Write one Usage Event row for each Calendar or Mail request worth logging.

The row is written after the response has gone, in its own transaction, so logging never
slows a request down and a failed write never fails one. Set `suite_usage_disabled` in the
site config to stop logging; `suite_usage_keep_days` (default 180) bounds how long rows stay.
"""

import hashlib
import json
import re
import sys
from typing import Any

import frappe
from frappe.utils import add_days, now_datetime
from suite.composition.http import ORIGINAL_PATH

from suite_usage import calendar, mail, pages

KEEP_DAYS = 180
ONCE_WINDOW = 30 * 60
FAILED_WINDOW = 5 * 60
APPS = (("calendar", calendar.describe), ("mail", mail.describe))
FAILED_APPS = (("calendar", "suite.calendar."), ("mail", "suite.mail."))
METHOD = re.compile(r"[a-z0-9_.]{1,140}")
PHONE_MARKS = ("iPhone", "Android", "Mobi")


def after_request(response: Any, request: Any) -> None:
    """Queue a row for this request when it stands for something a person did in Suite.

    Never raises: Frappe runs after_request hooks in a row, and a failure here would skip
    the hooks after this one."""

    try:
        pages.inject(response, request)
    except Exception:
        frappe.logger("suite_usage").error("Could not add the route script", exc_info=True)
    try:
        row = _row(response, request)
    except Exception:
        frappe.logger("suite_usage").error("Could not describe a request", exc_info=True)
        return
    if row:
        request.after_response.add(lambda: _write(row))
    try:
        _queue_received_reactions(response, request)
    except Exception:
        frappe.logger("suite_usage").error("Could not read a conversation's reactions", exc_info=True)


def _row(response: Any, request: Any) -> dict | None:
    if response is None or frappe.conf.get("suite_usage_disabled"):
        return None
    session = getattr(frappe.local, "session", None)
    if not session or not getattr(request, "after_response", None):
        return None

    user = session.user or "Guest"
    # Suite rewrites /api/suite/... to /api/v2/method/... before the request is handled.
    path = request.environ.get(ORIGINAL_PATH) or request.path
    status = int(getattr(response, "status_code", 200) or 200)
    described = _describe(request.method, path, frappe.local.form_dict or {}, user) or _failed(
        request.path, status
    )
    if not described:
        return None

    app, event, properties = described
    once, window = properties.pop("_once", None), properties.pop("_window", ONCE_WINDOW)
    finish = properties.pop("_finish", None)
    # Anyone can send a request without signing in: keep only booking actions that worked,
    # which Suite rate-limits per address, so strangers cannot fill the table.
    if user == "Guest" and (event not in calendar.GUEST_EVENTS or status >= 400):
        return None
    if once is not None and not first_time(user, event, once, window):
        return None

    return {**_event(request, status, user, app, event, properties), "_finish": finish}


def _event(request: Any, status: int, user: str, app: str, event: str, properties: dict) -> dict:
    # db_insert skips the timestamps and owner that insert() would fill in.
    at = now_datetime()
    return {
        "doctype": "Usage Event",
        "creation": at,
        "modified": at,
        "owner": user,
        "modified_by": user,
        "user": user,
        "app": app,
        "event": event,
        "platform": platform(request.headers.get("User-Agent", "")),
        "ok": int(status < 400),
        "status_code": status,
        "properties": properties,
    }


def _queue_received_reactions(response: Any, request: Any) -> None:
    """Queue a row for each reaction someone else left in a conversation this request read.

    Nothing is asked of Suite when a reaction arrives, so it is counted when it first reaches the
    person. The answer is parsed after the response has gone, and only when it holds a reaction."""

    if frappe.conf.get("suite_usage_disabled") or response is None or response.status_code != 200:
        return
    if not mail.reads_conversation(request.path):
        return
    user = frappe.session.user
    answer = response.get_data()
    if user == "Guest" or b'"reactions"' not in answer:
        return
    event = _event(request, 200, user, "mail", "reaction_received", {})
    request.after_response.add(lambda: _write_received_reactions(event, answer))


def _write_received_reactions(event: dict, answer: bytes) -> None:
    user = event["user"]
    for key, properties in mail.received_reactions(json.loads(answer), user):
        if first_time(user, event["event"], key, KEEP_DAYS * 24 * 60 * 60):
            _write({**event, "properties": properties})


def _describe(method: str, path: str, form: Any, user: str) -> tuple[str, str, dict] | None:
    def opened(method: str, path: str) -> tuple[str, str, dict] | None:
        return _describe(method, path, {}, user)

    if moved := pages.describe(method, path, form, opened):
        return moved
    for app, describe in APPS:
        if described := describe(method, path, form, user):
            return app, *described
    return None


def _failed(path: str, status: int) -> tuple[str, str, dict] | None:
    """A Mail or Calendar call that failed and is logged as nothing else, named by its method.

    `path` is the one Suite handled, so a /api/suite/... route already reads as its method.
    A lapsed session (401) is not a failure of the call. Only a method Suite whitelists counts,
    so made-up names cannot each add a row, and repeats of one failure count once in a few
    minutes, so a retry loop cannot fill the table."""

    if status < 400 or status == 401:
        return None
    method = next((path.removeprefix(p) for p in mail.RPC_PREFIXES if path.startswith(p)), "")
    for app, root in FAILED_APPS:
        if method.startswith(root) and METHOD.fullmatch(method) and _whitelisted(method):
            name = method.removeprefix("suite.")
            return (
                app,
                "request_failed",
                {"method": name, "_once": f"{name}:{status}", "_window": FAILED_WINDOW},
            )
    return None


def _whitelisted(method: str) -> bool:
    """Whether this dotted name is a whitelisted function in a module already loaded. Imports nothing."""

    module, _, name = method.rpartition(".")
    function = getattr(sys.modules.get(module), name, None)
    return function is not None and function in frappe.whitelisted


def first_time(user: str, event: str, key: str, window: int) -> bool:
    """Whether this person has not done this, with this key, in the last `window` seconds.
    Only a hash of the key reaches Redis, and it expires with the window."""

    digest = hashlib.sha256(f"{user}\0{event}\0{key}".encode()).hexdigest()[:32]
    slot = frappe.cache.make_key(f"suite_usage:{digest}")
    # make_key prefixes the site; set_value has no set-if-absent, which this needs.
    added = frappe.cache.set(slot, 1, ex=window, nx=True)  # nosemgrep: frappe-cache-breaks-multitenancy
    return bool(added)


def platform(user_agent: str) -> str:
    """Answer phone for a phone browser or installed phone app, desktop for the rest."""

    return "phone" if any(mark in user_agent for mark in PHONE_MARKS) else "desktop"


def _write(row: dict) -> None:
    """Runs after the response has gone, so a lookup to finish the row costs the person nothing."""

    row = dict(row)
    properties, finish = row["properties"], row.pop("_finish", None)
    if finish:
        try:
            properties = finish(properties)
        except Exception:
            frappe.logger("suite_usage").error("Could not finish a usage event", exc_info=True)
    row["properties"] = frappe.as_json(properties, indent=None)
    try:
        frappe.get_doc(row).db_insert()
        # Runs after the response, outside the request's transaction.
        frappe.db.commit()  # nosemgrep: frappe-manual-commit
    except Exception:
        frappe.db.rollback()
        frappe.logger("suite_usage").error("Could not write a usage event", exc_info=True)


def prune() -> None:
    """Delete rows older than the site's keep window."""

    keep = int(frappe.conf.get("suite_usage_keep_days") or KEEP_DAYS)
    frappe.db.delete("Usage Event", {"creation": ("<", add_days(now_datetime(), -keep))})
