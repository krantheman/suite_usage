"""Name what a Calendar request did, without keeping anything a person wrote.

`describe` reads a request's method, path and arguments and answers an event name with a
few properties, or None for a request that is not worth a row. Properties are counts,
flags and key names only: never a title, description, location, note or email address.
"""

import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from suite_usage.forms import as_list, bucket, email, flag, guests, page_segments, parsed

Props = dict[str, Any]
Described = tuple[str, Props]
Form = Mapping[str, Any]

RPC_PREFIXES = ("/api/v2/method/", "/api/v1/method/", "/api/method/")
SUITE_PREFIX = "/api/suite/calendar/"
FRAPPE_ACCOUNT = "/api/suite/account/frappe"
PAGE_VIEWS = ("month", "week", "day", "agenda", "search", "profile")
EVENT_MODULE = "suite.calendar.doctype.calendar_event.calendar_event"
RSVP_ANSWERS = ("accepted", "tentative", "declined")
# The Suite apps a new event's form can open in: Mail opens it for a date named in a mail.
EVENT_SOURCES = ("calendar", "mail")
LEAVE_ACTIONS = ("approve", "cancel", "delete")
# What someone who is not signed in does on a public booking page.
GUEST_EVENTS = frozenset(
    {"booking_page_viewed", "booking_code_sent", "booking_made", "booking_moved", "booking_cancelled"}
)
# The fields an edit can change, as Suite names them. A key outside this list is never stored.
EVENT_FIELDS = frozenset(
    {
        "calendar_ids",
        "title",
        "start",
        "duration",
        "recurrence_rule",
        "show_without_time",
        "privacy",
        "free_busy_status",
        "description",
        "locations",
        "links",
        "participants",
        "alerts",
        "status",
        "draft",
        "keywords",
        "organizer",
    }
)
DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?")
PRIVACY = ("public", "private", "secret")
DURATIONS = {15: "15m", 30: "30m", 45: "45m", 60: "1h", 90: "90m", 120: "2h"}
IDENTIFYING_KEYS = frozenset({"account", "id", "uid", "master_id", "recurrence_id", "page", "slug", "cmd"})


def describe(method: str, path: str, form: Form, user: str) -> Described | None:
    """Answer the event a request stands for, or None when it is not one we log."""

    if method == "GET" and (path == "/calendar" or path.startswith("/calendar/")):
        return "calendar_opened", {"view": _page_view(path)}

    for prefix in RPC_PREFIXES:
        if path.startswith(prefix):
            reader = RPC.get(path.removeprefix(prefix))
            return reader(form, user) if reader else None

    if path.startswith(SUITE_PREFIX):
        return _describe_resource(method, path.removeprefix(SUITE_PREFIX).strip("/").split("/"), form)

    return _frappe_account(method, path.rstrip("/"))


def _frappe_account(method: str, path: str) -> Described | None:
    """Connecting a Frappe account brings HR holidays and leave into Calendar. A finished
    connection is the Frappe Account row itself; these are the attempts and the disconnects."""

    if method == "POST" and path == f"{FRAPPE_ACCOUNT}/connect":
        return "frappe_connect_started", {}
    if method == "DELETE" and path == FRAPPE_ACCOUNT:
        return "frappe_disconnected", {}
    return None


def _page_view(path: str) -> str:
    segments = path.strip("/").split("/")
    return next((segment for segment in segments if segment in PAGE_VIEWS), "default")


def _window_loaded(form: Form, user: str) -> Described | None:
    """The grid loads about five months around the month on screen; the one-day window is
    the Today list, which reloads on its own and says nothing about what the person did."""

    start, end = _instant(form.get("from_date")), _instant(form.get("to_date"))
    if not start or not end or (end - start).days < 2:
        return None
    # The grid's window starts a month and a week before the month on screen.
    shown = datetime.fromordinal(start.toordinal() + 40)
    today = datetime.now(UTC)
    months = (shown.year - today.year) * 12 + shown.month - today.month
    return "calendar_window_loaded", {"months_from_now": max(-12, min(12, months))}


def _event_created(form: Form, user: str) -> Described:
    app = page_segments()[0]
    source = app if app in EVENT_SOURCES else "other" if app else "unknown"
    return "event_created", {**_event_shape(form, user), "source": source}


def _event_edited(scope: str) -> Callable[[Form, str], Described]:
    def read(form: Form, user: str) -> Described:
        return "event_edited", {"scope": scope, **_event_shape(form, user)}

    return read


def _event_patched(form: Form, user: str) -> Described:
    """Suite sends only the fields the person changed, so their names are what was edited."""

    return "event_edited", {"scope": "all", "changed": sorted(EVENT_FIELDS & set(form))}


def _instance_edited(form: Form, user: str) -> Described:
    patch = parsed(form.get("patch"))
    keys = patch.keys() if isinstance(patch, dict) else ()
    # A patch key is a JMAP path such as participants/<id>/participationStatus: keep the
    # first segment, so no participant id is stored.
    changed = sorted({str(key).split("/")[0] for key in keys})
    return "event_edited", {"scope": "this", "changed": changed}


def _event_deleted(scope: str) -> Callable[[Form, str], Described]:
    def read(form: Form, user: str) -> Described:
        props: Props = {"scope": scope}
        if scope == "all":
            props["count"] = len(as_list(form.get("ids")))
        return "event_deleted", props

    return read


def _rsvp(source: str) -> Callable[[Form, str], Described]:
    def read(form: Form, user: str) -> Described:
        answer = str(form.get("response") or "").lower()
        props: Props = {"answer": answer if answer in RSVP_ANSWERS else "other", "source": source}
        if source == "calendar":
            props["one_occurrence"] = bool(form.get("recurrence_id"))
        return "invite_answered", props

    return read


def _availability(form: Form, user: str) -> Described:
    return "availability_checked", {"people": bucket(len(as_list(form.get("emails"))))}


def _search(form: Form, user: str) -> Described:
    return "event_searched", {
        "has_text": bool(form.get("text")),
        "has_filters": bool(parsed(form.get("filters"))),
    }


def _calendar_edited(form: Form, user: str) -> Described:
    changed = [key for key in ("name", "color", "default", "visible") if form.get(key) not in (None, "")]
    return "calendar_edited", {"changed": changed}


def _named(event: str) -> Callable[[Form, str], Described]:
    return lambda form, user: (event, {})


RPC: dict[str, Callable[[Form, str], Described | None]] = {
    "suite.calendar.api.get_calendar_events_with_shared": _window_loaded,
    "suite.calendar.api.search_calendar_events_with_shared": _search,
    "suite.calendar.api.get_participant_availability": _availability,
    "suite.calendar.api.create_calendar": _named("calendar_created"),
    "suite.calendar.api.edit_calendar": _calendar_edited,
    "suite.calendar.api.delete_calendar": _named("calendar_deleted"),
    f"{EVENT_MODULE}.add_calendar_event": _event_created,
    f"{EVENT_MODULE}.update_calendar_event": _event_edited("all"),
    "suite.calendar.api.edit_calendar_event": _event_patched,
    f"{EVENT_MODULE}.update_calendar_event_instance": _instance_edited,
    "suite.calendar.api.split_calendar_event_series": _event_edited("following"),
    f"{EVENT_MODULE}.delete_calendar_events": _event_deleted("all"),
    f"{EVENT_MODULE}.delete_calendar_event_instance": _event_deleted("this"),
    "suite.calendar.api.delete_calendar_event_series_from": _event_deleted("following"),
    "suite.calendar.api.rsvp_calendar_event": _rsvp("calendar"),
    "suite.calendar.api.invites.rsvp_to_invite": _rsvp("mail"),
    "suite.calendar.api.invites.add_invite_to_calendar": _named("invite_added_from_mail"),
    "suite.calendar.api.invites.get_invite_details": _named("invite_opened_in_mail"),
}


def _describe_resource(method: str, segments: list[str], form: Form) -> Described | None:
    match method, segments:
        case "GET", ["booking-pages", slug]:
            return "booking_page_viewed", {"page": slug}
        case "POST", ["booking-pages", slug, "codes"]:
            return "booking_code_sent", {"page": slug}
        case "POST", ["booking-pages", slug, "bookings"]:
            return "booking_made", {"page": slug}
        case "POST", ["bookings", _, "move"]:
            return "booking_moved", {}
        case "POST", ["bookings", _, "cancel"]:
            return "booking_cancelled", {"by": "guest"}
        case "POST", ["booking-pages", _, "bookings", _, "cancel"]:
            return "booking_cancelled", {"by": "host"}
        case "POST", ["booking-pages"]:
            return "booking_page_created", {}
        case "PATCH", ["booking-pages", _]:
            return "booking_page_edited", {"changed": sorted(set(form) - IDENTIFYING_KEYS)}
        case "DELETE", ["booking-pages", _]:
            return "booking_page_deleted", {}
        case "GET", ["frappe-account", "events"]:
            return "hr_calendar_loaded", {"_once": ""}
        case "GET", ["frappe-account", "leave"]:
            return "leave_form_opened", {"_once": ""}
        case "POST", ["frappe-account", "leave"]:
            return "leave_applied", _leave_shape(form)
        case "POST", ["frappe-account", "leave", "act"]:
            action = str(form.get("action") or "").lower()
            return "leave_acted", {"action": action if action in LEAVE_ACTIONS else "other"}
    return None


def _leave_shape(form: Form) -> Props:
    start, end = _instant(form.get("from_date")), _instant(form.get("to_date"))
    days = (end - start).days + 1 if start and end and end >= start else 0
    return {
        "days": bucket(days),
        "half_day": bool(form.get("half_day_date")),
        "approver_picked": bool(form.get("approver")),
    }


def _event_shape(form: Form, user: str) -> Props:
    """Counts and flags that say what kind of event this is, and nothing it says."""

    others, external = guests([email(participant) for participant in as_list(form.get("participants"))], user)
    hrefs = [str(link.get("href") or "") for link in as_list(form.get("links")) if isinstance(link, dict)]
    alerts = as_list(form.get("alerts"))
    return {
        "guests": bucket(len(others)),
        "external_guests": external,
        "recurring": bool(parsed(form.get("recurrence_rule"))),
        "alerts": "custom" if alerts else "default" if flag(form.get("use_default_alerts")) else "none",
        "video": "meet" if any("/meet/" in href for href in hrefs) else "other" if hrefs else "none",
        "has_location": bool(as_list(form.get("locations"))),
        "all_day": flag(form.get("show_without_time")),
        "duration": _duration(form),
        "titled": bool(str(form.get("title") or "").strip()),
        "has_description": bool(str(form.get("description") or "").strip()),
        "privacy": _privacy(form.get("privacy")),
        "free": str(form.get("free_busy_status") or "").lower() == "free",
        "draft": flag(form.get("draft")),
        "sends_invites": flag(form.get("send_scheduling_messages")),
    }


def _privacy(value: Any) -> str:
    privacy = str(value or "").lower()
    return privacy if privacy in PRIVACY else "default" if not privacy else "other"


def _duration(form: Form) -> str:
    """The length of a timed event, as one of the lengths people pick, or shorter or longer."""

    if flag(form.get("show_without_time")):
        return "all_day"
    match = DURATION.fullmatch(str(form.get("duration") or ""))
    if not match or not any(match.groups()):
        return "unknown"
    days, hours, minutes = (int(part or 0) for part in match.groups())
    total = days * 1440 + hours * 60 + minutes
    return DURATIONS.get(total) or ("shorter" if total < 60 else "longer")


def _instant(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
