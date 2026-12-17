"""Follow people as they move around inside Suite's single-page app.

Suite switches between Calendar views and Mail pages in the browser, so after the first
page load the server sees no request for it. `inject` adds a small script to Suite's page
that reports each new Calendar or Mail address to `seen`, and `describe` turns that report
into a `calendar_view_shown` or `mail_page_shown` row. Only the view or area is kept, never
the address, and a person counts once per view or area in each 30-minute window.

The first Calendar view someone lands on after coming into Calendar is a
`calendar_entered` row instead. Calendar opens to the view the person last used, so this
says which view each person has settled on. The bare `/calendar` address, before Calendar
has picked a view, is not logged; the script reports the view it lands on next.

Removing the app removes the script: Suite's page is served without it from then on.
"""

from pathlib import Path
from typing import Any

import frappe

from suite_usage.forms import flag

SEEN = "suite_usage.pages.seen"
SEEN_PATHS = frozenset(f"{prefix}{SEEN}" for prefix in ("/api/method/", "/api/v1/method/", "/api/v2/method/"))
SHOWN = {"calendar_opened": ("calendar_view_shown", "view"), "mail_opened": ("mail_page_shown", "area")}
SCRIPT = b"<script>" + (Path(__file__).parent / "seen.js").read_bytes().strip() + b"</script>"


@frappe.whitelist(methods=["GET"])
def seen(path: str, entered: str | None = None) -> None:
    """Nothing to do here: the after_request hook logs the report."""


def describe(method: str, path: str, form: Any, opened: Any) -> tuple[str, str, dict] | None:
    """Answer the row for a route report, using `opened` to read the address the same way
    as a full page load of it."""

    if method != "GET" or path not in SEEN_PATHS:
        return None
    described = opened("GET", str(form.get("path") or ""))
    if not described or described[1] not in SHOWN:
        return None
    app, event, properties = described
    if event == "calendar_opened" and flag(form.get("entered")):
        if properties["view"] == "default":
            return None
        return app, "calendar_entered", {**properties, "_once": properties["view"]}
    event, key = SHOWN[event]
    return app, event, {**properties, "_once": properties[key]}


def inject(response: Any, request: Any) -> None:
    """Add the route script to Suite's page for a signed-in person."""

    if request.method != "GET" or getattr(response, "status_code", 0) != 200:
        return
    if getattr(response, "mimetype", "") != "text/html" or response.direct_passthrough:
        return
    if frappe.session.user == "Guest" or _root(request.path) not in _suite_roots():
        return
    body = response.get_data()
    if SCRIPT not in body and b"</head>" in body:
        response.set_data(body.replace(b"</head>", SCRIPT + b"</head>", 1))


def _root(path: str) -> str:
    return "/" + path.strip("/").split("/")[0]


def _suite_roots() -> set[str]:
    """The first segment of every address Suite serves its app page on."""

    rules = frappe.get_hooks("website_route_rules") or []
    return {_root(rule["from_route"]) for rule in rules if rule.get("to_route") == "suite"} | {"/"}
