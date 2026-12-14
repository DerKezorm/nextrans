"""Drawers (TRANS-2): names, the limits of the server, who may do what, the room an owner takes, and making, changing
and deleting a drawer.

Access has three levels (``models_drawers``): the owner, ``edit`` and ``read`` (the words of the module ``teilen``).
Everything that changes a drawer's contents asks for ``edit``; renaming, its look and deleting it only the owner
(TRANS-2 EC-3, EC-7). A drawer nobody may see answers exactly like one that is not there, and so does one that ran
out: from its moment on nobody reaches it (TRANS-6), even before the sweep of TRANS-6 removes it.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, case, delete, func, or_, select
from sqlalchemy.orm import Session

from ..errors import error
from ..models import Account, utcnow
from ..models_drawers import EDIT, FILE, LEVELS, OWNER, READ, Drawer, DrawerShare, Entry, Upload
from . import account_cleanup, backup_hooks, blobs, live, settings_service

logger = logging.getLogger("nextrans.drawers")

#: Longest names. A drawer's name shows in lists and mails; an entry's is a file name (255 on every common system).
DRAWER_NAME_MAX = 200
ENTRY_NAME_MAX = 255
GIB = 1024**3

#: The twelve colours a drawer can carry, as nexnotes' folders (the page's ``drawers/palette.ts``); or an own
#: ``#rrggbb``, or none.
COLORS = ("honey", "orange", "red", "berry", "violet", "blue", "sky", "teal", "green", "lime", "gray", "silver")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
#: A symbol of the kit's catalogue: lucide's names are lower case words with dashes.
_SYMBOL = re.compile(r"^[a-z0-9-]{1,48}$")

#: A moment may lie this much beyond the longest duration: a fixed duration keeps the hour on the creator's clock, so
#: a change to or from summer time makes it an hour longer (TRANS-6 EC-17); and the dialog stood open a while.
EXPIRY_SLACK = timedelta(hours=1, minutes=10)


# --- Names ------------------------------------------------------------------------------------------------------------


def fold(name: str) -> str:
    """A name as two names are compared: "Foto.jpg" and "foto.jpg" are the same (TRANS-3 EC-9). Like ``db._fold``."""
    return unicodedata.normalize("NFC", name).casefold()


#: Marks that turn the direction of text or are not seen at all: "rechnung\u202egpj.exe" shows as "rechnungexe.jpg".
_HIDDEN = frozenset("\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def clean_name(raw: object, *, limit: int) -> str:
    """Blanks at the edges go, nothing left is empty, a slash is refused (TRANS-2 EC-10, TRANS-3 EC-12, TRANS-4
    EC-11). "." and ".." and control characters are no names either: in a ZIP they would climb out of its folder;
    nor marks of direction and other unseen marks (``_HIDDEN``), which make a name look like another."""
    if not isinstance(raw, str):
        raise error("name_empty", "The name is empty.", 422)
    text = raw.strip()
    if not text:
        raise error("name_empty", "The name is empty.", 422)
    if "/" in text:
        raise error("name_slash", "A name cannot contain a slash.", 422)
    if text in (".", "..") or any(ord(char) < 32 or ord(char) == 127 or char in _HIDDEN for char in text):
        raise error("name_invalid", "This name is not possible.", 422)
    if len(text) > limit:
        raise error("name_too_long", f"A name has at most {limit} characters.", 422, maximum=limit)
    return text


# --- The server's limits ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Limits:
    #: "Längste Dauer" (TRANS-12; 90 days from the start).
    longest_days: int
    #: "Größte Datei" in bytes (TRANS-12; 20 GB from the start).
    largest_file: int
    #: "Platz je Konto" in bytes; None: no limit (from the start).
    room: int | None


def limits(db: Session) -> Limits:
    longest = settings_service.get(db, "longest_days")
    largest = settings_service.get(db, "largest_file_gb")
    room = settings_service.get(db, "room_per_account_gb")
    return Limits(
        longest_days=longest if isinstance(longest, int) and longest > 0 else 90,
        largest_file=(largest if isinstance(largest, int) and largest > 0 else 20) * GIB,
        room=room * GIB if isinstance(room, int) and room > 0 else None,
    )


def limits_view(found: Limits, db: Session | None = None) -> dict[str, Any]:
    """The limits the page needs; with ``db`` also what TRANS-10 and TRANS-11 ask before they offer a link: whether
    links for guests are allowed at all (TRANS-12 AC-9) and the limit a new mailbox starts with (AC-11)."""
    view = {"longest_days": found.longest_days, "largest_file": found.largest_file, "room": found.room}
    if db is not None:
        suggest = settings_service.get(db, "mailbox_suggest_gb")
        view["guest_links"] = bool(settings_service.get(db, "guest_links"))
        view["mailbox_suggest"] = (suggest if isinstance(suggest, int) and suggest > 0 else 5) * GIB
    return view


# --- Who may do what --------------------------------------------------------------------------------------------------


def _rank(level: str | None) -> int:
    return LEVELS.index(level) + 1 if level in LEVELS else 0


def at_least(level: str | None, need: str) -> bool:
    return _rank(level) >= _rank(need)


def level_of(db: Session, drawer: Drawer, account_id: int) -> str | None:
    """``owner``, ``edit``, ``read`` or None."""
    if drawer.owner_id == account_id:
        return OWNER
    shared = db.scalar(select(DrawerShare.level).where(DrawerShare.drawer_id == drawer.id,
                                                       DrawerShare.account_id == account_id))
    return shared if shared in (READ, EDIT) else None


def is_expired(drawer: Drawer, now: datetime | None = None) -> bool:
    """Whether the drawer ran out; a drawer that stays never does (TRANS-14)."""
    return drawer.expires_at is not None and drawer.expires_at <= (now or utcnow())


def alive(moment: datetime) -> ColumnElement[bool]:
    """The drawers that have not run out at ``moment``: those that stay (TRANS-14) and those whose moment lies later."""
    return or_(Drawer.expires_at.is_(None), Drawer.expires_at > moment)


def stays(drawer: Drawer) -> bool:
    """A drawer that stays while its contents run out (TRANS-14)."""
    return drawer.content_days is not None


def in_order(rows: list[Any], drawer_of: Any = None) -> list[Any]:
    """The order of the sidebar (TRANS-2 AC-8, TRANS-14 AC-7): drawers that stay first, by name without regard to
    case, then the others, soonest to run out first."""
    from ..db import sort_key

    pick = drawer_of or (lambda row: row)
    staying = sorted((row for row in rows if pick(row).expires_at is None),
                     key=lambda row: (sort_key(pick(row).name), pick(row).id))
    running = sorted((row for row in rows if pick(row).expires_at is not None),
                     key=lambda row: (pick(row).expires_at, pick(row).id))
    return staying + running


def reach(db: Session, drawer_id: int, account_id: int, need: str = READ) -> tuple[Drawer, str]:
    """The drawer and the account's level, if it reaches the drawer at all; otherwise "not found". Reached but below
    ``need``: refused with ``read_only`` (edit) or ``owner_only``."""
    drawer = db.get(Drawer, drawer_id)
    level = level_of(db, drawer, account_id) if drawer is not None else None
    if drawer is None or level is None or is_expired(drawer):
        raise error("not_found", "Not found.", 404)
    if not at_least(level, need):
        if need == OWNER:
            raise error("owner_only", "Only the owner of the drawer may do this.", 403)
        raise error("read_only", "You may only read in this drawer.", 403)
    if stays(drawer):
        # Files whose time has come are gone from this minute on, even before the round removes them (TRANS-14 AC-4).
        from . import content

        content.sweep_drawer(db, drawer)
    return drawer, level


# --- The room an owner takes ------------------------------------------------------------------------------------------


def room_used(db: Session, owner_id: int, now: datetime | None = None) -> int:
    """Bytes in the owner's drawers that have not run out, whoever put them in (TRANS-3 EC-7), and the files still
    on their way into them (they take their room from their first byte)."""
    moment = now or utcnow()
    files = db.scalar(
        select(func.coalesce(func.sum(Entry.size), 0)).join(Drawer, Drawer.id == Entry.drawer_id)
        .where(Drawer.owner_id == owner_id, alive(moment), Entry.kind == FILE, Entry.missing.is_(False))
    )
    coming = db.scalar(
        select(func.coalesce(func.sum(Upload.length), 0)).join(Drawer, Drawer.id == Upload.drawer_id)
        .where(Drawer.owner_id == owner_id, alive(moment))
    )
    return int(files or 0) + int(coming or 0)


# --- Views ------------------------------------------------------------------------------------------------------------


def person(row: Account | None) -> dict[str, Any] | None:
    """Somebody as the page names them: id, the name shown, the stamp of the picture; a deleted account is "gone"."""
    if row is None:
        return None
    return {
        "id": row.id,
        "name": row.display_name or row.name,
        "avatar": row.avatar_at.isoformat() if row.avatar_at else None,
        "gone": row.deleted_at is not None,
    }


def _contents(db: Session, ids: list[int]) -> dict[int, tuple[int, int]]:
    """Files and bytes per drawer (an entry whose file is missing counts as an entry, not as bytes)."""
    if not ids:
        return {}
    rows = db.execute(
        select(Entry.drawer_id, func.count(Entry.id),
               func.coalesce(func.sum(case((Entry.missing.is_(False), Entry.size), else_=0)), 0))
        .where(Entry.drawer_id.in_(ids), Entry.kind == FILE).group_by(Entry.drawer_id)
    )
    return {int(drawer): (int(count), int(size)) for drawer, count, size in rows}


def contents_of(db: Session, drawer_id: int) -> tuple[int, int]:
    """Files and bytes of one drawer."""
    return _contents(db, [drawer_id]).get(drawer_id, (0, 0))


def view(drawer: Drawer, level: str, owner: Account | None, contents: tuple[int, int]) -> dict[str, Any]:
    from .expiry import notice_at

    notice = notice_at(drawer)
    return {
        "id": drawer.id,
        "name": drawer.name,
        "color": drawer.color,
        "icon": drawer.icon,
        "created_at": drawer.created_at.isoformat(),
        "expires_at": drawer.expires_at.isoformat() if drawer.expires_at is not None else None,
        # A drawer that stays (TRANS-14): the days after which each file goes; None for one that runs out.
        "content_days": drawer.content_days,
        # From when the band "Läuft morgen ab" shows (TRANS-6 AC-1, AC-6); None for a drawer set to last a day (EC-1).
        "notice_at": notice.isoformat() if notice is not None else None,
        "level": level,
        "owner": person(owner),
        "files": contents[0],
        "bytes": contents[1],
    }


def listing(db: Session, account_id: int) -> dict[str, Any]:
    """The sidebar: the own drawers and the shared ones, each those that stay first by name, then soonest to run out
    first (TRANS-2 AC-8, TRANS-14 AC-7)."""
    now = utcnow()
    own = in_order(list(db.scalars(select(Drawer).where(Drawer.owner_id == account_id, alive(now)))))
    shared_rows = in_order([tuple(row) for row in db.execute(
        select(Drawer, DrawerShare.level).join(DrawerShare, DrawerShare.drawer_id == Drawer.id)
        .where(DrawerShare.account_id == account_id, Drawer.owner_id != account_id, alive(now))
    )], lambda row: row[0])
    # What has run out of a drawer that stays is gone before anything is counted (TRANS-14 AC-4, EC-21).
    from . import content

    for drawer in [*own, *(row for row, _level in shared_rows)]:
        if stays(drawer):
            content.sweep_drawer(db, drawer, now)
    contents = _contents(db, [row.id for row in own] + [row.id for row, _level in shared_rows])
    me = db.get(Account, account_id)
    owners = {row.id: row for row in db.scalars(select(Account).where(
        Account.id.in_({drawer.owner_id for drawer, _level in shared_rows})))}
    return {
        "own": [view(row, OWNER, me, contents.get(row.id, (0, 0))) for row in own],
        "shared": [view(row, level, owners.get(row.owner_id), contents.get(row.id, (0, 0)))
                   for row, level in shared_rows if level in (READ, EDIT)],
        "limits": limits_view(limits(db), db),
    }


# --- Making, changing, deleting ---------------------------------------------------------------------------------------


def clean_look(color: object, icon: object) -> tuple[str, str]:
    paint = color if isinstance(color, str) else ""
    if paint and paint not in COLORS and not _HEX.match(paint):
        raise error("invalid_input", "The input is not valid.", 422, fields=["color"])
    symbol = icon if isinstance(icon, str) else ""
    if symbol and not _SYMBOL.match(symbol):
        raise error("invalid_input", "The input is not valid.", 422, fields=["icon"])
    return paint, symbol


def check_content_days(db: Session, raw: object) -> int:
    """The days after which each file of a drawer that stays goes (TRANS-14 AC-14, EC-18): a whole number from 1 to
    the longest duration of the server; nothing else, not even "7" or 7.0."""
    longest = limits(db).longest_days
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= longest:
        raise error("content_days_invalid", f"Choose a whole number of days from 1 to {longest}.", 422,
                    days=longest, fields=["content_days"])
    return raw


def check_expiry(db: Session, moment: datetime) -> datetime:
    """Not in the past (TRANS-2 EC-1), not beyond the longest duration (EC-4); to the minute (TRANS-6 AC-8)."""
    if moment.tzinfo is None:
        raise error("invalid_input", "The input is not valid.", 422, fields=["expires_at"])
    moment = moment.astimezone(UTC).replace(second=0, microsecond=0)
    now = utcnow()
    if moment <= now:
        raise error("expiry_past", "The drawer would run out in the past.", 422)
    longest = limits(db).longest_days
    if moment > now + timedelta(days=longest) + EXPIRY_SLACK:
        raise error("expiry_too_far", f"A drawer lasts at most {longest} days.", 422, days=longest)
    return moment


#: Keys of "Anlegen" already answered, per account, for ten minutes: a second click or a sent-again form gives the
#: same drawer, never a second one (TRANS-2 EC-12).
_made: dict[tuple[int, str], tuple[float, int]] = {}
_made_lock = threading.Lock()
MADE_SECONDS = 600


def create(db: Session, owner: Account, *, name: object, expires_at: datetime | None, color: object, icon: object,
           key: str = "", content_days: object = None) -> Drawer:
    """A drawer that runs out at ``expires_at``, or, with ``content_days``, one that stays while each file in it goes
    that many days after it came (TRANS-14 AC-2)."""
    with _made_lock:
        now = time.monotonic()
        for stale in [found for found, (when, _id) in _made.items() if now - when > MADE_SECONDS]:
            del _made[stale]
        known = _made.get((owner.id, key)) if key else None
        if known is not None:
            existing = db.get(Drawer, known[1])
            if existing is not None:
                return existing
        text = clean_name(name, limit=DRAWER_NAME_MAX)
        paint, symbol = clean_look(color, icon)
        if content_days is not None:
            days: int | None = check_content_days(db, content_days)
            moment = None
        elif expires_at is not None:
            days, moment = None, check_expiry(db, expires_at)
        else:
            raise error("invalid_input", "The input is not valid.", 422, fields=["expires_at"])
        drawer = Drawer(owner_id=owner.id, name=text, color=paint, icon=symbol, expires_at=moment,
                        content_days=days, expiry_set_at=utcnow())
        db.add(drawer)
        db.commit()
        if key:
            _made[(owner.id, key)] = (now, drawer.id)
    logger.info("Drawer made id=%s by=%s", drawer.id, owner.name)
    return drawer


def change(db: Session, drawer: Drawer, changes: dict[str, Any]) -> Drawer:
    """Name, colour, symbol: only what is given; whoever saves last wins (TRANS-2 EC-13)."""
    if "name" in changes:
        drawer.name = clean_name(changes["name"], limit=DRAWER_NAME_MAX)
    if "color" in changes or "icon" in changes:
        paint, symbol = clean_look(changes.get("color", drawer.color), changes.get("icon", drawer.icon))
        drawer.color, drawer.icon = paint, symbol
    live.touch_drawer(db, drawer.id)
    db.commit()
    return drawer


def remove(db: Session, drawer_id: int, *, commit: bool = True) -> None:
    """The drawer and everything in it, at once and for good (TRANS-2 AC-5): the rows in one transaction, then the
    files on disk (a download in progress runs to its end, ``services/blobs``)."""
    from . import uploads

    gone = list(db.scalars(select(Entry.blob).where(Entry.drawer_id == drawer_id, Entry.blob != "")))
    parts = list(db.scalars(select(Upload.id).where(Upload.drawer_id == drawer_id)))
    live.touch_drawer(db, drawer_id)
    db.execute(delete(Drawer).where(Drawer.id == drawer_id))
    if commit:
        db.commit()
    else:
        db.flush()
    uploads.drop_parts(parts)
    blobs.discard(gone)


# --- What the accounts side asks of the drawers ----------------------------------------------------------------------


def _counts(db: Session, account_id: int) -> account_cleanup.Counts:
    now = utcnow()
    own = list(db.scalars(select(Drawer.id).where(Drawer.owner_id == account_id, alive(now))))
    files = sum(count for count, _size in _contents(db, own).values())
    shared = db.scalar(select(func.count(func.distinct(DrawerShare.drawer_id))).where(DrawerShare.drawer_id.in_(own)))
    return account_cleanup.Counts(drawers=len(own), files=files, shared=int(shared or 0),
                                  bytes=room_used(db, account_id, now))


def _purged(db: Session, account_id: int) -> None:
    """An account gone for good takes its drawers with it; what it put into other drawers stays ("von gelöschtem
    Konto", TRANS-4 EC-7: the column goes empty with the account)."""
    for drawer_id in list(db.scalars(select(Drawer.id).where(Drawer.owner_id == account_id))):
        remove(db, drawer_id, commit=False)


account_cleanup.register_counter(_counts)
account_cleanup.on_purged(_purged)
backup_hooks.count("drawers", "drawers")
