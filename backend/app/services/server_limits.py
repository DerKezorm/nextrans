"""The server's own settings of nextrans (TRANS-12): the limits, links for guests on or off, the address for guests and
its check, and the disk of the server nearly full.

* **Limits** are whole numbers above 0 (EC-6); only "Platz je Konto" may be empty, which means no limit. A new limit
  counts for everything put in from now on; what lies in the drawers stays (AC-2, EC-1, EC-11), and a lowered longest
  duration leaves every drawer its expiry (EC-14).
* **The address for guests** is ``https://host[:port]`` and nothing else (EC-2, EC-13); empty, links for guests start
  with the normal address (AC-3, EC-8). ``guest_base`` is what TRANS-10 and TRANS-11 build their links on.
* **"Prüfen"** asks the address from this server for a word only this server knows at that moment (a random one, a
  minute long): it answers only when the address leads back here. The result stays with its moment, and the address
  may be saved whatever it says (AC-4, EC-9, EC-12).
* **The disk nearly full**: 90 % or more of the disk under the data folder in use. The server settings show a band,
  and the operators get a mail, at most once a day (AC-10); without mail only the band (EC-3).
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..errors import error
from ..models import OPERATOR, Account, utcnow
from ..vendor import nexpost
from . import cleanup, settings_service, storage, texts
from .post_store import PostStore

logger = logging.getLogger("nextrans.limits")

#: The fields of the card "Grenzen", their settings, and whether empty is allowed (only the room of an account).
FIELDS: dict[str, tuple[str, bool]] = {
    "largest_file_gb": ("largest_file_gb", False),
    "room_per_account_gb": ("room_per_account_gb", True),
    "mailbox_suggest_gb": ("mailbox_suggest_gb", False),
    "longest_days": ("longest_days", False),
}
#: More than anybody types: 1 PB, a hundred years.
MAXIMUM = {"largest_file_gb": 1024**2, "room_per_account_gb": 1024**2, "mailbox_suggest_gb": 1024**2,
           "longest_days": 36500}
_WHOLE = re.compile(r"^\d+$")

#: From this share of the disk in use on, the server is "nearly full" (AC-10).
NEARLY_FULL_SHARE = 0.9
#: How long "Prüfen" waits for the address for guests in all, however slowly an answer drips in.
CHECK_SECONDS = 5.0
#: The most of an answer "Prüfen" reads; this server's answer is one word.
CHECK_BYTES = 4096
#: The way out for "Prüfen"; tests put a stand-in for the network here.
transport: httpx.BaseTransport | None = None
#: How long a word of "Prüfen" is good for.
WORD_SECONDS = 60.0


# --- Limits -----------------------------------------------------------------------------------------------------------


def clean_limit(field: str, raw: object) -> int | None:
    """A whole number above 0, as a number or as typed; "" or None only where empty is allowed."""
    _key, empty_ok = FIELDS[field]
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if empty_ok:
            return None
        raise error("limit_empty", "This limit cannot be empty.", 422, field=field)
    if isinstance(raw, bool):
        raise error("limit_invalid", "Enter a whole number above 0.", 422, field=field)
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str) and _WHOLE.match(raw.strip()):
        value = int(raw.strip())
    else:
        raise error("limit_invalid", "Enter a whole number above 0.", 422, field=field)
    if value <= 0 or value > MAXIMUM[field]:
        raise error("limit_invalid", "Enter a whole number above 0.", 422, field=field)
    return value


def clean_guest_url(raw: object) -> str:
    """``https://host[:port]`` or ""; anything else refused with what is wrong (EC-2, EC-13)."""
    text = raw.strip() if isinstance(raw, str) else ""
    if not text:
        return ""
    parts = urlsplit(text)
    if parts.scheme.lower() != "https":
        raise error("guest_url_https", "The address for guests must start with https://.", 422)
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise error("guest_url_path", "The address for guests cannot have a path.", 422)
    try:
        cleaned = settings_service.normalize_public_url(text)
    except ValueError as exc:
        raise error("guest_url_invalid", "This is not a valid address.", 422) from exc
    host = urlsplit(cleaned).hostname or ""
    # A name with a dot or "localhost", or an address of numbers: "https://exa mple" and "https://example," are typos.
    if not re.fullmatch(r"[a-z0-9.\-\[\]:]+", host) or host.startswith(".") or host.endswith("."):
        raise error("guest_url_invalid", "This is not a valid address.", 422)
    return cleaned


def guests_allowed(db: Session) -> bool:
    return bool(settings_service.get(db, "guest_links"))


def guest_base(db: Session, request: Request | None = None) -> str:
    """Where links for guests and mailboxes start (AC-3, EC-8): the address for guests, else the normal address (the
    setting, ``NEXTRANS_PUBLIC_URL``), else the address the request came to (behind a trusted proxy its scheme)."""
    own = str(settings_service.get(db, "guest_url") or "").rstrip("/")
    if own:
        return own
    public = settings_service.public_url(db)
    if public:
        return public
    return str(request.base_url).rstrip("/") if request is not None else ""


# --- "Prüfen" ---------------------------------------------------------------------------------------------------------

_words: dict[str, float] = {}
_words_lock = threading.Lock()


def new_word() -> str:
    word = secrets.token_urlsafe(24)
    with _words_lock:
        now = time.monotonic()
        for stale in [known for known, made in _words.items() if now - made > WORD_SECONDS]:
            del _words[stale]
        _words[word] = now
    return word


def knows(word: str) -> bool:
    with _words_lock:
        made = _words.get(word)
        return made is not None and time.monotonic() - made <= WORD_SECONDS


def _fetch(url: str, box: dict[str, Any]) -> bytes:
    """The answer at ``url``, at most ``CHECK_BYTES`` of it; a redirect is no answer (it may lead anywhere)."""
    with httpx.Client(transport=transport, timeout=CHECK_SECONDS, follow_redirects=False) as client:
        box["client"] = client
        with client.stream("GET", url) as answer:
            if answer.status_code != 200:
                return b""
            body = bytearray()
            for chunk in answer.iter_bytes():
                body += chunk
                if len(body) > CHECK_BYTES:
                    return b""
            return bytes(body)


def _ask(url: str) -> bool:
    """Whether ``url`` leads back to this server: it must answer this server's word of the moment, within
    ``CHECK_SECONDS`` in all (a worker whose client is closed after that, however slowly the answer drips)."""
    word = new_word()
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["body"] = _fetch(f"{url}/api/guest-check/{word}", box)
        except Exception as exc:  # noqa: BLE001 (any failure is "does not answer"; its kind goes to the log)
            box["error"] = exc

    worker = threading.Thread(target=work, name="nextrans-guest-check", daemon=True)
    worker.start()
    worker.join(CHECK_SECONDS)
    with _words_lock:
        _words.pop(word, None)
    if worker.is_alive():
        client = box.get("client")
        if isinstance(client, httpx.Client):
            try:
                client.close()
            except Exception:  # noqa: BLE001, S110 (closing a client that hangs; nothing more to do)
                pass
        logger.info("The address for guests did not answer in time url=%s", url)
        return False
    if "error" in box:
        logger.info("The address for guests did not answer url=%s reason=%s", url, type(box["error"]).__name__)
        return False
    return bytes(box.get("body", b"")).strip() == b"nextrans"


def check(db: Session, url: str) -> dict[str, Any]:
    """Asks the address and keeps the result with its moment (EC-12: shown after a reload too, whatever is saved)."""
    found = {"url": url, "ok": _ask(url), "at": utcnow().isoformat()}
    settings_service.save(db, {"guest_check": found})
    logger.info("Address for guests checked url=%s reachable=%s", url, found["ok"])
    return found


# --- The disk of the server -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Disk:
    total: int
    used: int
    free: int
    #: What nextrans itself takes in its data folder.
    nextrans: int

    @property
    def percent(self) -> int:
        return int(self.used * 100 // self.total) if self.total > 0 else 0

    @property
    def nearly_full(self) -> bool:
        return self.total > 0 and self.used >= self.total * NEARLY_FULL_SHARE


def disk() -> Disk:
    folder = get_settings().data_dir
    found = storage.usage(folder)
    return Disk(total=found.total, used=found.used, free=found.free, nextrans=storage.footprint(folder).total)


def disk_view(found: Disk) -> dict[str, Any]:
    return {"total": found.total, "used": found.used, "free": found.free, "nextrans": found.nextrans,
            "percent": found.percent, "nearly_full": found.nearly_full}


def _operators(db: Session) -> list[Account]:
    return list(db.scalars(select(Account).where(Account.role == OPERATOR, Account.deleted_at.is_(None),
                                                 Account.blocked_at.is_(None)).order_by(Account.id)))


def notify_full_disk(db: Session) -> int:
    """At 90 % or more, a mail to every operator with an address, at most once a day (AC-10); answers how many went
    into the outbox. Without a mail server nothing is sent and the day is not taken (EC-3): the band stays."""
    found = disk()
    if not found.nearly_full:
        return 0
    today = utcnow().date().isoformat()
    if settings_service.get(db, "storage_notice_day") == today:
        return 0
    store = PostStore(db)
    if not store.mail_settings().host:
        return 0
    public = settings_service.public_url(db)
    sent = 0
    for account in _operators(db):
        to = nexpost.app_letters.recipient(store, account.id)
        if to is None:
            continue
        language = texts.language_of(to.language)
        said = texts.words(language)["storage"]
        try:
            letter = nexpost.app_letters.write(
                to, kind="storage", subject=said["subject"], language=language,
                paragraphs=[texts.fill(said["text"], percent=found.percent, free=texts.size(found.free, language),
                                       total=texts.size(found.total, language)), said["hint"]],
                link=f"{public}/settings/storage" if public else "", action=said["action"] if public else "",
                footer=said["footer"], key=f"storage:{today}:{account.id}",
            )
        except (nexpost.MailError, ValueError) as exc:
            logger.warning("Storage mail not queued reason=%s", type(exc).__name__)
            continue
        nexpost.outbox.queue(store, letter)
        sent += 1
    settings_service.save(db, {"storage_notice_day": today}, commit=False)
    db.commit()
    if sent:
        logger.warning("The disk of nextrans is %s %% full; the operators were told by mail", found.percent)
    return sent


def _watch_disk() -> None:
    from ..db import SessionLocal

    with SessionLocal() as db:
        notify_full_disk(db)


cleanup.register("disk", _watch_disk, every=600)
