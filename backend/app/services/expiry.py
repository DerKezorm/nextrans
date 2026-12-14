"""What happens before, at and after a drawer's expiry (TRANS-6).

* **To the minute** (AC-8): the expiry is the moment the dialog named; from it on nobody reaches the drawer
  (``drawers.reach``), its room is free (``drawers.room_used``), and a new download or upload is refused (EC-3, EC-9).
* **Gone for good** (AC-3): ``sweep`` deletes every drawer whose moment has come, with its files, shares, links and
  mailbox, every minute (``cleanup``, the frame's round) and once right at the start, so a server that was off
  catches up at once (EC-2). A download in progress runs to its end (``blobs.hold``).
* **What is left** is a line in ``expired_drawers`` (``ExpiredDrawer``) for the page "abgelaufen" (AC-7): name, moment,
  how much was in it, who had it; never a file. It goes after ``KEEP_EXPIRED_DAYS``.
* **"Läuft morgen ab"** (AC-1, AC-6): from 24 hours before, the drawer's page shows the band (``notice_at``); the
  owner gets one mail, if the switch "Eine Schublade läuft morgen ab" is on (AC-9, EC-4) and mail is set up (EC-8).
  A drawer set to last a day gets neither (EC-1). A mail due while the server was off comes when it is on again, as
  long as the drawer is there; one mail per drawer (EC-19).
* **Extending** (AC-2, AC-10, EC-7, EC-11): the owner sets a new moment from now on, not in the past and not beyond
  the longest duration; a shorter one shortens it. It counts for everybody at once, and a new notice may come.
* **A restore** (EC-12): drawers in the backup whose moment has passed are deleted right after it comes back.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..models import Account, utcnow
from ..models_drawers import FILE, Drawer, DrawerShare, Entry, ExpiredDrawer
from ..security import account_out
from ..vendor import nexpost
from . import backup_hooks, cleanup, device_push, drawers, guests, live, notices, settings_service, texts
from .post_store import PostStore

logger = logging.getLogger("nextrans.expiry")

#: The band and the mail come this long before the expiry.
NOTICE_BEFORE = timedelta(hours=24)
#: A drawer set to last no longer than this gets no notice (EC-1): a day, and an hour more for a change of summer time,
#: and the minutes a dialog stood open.
NO_NOTICE_SPAN = NOTICE_BEFORE + timedelta(hours=1, minutes=15)
#: How long the page "abgelaufen" can still say what ran out.
KEEP_EXPIRED_DAYS = 30

#: Whether a drawer has a link for guests (TRANS-10 adds its check here): the page "abgelaufen" and the dialog
#: "Verlängern" name it.
GUEST_LINK_CHECKS: list[Callable[[Session, int], bool]] = []


def has_guest_link(db: Session, drawer_id: int) -> bool:
    return any(check(db, drawer_id) for check in GUEST_LINK_CHECKS)


def notice_at(drawer: Drawer) -> datetime | None:
    """From when the band "Läuft morgen ab" shows; None for a drawer set to last a day (EC-1) and for one that stays
    (TRANS-14 AC-21)."""
    if drawer.expires_at is None:
        return None
    since = drawer.expiry_set_at or drawer.created_at
    if since is not None and drawer.expires_at - since <= NO_NOTICE_SPAN:
        return None
    return drawer.expires_at - NOTICE_BEFORE


def people(db: Session, drawer_id: int) -> list[dict[str, Any]]:
    """Who the drawer is shared with, in the order they got it: id, name, the stamp of the picture and the level
    (TRANS-7 AC-8)."""
    rows = db.execute(
        select(Account.id, Account.display_name, Account.name, Account.avatar_at, DrawerShare.level)
        .join(DrawerShare, DrawerShare.account_id == Account.id)
        .where(DrawerShare.drawer_id == drawer_id, Account.deleted_at.is_(None)).order_by(DrawerShare.id)
    )
    return [{"id": int(account_id), "name": shown or name, "avatar": avatar.isoformat() if avatar else None,
             "level": level} for account_id, shown, name, avatar, level in rows]


# --- Extending --------------------------------------------------------------------------------------------------------


def extend(db: Session, drawer: Drawer, expires_at: datetime) -> Drawer:
    """The new moment from now on (EC-11: a shorter one shortens); checked like a new drawer's (EC-7, AC-10). The
    same moment sent twice (a double click) changes nothing more (EC-14). A drawer that stays runs out from then on
    (TRANS-14 AC-12, ``content.set_expiry``)."""
    if drawer.content_days is not None:
        from . import content

        return content.set_expiry(db, drawer, expires_at=expires_at)
    moment = drawers.check_expiry(db, expires_at)
    if moment != drawer.expires_at:
        drawer.expires_at = moment
        drawer.expiry_set_at = utcnow()
        drawer.notice_for = ""
    live.touch_drawer(db, drawer.id)
    db.commit()
    logger.info("Drawer extended id=%s until=%s", drawer.id, moment.isoformat())
    return drawer


# --- Running out ------------------------------------------------------------------------------------------------------


def _remember(db: Session, drawer: Drawer) -> None:
    top, size = db.execute(
        select(func.count(Entry.id).filter(Entry.parent_id.is_(None)),
               func.coalesce(func.sum(Entry.size).filter(Entry.kind == FILE, Entry.missing.is_(False)), 0))
        .where(Entry.drawer_id == drawer.id)
    ).one()
    db.execute(delete(ExpiredDrawer).where(ExpiredDrawer.id == drawer.id))
    db.add(ExpiredDrawer(id=drawer.id, owner_id=drawer.owner_id, name=drawer.name,
                         expired_at=drawer.expires_at or utcnow(),
                         entries=int(top or 0), size=int(size or 0),
                         people=[{"id": row["id"], "name": row["name"]} for row in people(db, drawer.id)],
                         guest_link=has_guest_link(db, drawer.id)))
    db.flush()
    # Its link and mailbox say "abgelaufen" from now on (TRANS-10 EC-2, TRANS-11 EC-2).
    guests.remember_expired(db, drawer.id)


def run_out(db: Session, drawer: Drawer) -> None:
    """One drawer whose moment has come: remembered for the page "abgelaufen", then gone with everything in it."""
    _remember(db, drawer)
    drawer_id = drawer.id
    drawers.remove(db, drawer_id)
    logger.info("Drawer ran out id=%s", drawer_id)


def sweep_expired(db: Session, now: datetime | None = None) -> int:
    moment = now or utcnow()
    count = 0
    for drawer in list(db.scalars(select(Drawer).where(Drawer.expires_at <= moment).order_by(Drawer.expires_at))):
        try:
            run_out(db, drawer)
            count += 1
        except Exception:
            db.rollback()
            logger.exception("A drawer that ran out could not be deleted id=%s; the next round tries again", drawer.id)
    db.execute(delete(ExpiredDrawer).where(ExpiredDrawer.gone_at < moment - timedelta(days=KEEP_EXPIRED_DAYS)))
    db.commit()
    return count


def expired_for(db: Session, drawer_id: int, account_id: int) -> dict[str, Any] | None:
    """What the page "abgelaufen" says to ``account_id`` (AC-7), when it had the drawer; None otherwise. A drawer whose
    moment has come but the round has not deleted yet is run out here first."""
    drawer = db.get(Drawer, drawer_id)
    if drawer is not None and drawers.is_expired(drawer):
        run_out(db, drawer)
    found = db.get(ExpiredDrawer, drawer_id)
    if found is None:
        return None
    others = [person for person in (found.people or []) if person.get("id") != account_id]
    if found.owner_id != account_id and len(others) == len(found.people or []):
        return None
    return {"id": found.id, "name": found.name, "expired_at": found.expired_at.isoformat(), "entries": found.entries,
            "bytes": found.size, "people": [person.get("name", "") for person in others],
            "guest_link": found.guest_link, "own": found.owner_id == account_id}


# --- "Läuft morgen ab" by mail ----------------------------------------------------------------------------------------


def _mail(db: Session, store: PostStore, drawer: Drawer, owner: Account) -> bool:
    """The owner's mail (T-Mail's form); False when there is nobody to send it to."""
    to = nexpost.app_letters.recipient(store, owner.id)
    if to is None:
        return False
    language = texts.language_of(to.language)
    said = texts.words(language)["expiry"]
    where = texts.zone(notices.zone_name(owner))
    public = settings_service.public_url(db)
    name = texts.fill("{name}", name=" ".join(drawer.name.split()))
    letter = nexpost.app_letters.write(
        to, kind="expiry", subject=texts.fill(said["subject"], name=name), language=language,
        paragraphs=[texts.fill(said["text"], name=name, day=texts.day(drawer.expires_at, language, where),
                               time=texts.time_of_day(drawer.expires_at, where)), said["extend"]],
        link=f"{public}/d/{drawer.id}?extend=1" if public else "", action=said["action"] if public else "",
        footer=said["footer"], key=f"expiry:{drawer.id}:{drawer.expires_at.isoformat()}",
    )
    nexpost.outbox.queue(store, letter)
    return True


def send_notices(db: Session, now: datetime | None = None) -> int:
    """Every notice that is due and has not gone out for this expiry (EC-19: also late, while the drawer is there)."""
    moment = now or utcnow()
    store = PostStore(db)
    mail = bool(store.mail_settings().host)
    sent = 0
    due = db.scalars(select(Drawer).where(Drawer.expires_at > moment, Drawer.expires_at <= moment + NOTICE_BEFORE)
                     .order_by(Drawer.expires_at))
    for drawer in list(due):
        stamp = drawer.expires_at.isoformat()
        if notice_at(drawer) is None:
            continue
        owner = db.get(Account, drawer.owner_id)
        if drawer.push_notice_for != stamp:
            # The owner's devices hear of it once per expiry, whatever the mail does (nextrans-ios SRV-3).
            if owner is not None and not account_out(owner):
                device_push.expiring(db, drawer, owner)
            drawer.push_notice_for = stamp
        if drawer.notice_for == stamp:
            continue
        if owner is None or not notices.wants(owner, "expiring"):
            drawer.notice_for = stamp
            continue
        if not mail:
            # No mail server (EC-8): the band says it; a server set up before the moment still sends.
            continue
        try:
            if _mail(db, store, drawer, owner):
                sent += 1
        except (nexpost.MailError, ValueError) as exc:
            logger.warning("Expiry mail not queued drawer=%s reason=%s", drawer.id, type(exc).__name__)
        drawer.notice_for = stamp
    db.commit()
    return sent


def run() -> None:
    """The round's job: what ran out goes, then the notices that are due."""
    from ..db import SessionLocal

    with SessionLocal() as db:
        sweep_expired(db)
    with SessionLocal() as db:
        send_notices(db)


cleanup.register("expiry", run, every=cleanup.TICK_SECONDS)


# --- After a restore --------------------------------------------------------------------------------------------------


def _stored(moment: datetime) -> str:
    """A moment as ``UtcDateTime`` keeps it in SQLite (UTC without zone, to the microsecond)."""
    return moment.astimezone(UTC).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f")


def _restored_engine(connection: sqlite3.Connection) -> Any:
    """An engine on the file of the restored database, set up like the app's own (foreign keys on)."""
    from sqlalchemy import create_engine, event
    from sqlalchemy.pool import NullPool

    path = next((row[2] for row in connection.execute("PRAGMA database_list") if row[1] == "main"), "")
    engine = create_engine(f"sqlite:///{path}", poolclass=NullPool, hide_parameters=True)

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=15000")
        cursor.close()

    return engine


@backup_hooks.after_restore_step
def _drop_expired(connection: sqlite3.Connection, files: Path) -> None:
    """Drawers of the backup whose moment has passed meanwhile do not come back (EC-12). They go as in the minute's
    round (``sweep_expired``): remembered for the page "abgelaufen" and the addresses of their link and mailbox, then
    deleted with everything that hangs on them (foreign keys on), their files with their pictures and the parts of
    unfinished uploads. A backup too old for the round's tables still loses them, by the plain deletion."""
    try:
        due = connection.execute("SELECT count(*) FROM drawers WHERE expires_at <= ?",
                                 (_stored(utcnow()),)).fetchone()[0]
    except sqlite3.DatabaseError:
        return
    if not due:
        return
    # What the steps before did is kept; the round below writes through its own connection.
    connection.commit()
    engine = _restored_engine(connection)
    try:
        with Session(engine, autoflush=False, expire_on_commit=False) as db:
            gone = sweep_expired(db)
        logger.info("Drawers that ran out since the backup were deleted count=%s", gone)
        return
    except Exception:
        logger.exception("Drawers that ran out since the backup could not go the usual way; they are deleted plainly")
    finally:
        engine.dispose()
    _delete_plainly(connection, files)


def _delete_plainly(connection: sqlite3.Connection, files: Path) -> None:
    connection.commit()
    connection.execute("PRAGMA foreign_keys=ON")
    gone = [row[0] for row in connection.execute("SELECT id FROM drawers WHERE expires_at <= ?",
                                                 (_stored(utcnow()),))]
    if not gone:
        return
    marks = ",".join("?" * len(gone))
    blobs_gone = [row[0] for row in connection.execute(
        f"SELECT blob FROM entries WHERE drawer_id IN ({marks}) AND blob != ''", gone)]  # noqa: S608
    tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    for table in tables:
        columns = {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')}
        if "drawer_id" in columns and table != "expired_drawers":
            connection.execute(f'DELETE FROM "{table}" WHERE drawer_id IN ({marks})', gone)  # noqa: S608
    connection.execute(f"DELETE FROM drawers WHERE id IN ({marks})", gone)  # noqa: S608
    for blob in blobs_gone:
        try:
            (files / "blobs" / str(blob)[:2] / str(blob)).unlink(missing_ok=True)
        except OSError:
            logger.warning("A file of a drawer that ran out could not be removed; the sweep of files tries again")
    logger.info("Drawers that ran out since the backup were deleted plainly count=%s", len(gone))
