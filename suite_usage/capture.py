"""Write one Usage Event row for each Calendar request worth logging.

The row is written after the response has gone, in its own transaction, so logging never
slows a request down and a failed write never fails one. Set `suite_usage_disabled` in the
site config to stop logging; `suite_usage_keep_days` (default 180) bounds how long rows stay.
"""

from typing import Any

import frappe
from frappe.utils import add_days, now_datetime
from suite.composition.http import ORIGINAL_PATH

from suite_usage import calendar

KEEP_DAYS = 180


def after_request(response: Any, request: Any) -> None:
    """Queue a row for this request when it stands for something a person did in Calendar.

    Never raises: Frappe runs after_request hooks in a row, and a failure here would skip
    the hooks after this one."""

    try:
        row = _row(response, request)
    except Exception:
        frappe.logger("suite_usage").error("Could not describe a request", exc_info=True)
        return
    if row:
        request.after_response.add(lambda: _write(row))


def _row(response: Any, request: Any) -> dict | None:
    if response is None or frappe.conf.get("suite_usage_disabled"):
        return None
    session = getattr(frappe.local, "session", None)
    if not session or not getattr(request, "after_response", None):
        return None

    user = session.user or "Guest"
    # Suite rewrites /api/suite/... to /api/v2/method/... before the request is handled.
    path = request.environ.get(ORIGINAL_PATH) or request.path
    described = calendar.describe(request.method, path, frappe.local.form_dict or {}, user)
    if not described:
        return None

    event, properties = described
    status = int(getattr(response, "status_code", 200) or 200)
    # Anyone can send a request without signing in: keep only booking actions that worked,
    # which Suite rate-limits per address, so strangers cannot fill the table.
    if user == "Guest" and (event not in calendar.GUEST_EVENTS or status >= 400):
        return None

    # db_insert skips the timestamps and owner that insert() would fill in.
    at = now_datetime()
    return {
        "doctype": "Usage Event",
        "creation": at,
        "modified": at,
        "owner": user,
        "modified_by": user,
        "user": user,
        "app": "calendar",
        "event": event,
        "platform": calendar.platform(request.headers.get("User-Agent", "")),
        "ok": int(status < 400),
        "status_code": status,
        "properties": frappe.as_json(properties, indent=None),
    }


def _write(row: dict) -> None:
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
