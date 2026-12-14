"""A drawer that stays while its contents run out (TRANS-14).

* **Each file its own time** (AC-3, EC-3, EC-4): a file goes ``content_days`` days after it arrived complete (its row's
  ``created_at``, made when the upload finished); moving and renaming keep it, a file put in again is a new one. A file
  still on its way never goes by the time. A folder goes once it is empty and itself as old (AC-5, EC-2); a folder a
  file is still on its way into stays.
* **To the minute** (AC-3, EC-11, EC-12): the days count on the clock of the drawer's owner, so a change of summer time
  keeps the hour; a file that came at 14:37 goes in the minute 14:37. Everybody else sees it go at the same moment.
* **Gone for good, for everybody** (AC-4, EC-5, EC-14, EC-15): the rows go in one transaction, then the files on disk
  with their pictures (``blobs.discard``: a download in progress runs to its end). The round of the frame does it every
  minute and once at the start (EC-13); every way into the drawer (``drawers.reach``, the guest pages) does it first
  for its drawer, so nobody reaches a file whose time has come, even before the round. A restart in the middle leaves
  files without a row, which the sweep of files removes (``blobs``).
* **The link for guests and the mailbox** of a drawer that stays have a time of their own (AC-15 to AC-19), 30 days
  from when they were made or extended; when it comes they go like a revoked link or a closed mailbox, and their address
  says "abgelaufen" (``LapsedGuestToken``).
* **Switching** (AC-9 to AC-13, EC-7): ``set_expiry`` turns a drawer one way or the other or changes its days, owner
  only; when files would go at once it answers 409 ``content_would_vanish`` with their number until the owner confirms
  that number (or a larger one).
* **Nothing tells beforehand** (AC-21): no band, no mail, no time left per file.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..errors import error
from ..models import Account, utcnow
from ..models_drawers import FILE, FOLDER, Drawer, DrawerLink, Entry, LapsedGuestToken, Mailbox, Upload
from . import backup_hooks, blobs, cleanup, drawers, live, notices, texts

logger = logging.getLogger("nextrans.content")

#: The time a link for guests or a mailbox of a drawer that stays gets when it is made (AC-15, AC-16), unless the
#: longest duration of the server is shorter (EC-17).
GUEST_DAYS = 30
#: How long the address of a lapsed link or mailbox still says "abgelaufen", as for a drawer that ran out.
KEEP_LAPSED_DAYS = 30
#: Rows deleted per statement.
CHUNK = 500


# --- Time on the owner's clock ----------------------------------------------------------------------------------------


def zone_of(db: Session, drawer: Drawer) -> ZoneInfo:
    """The clock of the drawer's owner (TRANS-6 EC-17, TRANS-14 EC-11): the zone the owner's browser named."""
    return texts.zone(notices.zone_name(db.get(Account, drawer.owner_id)))


def days_later(moment: datetime, days: int, zone: ZoneInfo) -> datetime:
    """``days`` days after ``moment`` at the same time on the clock of ``zone``, to the minute."""
    local = moment.astimezone(zone).replace(second=0, microsecond=0)
    return (local + timedelta(days=days)).astimezone(UTC)


def _bound(moment: datetime, days: int, zone: ZoneInfo) -> datetime:
    """Whatever came before this goes at ``moment``: everything of the minute ``days`` days earlier on the owner's
    clock, and before."""
    local = moment.astimezone(zone).replace(second=0, microsecond=0) - timedelta(days=days)
    return (local + timedelta(minutes=1)).astimezone(UTC)


def guest_days(db: Session) -> int:
    """30 days, or the longest duration of the server when that is shorter (EC-17)."""
    return min(GUEST_DAYS, drawers.limits(db).longest_days)


def guest_until(db: Session, drawer: Drawer, days: int | None = None, now: datetime | None = None) -> datetime:
    """When a link or mailbox of a drawer that stays stops holding: ``days`` (30) from now (AC-15, AC-16)."""
    return days_later(now or utcnow(), days if days is not None else guest_days(db), zone_of(db, drawer))


# --- What goes --------------------------------------------------------------------------------------------------------


def due(db: Session, drawer: Drawer, days: int | None = None, now: datetime | None = None) -> list[Entry]:
    """The entries of a drawer that go at ``now`` with a time of ``days`` (the drawer's own unless given): files
    that came long enough ago, and folders that are then empty and as old (AC-3, AC-5, EC-2)."""
    days = days if days is not None else drawer.content_days
    if days is None:
        return []
    bound = _bound(now or utcnow(), days, zone_of(db, drawer))
    if db.scalar(select(Entry.id).where(Entry.drawer_id == drawer.id, Entry.created_at < bound).limit(1)) is None:
        return []
    rows = list(db.scalars(select(Entry).where(Entry.drawer_id == drawer.id)))
    by_id = {row.id: row for row in rows}
    children: dict[int, list[Entry]] = {}
    for row in rows:
        if row.parent_id is not None:
            children.setdefault(row.parent_id, []).append(row)
    # A folder a file is on its way into stays, and the folders around it (EC-3: what is unfinished never goes).
    busy: set[int] = set()
    for folder_id in db.scalars(select(Upload.folder_id).where(Upload.drawer_id == drawer.id,
                                                               Upload.folder_id.is_not(None))):
        while folder_id is not None and folder_id in by_id and folder_id not in busy:
            busy.add(folder_id)
            folder_id = by_id[folder_id].parent_id

    def depth(row: Entry) -> int:
        level = 0
        while row.parent_id is not None and row.parent_id in by_id and level <= len(rows):
            row = by_id[row.parent_id]
            level += 1
        return level

    gone = {row.id for row in rows if row.kind == FILE and row.created_at < bound}
    for folder in sorted((row for row in rows if row.kind == FOLDER), key=depth, reverse=True):
        if (folder.created_at < bound and folder.id not in busy
                and all(child.id in gone for child in children.get(folder.id, []))):
            gone.add(folder.id)
    return [by_id[entry_id] for entry_id in sorted(gone)]


def count_due(db: Session, drawer: Drawer, days: int, now: datetime | None = None) -> int:
    """How many files would go at once with a time of ``days`` (the question of AC-13)."""
    return sum(1 for row in due(db, drawer, days, now) if row.kind == FILE)


def sweep_drawer(db: Session, drawer: Drawer, now: datetime | None = None) -> int:
    """Everything of a drawer that stays whose time has come, gone at once and for good (AC-4): the rows, then the
    files on disk with their pictures. Answers how many entries went."""
    if drawer.content_days is None:
        return 0
    gone = due(db, drawer, now=now)
    if not gone:
        return 0
    ids = [row.id for row in gone]
    files = [row.blob for row in gone if row.blob]
    for start in range(0, len(ids), CHUNK):
        db.execute(delete(Entry).where(Entry.id.in_(ids[start:start + CHUNK])))
    live.touch_drawer(db, drawer.id)
    db.commit()
    blobs.discard(files)
    logger.info("Contents ran out drawer=%s entries=%d", drawer.id, len(ids))
    return len(ids)


# --- Switching and changing the days ----------------------------------------------------------------------------------


def _guests(db: Session, drawer_id: int) -> list[DrawerLink | Mailbox]:
    found: list[DrawerLink | Mailbox] = []
    found.extend(db.scalars(select(DrawerLink).where(DrawerLink.drawer_id == drawer_id)))
    found.extend(db.scalars(select(Mailbox).where(Mailbox.drawer_id == drawer_id)))
    return found


def _confirmed(raw: object) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise error("invalid_input", "The input is not valid.", 422, fields=["confirm"])
    return raw


def set_expiry(db: Session, drawer: Drawer, *, expires_at: datetime | None = None, content_days: object = None,
               confirm: object = None) -> Drawer:
    """The dialog "Ablauf" (AC-9 to AC-13, AC-19): with ``content_days`` the drawer stays and each file goes that many
    days after it came (also only new days for one that stays already); with ``expires_at`` the whole drawer runs out
    then, from now on (TRANS-6). Files that would go at once go only once ``confirm`` names at least their number
    (409 ``content_would_vanish`` with ``count`` until then, EC-7). The same values twice change nothing more (EC-8)."""
    now = utcnow()
    agreed = _confirmed(confirm)
    if content_days is not None:
        days = drawers.check_content_days(db, content_days)
        count = count_due(db, drawer, days, now)
        if count and (agreed is None or count > agreed):
            raise error("content_would_vanish", "Files would go at once.", 409, count=count, days=days)
        if drawer.content_days is None:
            # From a drawer that runs out: its link and mailbox get a time of their own (AC-19).
            until = guest_until(db, drawer, now=now)
            for row in _guests(db, drawer.id):
                row.until = until
            drawer.expires_at = None
            drawer.notice_for = ""
            drawer.expiry_set_at = now
        drawer.content_days = days
        live.touch_drawer(db, drawer.id)
        db.commit()
        sweep_drawer(db, drawer, now)
        logger.info("Drawer stays id=%s days=%s", drawer.id, days)
        return drawer
    if expires_at is None:
        raise error("invalid_input", "The input is not valid.", 422, fields=["expires_at"])
    moment = drawers.check_expiry(db, expires_at)
    if drawer.content_days is not None or moment != drawer.expires_at:
        # To a drawer that runs out (AC-12): every file stays until then, the link and the mailbox with it (AC-19).
        for row in _guests(db, drawer.id):
            row.until = None
        drawer.content_days = None
        drawer.expires_at = moment
        drawer.expiry_set_at = now
        drawer.notice_for = ""
    live.touch_drawer(db, drawer.id)
    db.commit()
    logger.info("Drawer runs out id=%s until=%s", drawer.id, moment.isoformat())
    return drawer


def extend_guest(db: Session, drawer: Drawer, row: DrawerLink | Mailbox | None, days: object) -> None:
    """"Verlängern" of a link or mailbox of a drawer that stays (AC-15, AC-16): ``days`` from now, also when that is
    shorter than before; checked like the days of the drawer (EC-18)."""
    if row is None:
        raise error("not_found", "Not found.", 404)
    if drawer.content_days is None:
        raise error("drawer_not_staying", "Only the link of a drawer that stays has a time of its own.", 409)
    row.until = guest_until(db, drawer, drawers.check_content_days(db, days))
    live.touch_drawer(db, drawer.id)
    db.commit()


# --- Lapsed links and mailboxes ---------------------------------------------------------------------------------------


def remember_lapsed(db: Session, token_hash: str) -> None:
    """The address of a link or mailbox whose time came says "abgelaufen" from now on (AC-17)."""
    if token_hash and db.get(LapsedGuestToken, token_hash) is None:
        db.add(LapsedGuestToken(token_hash=token_hash, lapsed_at=utcnow()))


def lapsed(db: Session, token_hash: str) -> bool:
    return bool(token_hash) and db.get(LapsedGuestToken, token_hash) is not None


def is_over(row: DrawerLink | Mailbox, now: datetime | None = None) -> bool:
    return row.until is not None and row.until <= (now or utcnow())


# --- The round --------------------------------------------------------------------------------------------------------


def sweep(db: Session, now: datetime | None = None) -> int:
    """Every drawer that stays: what is due goes; then links and mailboxes whose time came (AC-3, AC-17, EC-13)."""
    from . import guest_links, mailboxes

    moment = now or utcnow()
    gone = 0
    for drawer in list(db.scalars(select(Drawer).where(Drawer.content_days.is_not(None), drawers.alive(moment)))):
        try:
            gone += sweep_drawer(db, drawer, moment)
        except Exception:
            db.rollback()
            logger.exception("The contents of a drawer could not go id=%s; the next round tries again", drawer.id)
    for link in list(db.scalars(select(DrawerLink).where(DrawerLink.until.is_not(None), DrawerLink.until <= moment))):
        guest_links.lapse(db, link)
    for box in list(db.scalars(select(Mailbox).where(Mailbox.until.is_not(None), Mailbox.until <= moment))):
        mailboxes.lapse(db, box)
    db.execute(delete(LapsedGuestToken).where(LapsedGuestToken.lapsed_at < moment - timedelta(days=KEEP_LAPSED_DAYS)))
    db.commit()
    return gone


def run() -> None:
    from ..db import SessionLocal

    with SessionLocal() as db:
        sweep(db)


cleanup.register("contents", run, every=cleanup.TICK_SECONDS)


@backup_hooks.after_restore_step
def _drop_due(connection: sqlite3.Connection, files: Path) -> None:
    """After a restore, files of drawers that stay whose time has passed meanwhile go at once (EC-16), as after a
    pause of the server; so do links and mailboxes whose time came. A backup of before TRANS-14 has none."""
    from .expiry import _restored_engine

    try:
        if not connection.execute("SELECT count(*) FROM drawers WHERE content_days IS NOT NULL").fetchone()[0]:
            return
    except sqlite3.DatabaseError:
        return
    connection.commit()
    engine = _restored_engine(connection)
    try:
        with Session(engine, autoflush=False, expire_on_commit=False) as db:
            gone = sweep(db)
        logger.info("Contents that ran out since the backup went count=%s", gone)
    except Exception:
        logger.exception("Contents that ran out since the backup could not go; the round tries again")
    finally:
        engine.dispose()
