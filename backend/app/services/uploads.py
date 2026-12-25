"""Putting files in (TRANS-3): the bookkeeping of the tus uploads behind ``routers/uploads.py``.

Why tus: a file of up to 20 GB over a home connection or a phone breaks off sooner or later, and must go on where it
stopped (AC-4), also after the server restarted (EC-11). tus 1.0 (https://tus.io) is the open protocol made for
exactly that, with a client for the browser that is used widely (``tus-js-client``) and clients for iOS and Android
for a later app: the client creates an upload with its length (``POST``), asks how far it came (``HEAD``) and sends
the rest from there (``PATCH``), in pieces of 32 MB. The server writes every piece straight to a part file on disk,
never a whole file into memory; the part file's length is the offset, so a restart loses nothing that arrived.

Checked when the upload is created, before a byte arrives (AC-5): the right to put things in, the folder, the largest
file, the room of the drawer's owner (EC-7: whoever puts it in, it counts there) and the free space of the server
(EC-4). Checked again with every piece and at the end: the drawer still there and not run out (EC-2), the folder still
there and the right still held (EC-10). Then the part file becomes an entry under the first free name (EC-1, EC-6).
"""

from __future__ import annotations

import logging
import os
import secrets
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import private
from ..config import get_settings
from ..db import SessionLocal
from ..errors import error
from ..models import Account, utcnow
from ..models_drawers import EDIT, FILE, Entry, MailboxUpload, Upload
from . import blobs, cleanup, drawers, entries, idempotency, storage
from .drawers import ENTRY_NAME_MAX, clean_name

logger = logging.getLogger("nextrans.uploads")

#: An upload nothing arrived for this long is given up: its window was closed (EC-3) or the device is gone.
QUIET_FOR = timedelta(hours=24)
#: One a paired device started waits longer: iOS sends the pieces of a background upload when it likes, hours apart,
#: and a phone may lie in a drawer over a weekend (nextrans-ios, SRV-8). Every piece and every HEAD start it anew.
DEVICE_QUIET_FOR = timedelta(days=7)
#: A guest's file on its way into a mailbox gives its room back sooner: a guest that announces 5 GB and sends nothing
#: more holds the mailbox and the owner's room for half an hour, not for a day (TRANS-11).
GUEST_QUIET_FOR = timedelta(minutes=30)

#: Every way that takes room (an account's upload, a guest's drop into a mailbox) checks the room and announces its
#: length under this one lock: the length of an upload under way is reserved from its start (``drawers.room_used``,
#: ``_reserved``), so twenty starts at once never pass the room of an owner nor fill the server (TRANS-3 AC-5,
#: TRANS-12 AC-2, EC-4). One process serves nextrans, so a lock of the process is enough.
ROOM_LOCK = threading.Lock()


def part_of(upload_id: str) -> Path:
    return blobs.uploads_dir() / f"{upload_id}.part"


def offset_of(upload_id: str) -> int:
    try:
        return part_of(upload_id).stat().st_size
    except OSError:
        return 0


def drop_parts(ids: list[str]) -> None:
    for upload_id in ids:
        try:
            part_of(upload_id).unlink(missing_ok=True)
        except OSError:
            logger.warning("A part file could not be removed; the sweep tries again")


def _drawer_for(db: Session, drawer_id: int, account_id: int) -> drawers.Drawer:
    """The drawer, if the account may still put things in; the reasons in words the window shows."""
    try:
        drawer, _level = drawers.reach(db, drawer_id, account_id, EDIT)
    except HTTPException as exc:
        code = exc.detail.get("code") if isinstance(exc.detail, dict) else None
        if code == "read_only":
            raise error("read_only", "You may only read in this drawer.", 403) from exc
        raise error("drawer_gone", "The drawer is no longer there.", 404) from exc
    return drawer


def _folder_there(db: Session, drawer_id: int, folder_id: int | None) -> None:
    entries.folder_of(db, drawer_id, folder_id)


def _reserved(db: Session) -> int:
    """Bytes still to come of every upload under way: the server's free space must hold them too."""
    total = 0
    for upload_id, length in db.execute(select(Upload.id, Upload.length)):
        total += max(0, int(length) - offset_of(upload_id))
    return total


def server_has_room(db: Session, length: int) -> bool:
    """The server's disk holds ``length`` more besides everything still on its way (EC-4)."""
    if not length:
        return True
    free = storage.usage(get_settings().data_dir).free
    return free - _reserved(db) - length >= storage.FULL_BYTES


def create(db: Session, account: Account, *, drawer_id: int, folder_id: int | None, name: object,
           length: int, by_device: bool = False) -> tuple[Upload | None, Entry | None]:
    """A new upload, or for an empty file (EC-5) the entry at once. Refused before a byte arrives (AC-5).
    ``by_device``: a paired device started it, it may stay quiet for ``DEVICE_QUIET_FOR``."""
    drawer = _drawer_for(db, drawer_id, account.id)
    _folder_there(db, drawer.id, folder_id)
    text = clean_name(name, limit=ENTRY_NAME_MAX)
    found = drawers.limits(db)
    if length > found.largest_file:
        raise error("file_too_large", "The file is larger than allowed.", 413, maximum=found.largest_file)
    with ROOM_LOCK:
        # What others reserved a moment ago counts: no read of before the lock.
        db.commit()
        if found.room is not None and drawers.room_used(db, drawer.owner_id) + length > found.room:
            raise error("room_full", "The room of the drawer's owner is full.", 413, room=found.room,
                        own=drawer.owner_id == account.id)
        if not server_has_room(db, length):
            raise error("server_full", "There is no room left on the server.", 507)
        if length == 0:
            return None, entries.insert(db, Entry(drawer_id=drawer.id, parent_id=folder_id, kind=FILE, name=text,
                                                  size=0, blob="", added_by=account.id))
        row = Upload(id=secrets.token_urlsafe(18), account_id=account.id, drawer_id=drawer.id, folder_id=folder_id,
                     name=text, length=length, by_device=by_device)
        private.new_file(part_of(row.id))
        db.add(row)
        db.commit()
    return row, None


def own(db: Session, upload_id: str, account_id: int) -> Upload:
    row = db.get(Upload, upload_id)
    # A guest's file on its way into a mailbox (TRANS-11) is the guest's, though its room is the owner's.
    if row is None or row.account_id != account_id or db.get(MailboxUpload, upload_id) is not None:
        raise error("not_found", "Not found.", 404)
    return row


def check_target(db: Session, row: Upload) -> None:
    """Still allowed to arrive (EC-2, EC-10); otherwise the upload ends here, nothing half stays."""
    try:
        _drawer_for(db, row.drawer_id, row.account_id)
        _folder_there(db, row.drawer_id, row.folder_id)
    except Exception:
        abandon(db, row.id)
        raise


def abandon(db: Session, upload_id: str) -> None:
    db.execute(delete(Upload).where(Upload.id == upload_id))
    db.commit()
    drop_parts([upload_id])


def touched(upload_id: str) -> None:
    with SessionLocal() as db:
        row = db.get(Upload, upload_id)
        if row is not None:
            row.touched_at = utcnow()
            db.commit()


def finish(db: Session, row: Upload, *, checked: bool = False, **fields: object) -> Entry:
    """The whole file arrived: it becomes an entry under the first free name, and the upload goes. ``fields`` set more
    of the entry (a mailbox's guest, TRANS-11); ``checked``: the caller checked the target itself."""
    if not checked:
        check_target(db, row)
    by_guest = db.get(MailboxUpload, row.id) is not None
    blob = blobs.new_id()
    os.replace(part_of(row.id), blobs.place(blob))
    entry = entries.insert(db, Entry(drawer_id=row.drawer_id, parent_id=row.folder_id, kind=FILE, name=row.name,
                                     size=row.length, blob=blob, **{"added_by": row.account_id, **fields}))
    db.execute(delete(Upload).where(Upload.id == row.id))
    if not by_guest:
        idempotency.upload_finished(db, row.account_id, row.id, entry.id, row.length)
    db.commit()
    storage.forget_footprint()
    logger.info("File put in drawer=%s size=%s", row.drawer_id, row.length)
    return entry


def _moved(upload_id: str, touched_at: datetime) -> datetime:
    """When bytes last came: the end of the last request, or a write of a request still running (its part file)."""
    try:
        written = datetime.fromtimestamp(part_of(upload_id).stat().st_mtime, UTC)
    except OSError:
        return touched_at
    return max(touched_at, written)


def quiet_for(guest: bool, by_device: bool) -> timedelta:
    """How long an upload may stay quiet before it is given up."""
    if guest:
        return GUEST_QUIET_FOR
    return DEVICE_QUIET_FOR if by_device else QUIET_FOR


def sweep() -> None:
    """Uploads quiet for a day (a guest's for half an hour, a paired device's for a week), rows without their part
    file, and part files without a row go."""
    now = utcnow()
    with SessionLocal() as db:
        guests = set(db.scalars(select(MailboxUpload.upload_id)))
        rows = list(db.execute(select(Upload.id, Upload.touched_at, Upload.by_device)))
        stale = [upload_id for upload_id, touched_at, by_device in rows
                 if not part_of(upload_id).exists()
                 or _moved(upload_id, touched_at) < now - quiet_for(upload_id in guests, bool(by_device))]
        if stale:
            db.execute(delete(Upload).where(Upload.id.in_(stale)))
            db.commit()
        known = set(db.scalars(select(Upload.id)))
    drop_parts(stale)
    folder = blobs.uploads_dir()
    for path in folder.glob("*.part"):
        if path.stem not in known:
            try:
                if utcnow().timestamp() - path.stat().st_mtime > QUIET_FOR.total_seconds():
                    path.unlink()
            except OSError:
                continue


cleanup.register("uploads", sweep, every=300)
cleanup.register("files", blobs.sweep_orphans, every=6 * 3600)
