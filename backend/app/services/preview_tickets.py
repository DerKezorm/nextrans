"""A short-lived address to play the preview of one file (nextrans-ios): a player such as AVPlayer fetches a video
by itself, in ranges, and cannot be trusted with the device's key in a header. It gets the preview's address with a
ticket (``?t=``, ``services/tickets``) instead.

A ticket names the account, the file and the way it was asked for (the device, the API key or the browser session,
``source_of``), and holds 30 minutes. It is checked on every request as the preview itself is: the account is still
in, the way it came in is still there (a disconnected device, a revoked key or a signed-out session end its tickets),
the account still reaches the drawer (a share taken back, a drawer run out), the file is still there. Like every
preview it is never a pickup and never "seen".
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..errors import error
from ..models import Account as AccountRow
from ..models import ApiKey, ApiToken, AuthSession, utcnow
from ..security import SESSION_COOKIE, account_out, hash_token
from . import tickets

PURPOSE = "preview-ticket"
#: How long a ticket holds: long enough for a whole film, since a player fetches pieces until the end and cannot swap
#: its address halfway. Every request checks the account, the device or key, the share and the file again, so taking
#: any of them back ends the ticket at once; the time only bounds an address that leaked.
LASTS = timedelta(hours=6)

DEVICE, KEY, SESSION = "d", "k", "s"


def source_of(request: Request) -> str:
    """The way the request came in (``require_account`` ran before): ``d<device>``, ``k<key>`` or ``s<session>``."""
    device = getattr(request.state, "device", None)
    if device is not None:
        return f"{DEVICE}{int(device.id)}"
    key = getattr(request.state, "api_key", None)
    if key is not None:
        return f"{KEY}{int(key.id)}"
    with SessionLocal() as db:
        found = db.scalar(select(AuthSession.id).where(
            AuthSession.token_hash == hash_token(request.cookies.get(SESSION_COOKIE) or "")))
    if found is None:
        raise error("sign_in_required", "Sign in first.", 401)
    return f"{SESSION}{found}"


def make(account_id: int, entry_id: int, source: str) -> tuple[str, datetime]:
    return tickets.make(PURPOSE, [str(account_id), str(entry_id), source], LASTS)


def _invalid() -> Exception:
    return error("ticket_invalid", "This address is no longer valid. Ask for a new one.", 403)


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _still_there(db: Session, account_id: int, source: str) -> bool:
    kind, number = source[:1], source[1:]
    if not (number.isascii() and number.isdigit()):
        return False
    now = utcnow()
    if kind == DEVICE:
        device = db.get(ApiToken, int(number))
        return device is not None and device.account_id == account_id and device.blocked_at is None
    if kind == KEY:
        key = db.get(ApiKey, int(number))
        return (key is not None and key.account_id == account_id and key.blocked_at is None
                and (key.expires_at is None or _aware(key.expires_at) > now))
    if kind == SESSION:
        session = db.get(AuthSession, int(number))
        return session is not None and session.account_id == account_id and _aware(session.expires_at) > now
    return False


def account_of(raw: object, entry_id: int) -> int:
    """The account a ticket stands for, if it was made for this file and everything it names still holds; else
    403 ``ticket_invalid``. Reaching the drawer and the file is checked by the route, as for any preview."""
    fields = tickets.read(PURPOSE, raw, 3)
    if fields is None or not all(field.isascii() and field.isdigit() for field in fields[:2]):
        raise _invalid()
    account_id, named = int(fields[0]), int(fields[1])
    if named != entry_id:
        raise _invalid()
    with SessionLocal() as db:
        if account_out(db.get(AccountRow, account_id)) or not _still_there(db, account_id, fields[2]):
            raise _invalid()
    return account_id
