"""Read request arguments that arrive either as JSON bodies or form-encoded strings."""

import json
import re
from typing import Any
from urllib.parse import urlparse

import frappe

WORD = re.compile(r"[a-z][a-z_-]{0,23}")


def parsed(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in ("[", "{"):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def as_list(value: Any) -> list:
    value = parsed(value)
    return value if isinstance(value, list) else []


def as_dict(value: Any) -> dict:
    value = parsed(value)
    return value if isinstance(value, dict) else {}


def flag(value: Any) -> bool:
    return str(value).lower() in ("1", "true")


def bucket(count: int) -> str:
    if count == 0:
        return "0"
    if count <= 3:
        return "1-3"
    return "4-10" if count <= 10 else "10+"


def email(participant: Any) -> str:
    if isinstance(participant, str):
        address = participant
    elif isinstance(participant, dict):
        address = participant.get("email") or participant.get("calendarAddress") or ""
    else:
        return ""
    return str(address).lower().removeprefix("mailto:").strip()


def word(value: Any) -> str:
    """A code-chosen value such as an action name, or "other": a word of lowercase letters
    cannot hold an address, a name with capitals or spaces, or an id with digits."""

    value = str(value or "").lower()
    return value if WORD.fullmatch(value) else "other"


def page_segments() -> list[str]:
    """The path of the page that sent this request, split at its slashes. It names accounts and
    conversations, so a caller compares it or picks a known word from it, and never logs it."""

    request = getattr(frappe.local, "request", None)
    referer = request.headers.get("Referer", "") if request else ""
    try:
        return urlparse(referer).path.strip("/").split("/")
    except ValueError:
        return [""]


def guests(addresses: list[str], own: str) -> tuple[list[str], bool]:
    """Everyone but the sender, and whether any of them is outside the sender's domain."""

    own = own.lower()
    others = [address for address in addresses if address and address != own]
    domain = own.rpartition("@")[2]
    return others, any(address.rpartition("@")[2] != domain for address in others)
