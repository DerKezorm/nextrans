"""What changed for an account since an anchor (nextrans-ios SRV-7): the app keeps the last state of every drawer it
sees (TRANSIOS-17, the place in "Dateien" TRANSIOS-18) and asks only for what changed since then.

* **The anchor** is ``<epoch>-<seq>``: the run of the change clock and its count (``change_triggers.py``). The answer
  carries the next one. An anchor of another run (a restored backup), from the future, malformed, or older than the
  tombstones kept (``KEEP_DAYS``) is refused with 410 ``anchor_expired``: the app loads everything anew.
* **Without an anchor** the answer is everything (``full``): every drawer the account sees with all its entries.
* **What comes:** the drawers that changed (their head, as ``GET /api/drawers/{id}`` gives it without the entries),
  the entries that changed in drawers the account sees, all entries of a drawer that is new to the account (shared
  with it, or its level changed: ``complete``), and what went: drawers (deleted, ran out, or no longer shared) and
  entries. A change the account cannot see never shows, nor a tombstone of a drawer it sees again.

The answer is at least once: whatever was committed after the clock was read may come again with the next anchor;
applying it twice changes nothing. The app applies drawers, then entries, then ``complete``, then what went.
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any, NamedTuple

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from ..errors import error
from ..models import utcnow
from ..models_drawers import EDIT, OWNER, READ, ChangeClock, ChangeGone, Drawer, DrawerShare, Entry
from . import backup_hooks, cleanup, drawers, entries, views

#: How long a tombstone is kept; an anchor older than the oldest cleared one is refused (``anchor_expired``).
KEEP_DAYS = 30

_ANCHOR = re.compile(r"^([0-9a-f]{1,32})-([0-9]{1,18})$")


class Clock(NamedTuple):
    """The clock as read: a plain value, never a row the session could write back."""

    epoch: str
    seq: int
    floor: int


def clock(db: Session) -> Clock:
    """The clock, made if it is not there yet (a fresh database counts from 0)."""
    db.execute(text("INSERT OR IGNORE INTO change_clock (id, epoch, seq, floor) "
                    "VALUES (1, lower(hex(randomblob(8))), 0, 0)"))
    db.commit()
    found = db.execute(select(ChangeClock.epoch, ChangeClock.seq, ChangeClock.floor).where(ChangeClock.id == 1)).one()
    return Clock(epoch=found.epoch, seq=int(found.seq), floor=int(found.floor))


def anchor(now: Clock) -> str:
    return f"{now.epoch}-{now.seq}"


def since_of(raw: str, now: Clock) -> int:
    """The count of an anchor this clock still answers for; otherwise 410 ``anchor_expired``."""
    found = _ANCHOR.match(raw or "")
    if found is None or found.group(1) != now.epoch:
        raise error("anchor_expired", "This anchor is unknown or too old. Load everything anew.", 410)
    seq = int(found.group(2))
    if seq > now.seq or seq < now.floor:
        raise error("anchor_expired", "This anchor is unknown or too old. Load everything anew.", 410)
    return seq


def _seen(db: Session, account_id: int) -> list[tuple[Drawer, str, int, int]]:
    """Every drawer the account sees now, with its level, the drawer's stamp and the stamp of its share (0 for the
    own ones). What has run out of a drawer that stays goes first (TRANS-14 AC-4), as in the list."""
    now = utcnow()
    own = list(db.execute(select(Drawer, Drawer.seq).where(Drawer.owner_id == account_id, drawers.alive(now))))
    shared = list(db.execute(
        select(Drawer, DrawerShare.level, Drawer.seq, DrawerShare.seq)
        .join(DrawerShare, DrawerShare.drawer_id == Drawer.id)
        .where(DrawerShare.account_id == account_id, Drawer.owner_id != account_id, drawers.alive(now))))
    found = [(drawer, OWNER, int(seq), 0) for drawer, seq in own]
    found += [(drawer, level, int(seq), int(share_seq)) for drawer, level, seq, share_seq in shared
              if level in (READ, EDIT)]
    return found


def _ran_out(db: Session, account_id: int) -> list[int]:
    """Drawers of the account, or shared with it, whose moment has passed but which the minute's round has not removed
    yet: gone for the app already (TRANS-6)."""
    now = utcnow()
    mine = select(Drawer.id).where(Drawer.owner_id == account_id, Drawer.expires_at <= now)
    shared = (select(Drawer.id).join(DrawerShare, DrawerShare.drawer_id == Drawer.id)
              .where(DrawerShare.account_id == account_id, Drawer.expires_at <= now))
    return sorted(set(db.scalars(mine)) | set(db.scalars(shared)))


def collect(db: Session, account_id: int, raw_since: str | None) -> dict[str, Any]:
    for drawer, _level, _seq, _share in _seen(db, account_id):
        if drawers.stays(drawer):
            from . import content

            content.sweep_drawer(db, drawer)
    # The clock first, then the rows: whatever comes after the clock was read comes again next time, nothing is lost.
    now = clock(db)
    since = since_of(raw_since, now) if raw_since is not None else None
    seen = _seen(db, account_id)
    visible = {drawer.id for drawer, _level, _seq, _share in seen}
    if since is None:
        changed = seen
        complete = {drawer.id for drawer, _level, _seq, _share in seen}
    else:
        changed = [row for row in seen if row[2] > since or row[3] > since]
        complete = {drawer.id for drawer, _level, _seq, share_seq in seen if share_seq > since}
    answer_drawers: list[dict[str, Any]] = []
    answer_entries: list[dict[str, Any]] = []
    for drawer, level, _seq, _share in changed:
        answer_drawers.append(views.head(db, drawer, level, account_id))
        if drawer.id in complete:
            rows = entries.rows_view(db, entries.all_of(db, drawer.id))
        else:
            assert since is not None
            rows = entries.rows_view(db, list(db.scalars(
                select(Entry).where(Entry.drawer_id == drawer.id, Entry.seq > since).order_by(Entry.id))))
        for row in views.mark(db, drawer.id, level, account_id, rows, whole=drawer.id in complete):
            answer_entries.append({"drawer_id": drawer.id, **row})
    gone_drawers: dict[int, str] = {}
    gone_entries: list[dict[str, int]] = []
    if since is not None:
        for row in db.execute(select(ChangeGone.kind, ChangeGone.object_id, ChangeGone.drawer_id,
                                     ChangeGone.account_id, ChangeGone.reason)
                              .where(ChangeGone.seq > since).order_by(ChangeGone.seq)):
            if row.kind == "drawer" and row.account_id == account_id and row.object_id not in visible:
                gone_drawers[row.object_id] = row.reason
            elif row.kind == "entry" and row.drawer_id in visible and row.drawer_id not in complete:
                gone_entries.append({"id": row.object_id, "drawer_id": row.drawer_id})
        for drawer_id in _ran_out(db, account_id):
            gone_drawers.setdefault(drawer_id, "expired")
    return {
        "anchor": anchor(now),
        "full": since is None,
        "drawers": answer_drawers,
        "entries": answer_entries,
        "complete": sorted(complete),
        "gone": [{"id": drawer_id, "reason": reason} for drawer_id, reason in sorted(gone_drawers.items())],
        "gone_entries": gone_entries,
        "limits": drawers.limits_view(drawers.limits(db), db),
        "room_used": drawers.room_used(db, account_id),
    }


# --- Clearing tombstones ----------------------------------------------------------------------------------------------


def sweep(db: Session) -> int:
    """Tombstones older than ``KEEP_DAYS`` go; an anchor from before them is refused from then on. A tombstone gets
    its moment at the first round that sees it (the triggers know no clock of the app), so it lives at least that
    long. Answers how many went."""
    moment = utcnow()
    db.execute(update(ChangeGone).where(ChangeGone.at.is_(None)).values(at=moment))
    db.commit()
    highest = db.scalar(select(ChangeGone.seq).where(ChangeGone.at < moment - timedelta(days=KEEP_DAYS))
                        .order_by(ChangeGone.seq.desc()).limit(1))
    if highest is None:
        return 0
    clock(db)
    gone = db.query(ChangeGone).filter(ChangeGone.seq <= highest).delete(synchronize_session=False)
    db.execute(update(ChangeClock).where(ChangeClock.id == 1, ChangeClock.floor < highest).values(floor=highest))
    db.commit()
    return int(gone or 0)


def run() -> None:
    from ..db import SessionLocal

    with SessionLocal() as db:
        sweep(db)


cleanup.register("changes", run, every=3600)


# --- After a restore --------------------------------------------------------------------------------------------------


@backup_hooks.after_restore_step
def _new_epoch(connection: Any, _files: Any) -> None:
    """A restored backup counts on from its own past: no anchor of before may match it, every app loads anew."""
    import sqlite3

    try:
        connection.execute("UPDATE change_clock SET epoch = lower(hex(randomblob(8))) WHERE id = 1")
    except sqlite3.DatabaseError:
        # A backup of a version before the clock: the next start makes one with a new epoch.
        return
