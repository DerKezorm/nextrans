""""Zuletzt abgelegt" (nextrans-ios SRV-5, TRANSIOS-9): every file in every drawer the account sees, its own and those
shared with it, the newest first, a page at a time.

* **Order** is the moment a file finished arriving (``Entry.created_at``; an upload under way or given up is no file
  yet). Renaming or moving a file keeps its place (TRANSIOS-9 AC-10).
* **Seen** is a drawer the account reaches as in its list: not run out, shared with "Lesen" or "Bearbeiten". What has
  run out of a drawer that stays goes before anything is listed (TRANS-14 AC-4).
* **A page** ends with ``next``, the cursor of the page after it (``None`` at the end). The cursor is the moment and
  the id of the last file: a file that arrives meanwhile never pushes one twice onto two pages.
* Opening the list sees nothing: a file stays "Neu" until it is opened, saved or its drawer marked seen.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ..errors import error
from ..models import Account, utcnow
from ..models_drawers import EDIT, FILE, FOLDER, OWNER, READ, Drawer, DrawerShare, Entry, Unseen
from . import blobs, drawers, previews

#: Files per page unless the app asks for another number; and the most it may ask for.
PAGE = 50
MOST = 200

_CURSOR = re.compile(r"^([0-9]{1,20})\.([0-9]{1,18})$")


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _micros(moment: datetime) -> int:
    """Exactly, to the microsecond (a float of seconds would round)."""
    return (moment - _EPOCH) // timedelta(microseconds=1)


def cursor_of(entry: Entry) -> str:
    return f"{_micros(entry.created_at)}.{entry.id}"


def _parse(raw: str) -> tuple[datetime, int]:
    found = _CURSOR.match(raw)
    if found is None:
        raise error("invalid_input", "The input is not valid.", 422, fields=["cursor"])
    micros = int(found.group(1))
    try:
        moment = _EPOCH + timedelta(microseconds=micros)
    except OverflowError:
        raise error("invalid_input", "The input is not valid.", 422, fields=["cursor"]) from None
    return moment, int(found.group(2))


def seen_drawers(db: Session, account_id: int) -> dict[int, tuple[Drawer, str]]:
    """The drawers of the list: own ones and those shared with the account, not run out; with the account's level."""
    now = utcnow()
    found = {drawer.id: (drawer, OWNER)
             for drawer in db.scalars(select(Drawer).where(Drawer.owner_id == account_id, drawers.alive(now)))}
    for drawer, level in db.execute(
            select(Drawer, DrawerShare.level).join(DrawerShare, DrawerShare.drawer_id == Drawer.id)
            .where(DrawerShare.account_id == account_id, Drawer.owner_id != account_id, drawers.alive(now))):
        if level in (READ, EDIT):
            found[drawer.id] = (drawer, level)
    for drawer, _level in list(found.values()):
        if drawers.stays(drawer):
            from . import content

            content.sweep_drawer(db, drawer, now)
    return found


def _drawer_view(drawer: Drawer, level: str, owner: Account | None) -> dict[str, Any]:
    """What a line says of its drawer: name, colour, symbol, how it runs out, the level, and for a shared one its owner
    (the list shows the owner's picture there, TRANSIOS-3 AC-3)."""
    return {
        "id": drawer.id,
        "name": drawer.name,
        "color": drawer.color,
        "icon": drawer.icon,
        "expires_at": drawer.expires_at.isoformat() if drawer.expires_at is not None else None,
        "content_days": drawer.content_days,
        "level": level,
        "owner": drawers.person(owner),
    }


def _thumb(entry: Entry) -> tuple[str, str | None]:
    """The kind of the file's preview (``image``, ``video``, ``audio``, ``pdf``, ``text``, ``none``) by its bytes, and
    the address of its small picture for a picture (``None`` for anything else and a missing file)."""
    if entry.missing:
        return previews.NONE, None
    found = previews.kind_of(entry.name, entry.blob, entry.size)
    kind = previews.IMAGE if found.kind in (previews.HEIC, previews.SVG) else found.kind
    if found.kind in (previews.IMAGE, previews.HEIC):
        return kind, f"/api/previews/entries/{entry.id}/thumb?s={blobs.stamp(entry.blob)}"
    return kind, None


def page(db: Session, account_id: int, *, cursor: str | None = None, limit: int = PAGE) -> dict[str, Any]:
    if isinstance(limit, bool) or not 1 <= limit <= MOST:
        raise error("invalid_input", "The input is not valid.", 422, fields=["limit"])
    seen = seen_drawers(db, account_id)
    if not seen:
        return {"items": [], "next": None}
    asked = select(Entry).where(Entry.drawer_id.in_(list(seen)), Entry.kind == FILE)
    if cursor:
        moment, last_id = _parse(cursor)
        asked = asked.where(or_(Entry.created_at < moment, and_(Entry.created_at == moment, Entry.id < last_id)))
    rows = list(db.scalars(asked.order_by(Entry.created_at.desc(), Entry.id.desc()).limit(limit + 1)))
    more = len(rows) > limit
    rows = rows[:limit]
    # The folders the files lie in, for "Urlaub Kroatien › Fotos" (TRANSIOS-9 AC-3).
    folders = {row.id: row for row in db.scalars(select(Entry).where(
        Entry.drawer_id.in_({row.drawer_id for row in rows}), Entry.kind == FOLDER))}
    people = {row.id: row for row in db.scalars(select(Account).where(Account.id.in_(
        {row.added_by for row in rows if row.added_by is not None}
        | {drawer.owner_id for drawer, _level in seen.values()})))}
    fresh = set(db.scalars(select(Unseen.entry_id).where(Unseen.account_id == account_id,
                                                         Unseen.entry_id.in_([row.id for row in rows]))))
    items = []
    for row in rows:
        drawer, level = seen[row.drawer_id]
        path: list[dict[str, Any]] = []
        parent = folders.get(row.parent_id) if row.parent_id is not None else None
        while parent is not None and len(path) < 1000:
            path.insert(0, {"id": parent.id, "name": parent.name})
            parent = folders.get(parent.parent_id) if parent.parent_id is not None else None
        kind, thumb = _thumb(row)
        items.append({
            "id": row.id,
            "name": row.name,
            "size": row.size,
            "created_at": row.created_at.isoformat(),
            "kind": kind,
            "thumb": thumb,
            "stamp": blobs.stamp(row.blob),
            "missing": row.missing,
            "parent_id": row.parent_id,
            "folder": path,
            "drawer": _drawer_view(drawer, level, people.get(drawer.owner_id)),
            # None: the account is gone for good ("von gelöschtem Konto"); a guest through the mailbox by its name.
            "added_by": drawers.person(people.get(row.added_by)) if row.added_by is not None else None,
            "via_mailbox": row.via_mailbox,
            "guest_name": row.guest_name,
            "new": row.id in fresh,
        })
    return {"items": items, "next": cursor_of(rows[-1]) if more and rows else None}
