"""Signed, short-lived marks for addresses a client fetches without its own headers (``?t=``).

A ticket is ``<field>.<field>….<until>.<signature>``: plain fields (letters and digits), the second it runs out
(UTC, seconds since 1970) and 16 bytes of HMAC-SHA256 with the server's key over the purpose and the rest. Nothing is
kept on the server: a ticket holds by its signature and its time alone, so whoever reads one checks on every use what
it stands for (the visit of a guest, an account and its file) as for a request with its own headers.

Users: the visits of guests (``guests.ticket``, TRANS-10) and the playback of a preview by an account
(``preview_tickets``, nextrans-ios: AVPlayer fetches a video without the device's key).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from datetime import UTC, datetime, timedelta

_FIELD = re.compile(r"^[A-Za-z0-9]{1,24}$")


def _signature(purpose: str, payload: str) -> str:
    from ..security import server_key

    digest = hmac.new(server_key(), f"{purpose}:{payload}".encode(), hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def make(purpose: str, fields: list[str], lasts: timedelta) -> tuple[str, datetime]:
    """A ticket for ``fields`` that holds ``lasts`` from now, and the moment it runs out (to the second)."""
    from ..models import utcnow

    if not all(_FIELD.match(field) for field in fields):
        raise ValueError("ticket fields are letters and digits")
    until = int((utcnow() + lasts).timestamp())
    payload = ".".join([*fields, str(until)])
    return f"{payload}.{_signature(purpose, payload)}", datetime.fromtimestamp(until, tz=UTC)


def read(purpose: str, raw: object, count: int, longest: int = 160) -> list[str] | None:
    """The ``count`` fields of a ticket of ``purpose`` while it holds; None for anything else (malformed, signed for
    something else, run out)."""
    from ..models import utcnow

    if not isinstance(raw, str) or len(raw) > longest:
        return None
    parts = raw.split(".")
    if len(parts) != count + 2 or not all(_FIELD.match(part) for part in parts[:-1]):
        return None
    until = parts[-2]
    if not (until.isascii() and until.isdigit()):
        return None
    payload = ".".join(parts[:-1])
    if not hmac.compare_digest(parts[-1], _signature(purpose, payload)) or int(until) < utcnow().timestamp():
        return None
    return parts[:count]
