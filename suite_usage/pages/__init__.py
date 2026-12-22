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

Calendar's quick-create popover makes no request when someone opens its More options, and
its Create sends the same request as the full form. The script reports either choice to
`quick_create`, which `describe` turns into a `quick_create_used` row with only the choice
and whether the popover was making an event or time off.

Removing the app removes the script: Suite's page is served without it from then on.
"""

from pathlib import Path
from typing import Any

import frappe

from suite_usage.forms import flag

PREFIXES = ("/api/method/", "/api/v1/method/", "/api/v2/method/")
SEEN_PATHS = frozenset(f"{prefix}suite_usage.pages.seen" for prefix in PREFIXES)
QUICK_PATHS = frozenset(f"{prefix}suite_usage.pages.quick_create" for prefix in PREFIXES)
QUICK_CHOICES = frozenset({"create", "more"})
QUICK_KINDS = frozenset({"event", "time_off"})
QUICK_WINDOW = 3
SHOWN = {"calendar_opened": ("calendar_view_shown", "view"), "mail_opened": ("mail_page_shown", "area")}
SCRIPT = b"<script>" + (Path(__file__).parent / "seen.js").read_bytes().strip() + b"</script>"


@frappe.whitelist(methods=["GET"])
def seen(path: str, entered: str | None = None) -> None:
    """Nothing to do here: the after_request hook logs the report."""


@frappe.whitelist(methods=["GET"])
def quick_create(choice: str, kind: str) -> None:
    """Nothing to do here: the after_request hook logs the report."""


def describe(method: str, path: str, form: Any, opened: Any) -> tuple[str, str, dict] | None:
    """Answer the row for a route report, using `opened` to read the address the same way
    as a full page load of it."""

    if method == "GET" and path in QUICK_PATHS:
        return _quick_create(str(form.get("choice") or ""), str(form.get("kind") or ""))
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


def _quick_create(choice: str, kind: str) -> tuple[str, str, dict] | None:
    """A choice made in the quick-create popover. A double click counts once."""

    if choice not in QUICK_CHOICES or kind not in QUICK_KINDS:
        return None
    once = f"{choice}:{kind}"
    return (
        "calendar",
        "quick_create_used",
        {"choice": choice, "kind": kind, "_once": once, "_window": QUICK_WINDOW},
    )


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
