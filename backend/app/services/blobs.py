"""The files of the drawers on disk, under ``<data_dir>/files`` (``Settings.files_dir``), never in a backup.

* ``blobs/<ab>/<id>``: a finished file, named by a random id (``Entry.blob``), never by its name; its name and folder
  it stands in are rows of the database. Two letters of the id make a folder, so no folder holds hundreds of thousands.
* ``uploads/<id>.part``: a file on its way in (``services/uploads.py``); its length is how far it came.
* ``previews/<ab>/<id>-<size>.webp``: small pictures made from a file for the preview (``services/previews.py``); they
  go with the file.

A file somebody is downloading may be deleted (with its folder, its drawer, or when the drawer runs out): the download
in progress runs to its end, a new one finds nothing (TRANS-2 EC-5, TRANS-4 EC-2). A single file is opened before its
answer starts, and an open file stays readable after it is removed. A ZIP opens its files one after another, so it
``hold``s them for as long as it runs: a held file that is deleted goes only when the last hold ends.
"""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
import threading
import time
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy import select

from .. import private
from ..config import get_settings
from ..db import SessionLocal
from ..models_drawers import Entry

logger = logging.getLogger("nextrans.files")

#: A file without a row is left alone this long: it may be one that is just becoming an entry.
ORPHAN_GRACE_SECONDS = 3600


def root() -> Path:
    return get_settings().files_dir


def _folder(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    private.tighten(path)
    return path


def new_id() -> str:
    return secrets.token_hex(16)


def stamp(blob: str) -> str:
    """A mark of a file's bytes for the addresses of its pictures (``?s=``): a picture the browser keeps for one file
    never shows for another (TRANS-5). Derived from the blob's random name, which itself stays on the server."""
    return hashlib.sha256(blob.encode()).hexdigest()[:16] if blob else ""


def path_of(blob: str) -> Path:
    return root() / "blobs" / blob[:2] / blob


def place(blob: str) -> Path:
    """Where a new file goes, its folder made (only the owner may read it)."""
    _folder(root())
    _folder(root() / "blobs")
    return _folder(root() / "blobs" / blob[:2]) / blob


def uploads_dir() -> Path:
    _folder(root())
    return _folder(root() / "uploads")


# --- Holding what a ZIP still reads -----------------------------------------------------------------------------------

_lock = threading.Lock()
_held: Counter[str] = Counter()
_doomed: set[str] = set()


def hold(blobs: Iterable[str]) -> list[str]:
    """Keeps ``blobs`` on disk until ``release``; answers what to release."""
    taken = [blob for blob in blobs if blob]
    with _lock:
        _held.update(taken)
    return taken


def release(blobs: Iterable[str]) -> None:
    gone: list[str] = []
    with _lock:
        for blob in blobs:
            _held[blob] -= 1
            if _held[blob] <= 0:
                del _held[blob]
                if blob in _doomed:
                    _doomed.discard(blob)
                    gone.append(blob)
    for blob in gone:
        _unlink(blob)


def discard(blobs: Iterable[str]) -> None:
    """The files of deleted entries go from disk; one still held goes when its last hold ends."""
    now: list[str] = []
    with _lock:
        for blob in blobs:
            if not blob:
                continue
            if _held.get(blob):
                _doomed.add(blob)
            else:
                now.append(blob)
    for blob in now:
        _unlink(blob)


def _unlink(blob: str) -> None:
    from . import previews

    try:
        path_of(blob).unlink(missing_ok=True)
    except OSError:
        logger.warning("A deleted file could not be removed from disk yet; the next sweep tries again")
    previews.forget(blob)


def is_held(blob: str) -> bool:
    with _lock:
        return bool(_held.get(blob))


def forget() -> None:
    """The tests: no holds."""
    with _lock:
        _held.clear()
        _doomed.clear()


# --- Leftovers --------------------------------------------------------------------------------------------------------


def sweep_orphans(now: float | None = None) -> int:
    """Files no entry names any more (a crash between deleting the rows and the files, a restored backup of an older
    day) go, once they are an hour old and nobody reads them. Answers how many went."""
    folder = root() / "blobs"
    if not folder.is_dir():
        return 0
    with SessionLocal() as db:
        known = set(db.scalars(select(Entry.blob).where(Entry.blob != "")))
    moment = time.time() if now is None else now
    removed = 0
    for path in folder.glob("*/*"):
        try:
            if path.name in known or is_held(path.name) or moment - path.stat().st_mtime < ORPHAN_GRACE_SECONDS:
                continue
            path.unlink()
            removed += 1
        except OSError:
            continue
    if removed:
        logger.info("Files without an entry removed count=%s", removed)
    from . import previews

    previews.sweep_orphans(known)
    return removed


def size_on_disk(blob: str) -> int | None:
    try:
        return os.stat(path_of(blob)).st_size
    except OSError:
        return None
