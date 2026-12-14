"""The data folder: is it there and writable, how full is it, where does it lie.

* At the start ``check_data_dir`` makes sure nextrans can write there. A folder that was named on purpose
  (``NEXTRANS_DATA_DIR``) but is missing, or one nextrans may not write to, stops the start with a clear line in the
  log instead of a server that runs halfway and fails at the first request.
* ``usage`` is the used and free space of the disk under the data folder, for the server settings; ``footprint`` is
  what nextrans itself takes there (database, backups, the rest), measured at most once a minute.
* ``FULL_CODES`` are the errors a full disk shows: the request answers ``storage_full`` and nothing existing is touched
  (SQLite rolls the transaction back, a backup in progress is thrown away).
"""

from __future__ import annotations

import errno
import logging
import os
import secrets
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from ..config import StartupError

logger = logging.getLogger("nextrans.storage")

FULL_CODES = frozenset({errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)})


def check_data_dir(path: Path, *, named: bool) -> None:
    """The start goes on only when nextrans can write into ``path``. ``named``: the operator set the folder; a missing
    one is a mistake (a volume not mounted), not something to create silently."""
    if not path.exists():
        if named:
            logger.critical("The data folder %s does not exist. Mount a folder there or set NEXTRANS_DATA_DIR.", path)
            raise StartupError(3)
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            logger.critical("The data folder %s cannot be created: %s", path, error.strerror or error)
            raise StartupError(3) from error
    if not path.is_dir():
        logger.critical("The data folder %s is not a folder.", path)
        raise StartupError(3)
    probe = path / f".write-check-{secrets.token_hex(4)}"
    try:
        with open(probe, "wb") as handle:
            handle.write(b"ok")
    except OSError as error:
        logger.critical(
            "nextrans may not write to the data folder %s (%s). Give the user with PUID/PGID write access.",
            path, error.strerror or error,
        )
        raise StartupError(3) from error
    finally:
        try:
            probe.unlink()
        except OSError:
            pass


@dataclass(frozen=True)
class Usage:
    total: int
    used: int
    free: int


def usage(path: Path) -> Usage:
    found = shutil.disk_usage(path)
    return Usage(total=found.total, used=found.used, free=found.free)


@dataclass(frozen=True)
class Footprint:
    """What nextrans itself takes in its data folder, in bytes, by part."""

    database: int = 0
    backups: int = 0
    #: Log, own language files, the server's key.
    other: int = 0

    @property
    def total(self) -> int:
        return self.database + self.backups + self.other


#: How long a measured footprint is good for: walking a folder of many thousand files costs, the page does not
#: need it to the byte, and a backup made or deleted here drops it at once (``forget_footprint``).
FOOTPRINT_SECONDS = 60.0
_DATABASE_NAMES = ("nextrans.db", "nextrans.db-wal", "nextrans.db-shm", "nextrans.db-journal")
_PARTS = {"backups": "backups"}
_footprints: dict[Path, tuple[float, Footprint]] = {}
_footprint_lock = threading.Lock()


def _size_of(path: str) -> int:
    """The bytes of a file, or of everything below a folder; links are not followed, what vanishes meanwhile counts
    as nothing."""
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except NotADirectoryError:
            try:
                total += os.stat(current, follow_symlinks=False).st_size
            except OSError:
                pass
        except OSError:
            continue
    return total


def _measure(path: Path) -> Footprint:
    parts = {"database": 0, "backups": 0, "other": 0}
    try:
        with os.scandir(path) as entries:
            top = [(entry.name, entry.path) for entry in entries if not entry.is_symlink()]
    except OSError:
        return Footprint()
    for name, full in top:
        if name in _DATABASE_NAMES:
            part = "database"
        else:
            part = _PARTS.get(name, "other")
        parts[part] += _size_of(full)
    return Footprint(**parts)


def footprint(path: Path) -> Footprint:
    """What nextrans takes in ``path``, measured at most once a minute."""
    key = path.resolve()
    with _footprint_lock:
        found = _footprints.get(key)
        if found is not None and time.monotonic() - found[0] < FOOTPRINT_SECONDS:
            return found[1]
        measured = _measure(key)
        _footprints[key] = (time.monotonic(), measured)
        return measured


def forget_footprint() -> None:
    """The next ``footprint`` measures again (a backup was made or deleted; the tests)."""
    with _footprint_lock:
        _footprints.clear()


def disk_full(error: BaseException) -> bool:
    """A full disk or quota, however deep in the chain of causes: SQLite says "database or disk is full"."""
    seen: BaseException | None = error
    while seen is not None:
        if isinstance(seen, OSError) and seen.errno in FULL_CODES:
            return True
        if isinstance(seen, sqlite3.OperationalError) and "full" in str(seen):
            return True
        seen = getattr(seen, "orig", None) or seen.__cause__ or seen.__context__
    return False


def named_data_dir() -> bool:
    return bool(os.environ.get("NEXTRANS_DATA_DIR", "").strip())


# --- The data folder nearly full or full ------------------------------------------------------------------------------

#: Below this much free space under the data folder the card "Speicher" shows the band "Datenordner fast voll"
#: (less than 1 GB, not at 1 GB; counted in 1024s like every size the page shows; TRANS-12 decides the band).
NEARLY_FULL_BYTES = 1024**3
#: Below this the folder counts as full: nextrans saves and takes in nothing more (a file counts only once it
#: arrived whole, so what exists stays whole), and the log says so. Under 200 MB, as in nexnews.
FULL_BYTES = 200 * 1024**2
#: The log says "full" at most once in this many seconds.
FULL_WARN_SECONDS = 3600.0
_last_full_warning = 0.0


@dataclass(frozen=True)
class Space:
    free: int
    nearly_full: bool
    full: bool


def space(path: Path) -> Space:
    """How much room is left under the data folder, and whether that is nearly full or full."""
    free = usage(path).free
    return Space(free=free, nearly_full=free < NEARLY_FULL_BYTES, full=free < FULL_BYTES)


def may_write(path: Path) -> bool:
    """Whether saving and uploading may write (the gate of putting files in, TRANS-3): not while the data
    folder is full.
    Saying no writes a line to the log, once an hour at most; nothing existing is touched."""
    global _last_full_warning
    found = space(path)
    if not found.full:
        return True
    now = time.monotonic()
    if not _last_full_warning or now - _last_full_warning > FULL_WARN_SECONDS:
        _last_full_warning = now
        logger.warning("The data folder %s is full (%s bytes free); nextrans saves and takes in nothing until there "
                       "is room again", path, found.free)
    return False


def forget_full_warning() -> None:
    """The next full folder is said again at once (the tests)."""
    global _last_full_warning
    _last_full_warning = 0.0
