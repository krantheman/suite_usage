"""Write one Usage Event row for each Calendar request worth logging.

The row is written after the response has gone, in its own transaction, so logging never
slows a request down and a failed write never fails one. Set `suite_usage_disabled` in the
site config to stop logging; `suite_usage_keep_days` (default 180) bounds how long rows stay.
"""

from typing import Any

import frappe
from frappe.utils import add_days, now_datetime

from suite_usage import calendar

KEEP_DAYS = 180


def after_request(response: Any, request: Any) -> None:
    """Queue a row for this request when it stands for something a person did in Calendar."""

    if response is None or frappe.conf.get("suite_usage_disabled"):
        return
    session = getattr(frappe.local, "session", None)
    callbacks = getattr(request, "after_response", None)
    if not session or not callbacks:
        return

    user = session.user or "Guest"
    described = calendar.describe(request.method, request.path, frappe.local.form_dict or {}, user)
    if not described:
        return

    event, properties = described
    status = int(getattr(response, "status_code", 200) or 200)
    # db_insert skips the timestamps and owner that insert() would fill in.
    at = now_datetime()
    row = {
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
    callbacks.add(lambda: _write(row))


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
