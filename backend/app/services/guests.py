"""What the link for guests (TRANS-10) and the mailbox (TRANS-11) share: the pages a person without an account opens.

- **Addresses** are 192 random bits (``secrets.token_urlsafe(24)``); the server keeps their SHA-256 to find them and
  the token sealed with its key, so that the owner copies the same address again. They start with the address for
  guests (TRANS-12), which must be https: without it and with a plain http address nothing is made.
- **Passwords** are hashed like an account's (Argon2, ``security.hash_password``); ``password_mark`` changes with every
  new one, so a guest who gave an older one is asked again at once. Guessing is braked per sender and per address
  (the brake of the shared module konten, as the sign-in): a few free tries, then waits that double.
- **A guest is a key**, random, kept by the guest's browser: a tab for a link (``sessionStorage``, one visit per tab),
  the browser for a mailbox (``localStorage``, the guest's own drops). The server keeps only its hash.
- **An address of a drawer that ran out** says "abgelaufen" as long as the drawer's note is kept, never its name
  (``expired_guest_tokens``); every other address that does not hold says only that it no longer holds.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Callable
from datetime import timedelta

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import client_ip
from ..errors import detail, error
from ..models_drawers import ExpiredGuestToken, LapsedGuestToken
from ..vendor.nexkonten.brake import BRAKE
from . import server_limits, tickets

#: The longest password a guest page takes (Argon2 hashes any length; this keeps a request small).
PASSWORD_MAX = 200
#: The longest key a browser may bring.
KEY_MAX = 64
_KEY = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

def new_token() -> str:
    return secrets.token_urlsafe(24)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def key_hash(key: str) -> str:
    return hashlib.sha256(f"guest-key:{key}".encode()).hexdigest()


def clean_key(raw: object) -> str:
    """A key the browser brought, or "" when it brought none or something else."""
    return raw if isinstance(raw, str) and _KEY.match(raw) else ""


def new_key() -> str:
    return secrets.token_urlsafe(24)


def new_mark() -> str:
    return secrets.token_hex(8)


#: How long a ticket of a visit holds: the addresses of downloads and pictures carry it instead of the visit's key
#: (TRANS-10), the page fetches a new one with every look and before every download.
TICKET_FOR = timedelta(hours=12)
TICKET_PURPOSE = "guest-ticket"


def ticket(visit_id: int) -> str:
    """A visit's mark for the addresses a browser fetches without its own headers (a download, a picture, a video):
    the key itself stays in the tab, never in an address, a log or a history (TRANS-10)."""
    return tickets.make(TICKET_PURPOSE, [str(visit_id)], TICKET_FOR)[0]


def ticket_visit(raw: object) -> int | None:
    """The visit a ticket names while it holds; None for anything else."""
    fields = tickets.read(TICKET_PURPOSE, raw, 1, longest=80)
    if fields is None or not (fields[0].isascii() and fields[0].isdigit()):
        return None
    return int(fields[0])


def base(db: Session, request: Request) -> str:
    return server_limits.guest_base(db, request)


def https_ok(db: Session, request: Request) -> bool:
    """Whether links can be made (TRANS-10 AC-14, TRANS-11 AC-15): the address they start with is https."""
    return base(db, request).lower().startswith("https://")


def allowed(db: Session) -> bool:
    return server_limits.guests_allowed(db)


def may_make(db: Session, request: Request) -> None:
    if not allowed(db):
        raise error("share_guest_off", "The operator switched links for guests off.", 403)
    if not https_ok(db, request):
        raise error("guest_needs_https", "Links for guests need an https address.", 409)


# --- Guessing ---------------------------------------------------------------------------------------------------------


def brake_keys(request: Request, what: str, row_id: int) -> list[str]:
    """The sender (30 free tries over every guest password it guesses) and the address (5 free, whoever guesses it).
    The sender's count is its own for guest passwords (``sender:guest-<address>``): guessing at a link never holds
    up the same sender's sign-in, and a braked sign-in never holds up a guest (TRANS-10 F8)."""
    return [f"sender:guest-{client_ip(request)}", f"guest{what}:{row_id}"]


def claim(keys: list[str]) -> None:
    wait = BRAKE.claim(keys)
    if wait > 0:
        seconds = max(1, int(wait + 0.999))
        raise HTTPException(status_code=429, headers={"Retry-After": str(seconds)},
                            detail=detail("too_many_attempts", "Too many attempts. Try again later.",
                                          retry_after=seconds))


def succeeded(keys: list[str]) -> None:
    BRAKE.succeeded(keys)


def check_password(request: Request, what: str, row_id: int, password_hash: str, given: object) -> None:
    """The guest's password against the address's, braked; wrong: 401 ``guest_password_wrong``."""
    keys = brake_keys(request, what, row_id)
    claim(keys)
    from ..security import verify_password

    text = given if isinstance(given, str) else ""
    if not text or len(text) > PASSWORD_MAX or not verify_password(text, password_hash):
        raise error("guest_password_wrong", "The password is not right.", 401)
    succeeded(keys)


# --- Addresses that no longer hold ------------------------------------------------------------------------------------

#: Per kind of address, how to find the token hashes of a drawer's addresses (link, mailbox): remembered when the
#: drawer runs out, for the page "abgelaufen".
TOKEN_SOURCES: list[Callable[[Session, int], list[str]]] = []


def remember_expired(db: Session, drawer_id: int) -> None:
    """The drawer ran out (``expiry._remember``): its addresses say "abgelaufen" from now on."""
    for source in TOKEN_SOURCES:
        for found in source(db, drawer_id):
            if db.get(ExpiredGuestToken, found) is None:
                db.add(ExpiredGuestToken(token_hash=found, expired_id=drawer_id))
    db.flush()


def gone(db: Session, token: str) -> HTTPException:
    """The answer for an address that does not hold: "abgelaufen" for one of a drawer that ran out (EC-2), else only
    that it no longer holds (EC-5); neither names the drawer."""
    if token and len(token) <= 100 and (
            db.scalar(select(ExpiredGuestToken.token_hash).where(ExpiredGuestToken.token_hash == token_hash(token)))
            or db.get(LapsedGuestToken, token_hash(token)) is not None):
        # A drawer that ran out, or the own time of a link or mailbox of a drawer that stays (TRANS-14 AC-17).
        return error("guest_expired", "This link expired.", 410)
    return error("guest_gone", "This link no longer holds.", 404)


def expired() -> HTTPException:
    return error("guest_expired", "This link expired.", 410)
