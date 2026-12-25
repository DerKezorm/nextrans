"""What goes into a backup of nextrans and how it comes back: the hooks of the shared module ``sicherung``
(``app/vendor/nexsicherung``). The module runs everything around them (names, list, schedule, keeping, upload,
download, the copy before a restore, staging and the start).

What a backup holds (TRANS-1 AC-5): accounts, drawers, shares and links for guests, settings and keys; never the
files in the drawers. Handovers are passing; the backup stays small. The archive:

* ``nextrans-backup.json`` (the manifest, written last), ``database/nextrans.db`` and ``secret.key``, nothing else:
  the files under ``<data_dir>/files`` (``Settings.files_dir``) are never packed, whatever lies there;
* the database is a copy through SQLite's backup API, never the file (it runs in WAL mode): one consistent moment,
  so a backup made while somebody puts files in holds no half drawer;
* the copy is then thinned by the app's ``KEEP_OUT`` steps before it is packed: each deletes from the copy what does
  not belong in a backup. The live database is never touched.
* the manifest counts what the features name in ``COUNTED`` (accounts from the start; drawers, shares and links come
  with TRANS-2, TRANS-7 and TRANS-10), and the module shows the counts beside the backup.

A restore swaps the database and the key and ends every session, then runs the features' ``AFTER_RESTORE`` steps on
the restored database: on a server where files are missing, the entries stay and are marked "Datei fehlt" (TRANS-1
EC-1, with TRANS-3); drawers that ran out meanwhile go at once (as after a pause of the server, TRANS-6). A backup of
an older version comes up to date at the next start (the schema only adds, ``db.init_db``); one of a newer version is
refused by the module.

The archive is not encrypted: it lies in the data folder next to the database it copies. Downloading it asks for the
operator's password once more (the module).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import time
import zipfile
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import private
from ..config import get_settings
from ..vendor import nexsicherung
from ..vendor.nexsicherung import Checked, Described, Schedule, tools
from ..vendor.nexsicherung.errors import BackupError
from . import settings_service, storage

logger = logging.getLogger("nextrans.backups")

MANIFEST = "nextrans-backup.json"
DATABASE_ENTRY = "database/nextrans.db"
#: The server's key: without it the sealed secrets of the database (providers, the mail password, second factors) are
#: lost after a restore on a new server.
SECRET_ENTRY = "secret.key"
#: Limit of what a check or a restore unpacks (the size in an archive may lie).
DATABASE_MAX = 64 * 1024**3

#: The schedule nextrans starts with: every night at 03:00, the newest 7 kept.
DEFAULT_EVERY = "daily"
DEFAULT_TIME = "03:00"
DEFAULT_KEEP = 7

#: What a damaged member raises while it unpacks (zlib's own error among them, since sicherung 1.0.1).
DAMAGE = tools.DAMAGE

#: How often the check reads the archive's database when the system does not let it for a moment, and the pause
#: between: no damage, a new copy after a pause.
DATABASE_TRIES = 3
DATABASE_PAUSE_SECONDS = 0.25

#: The only members an archive of nextrans has (TRANS-1 AC-5: never a file of a drawer).
MEMBERS = (MANIFEST, DATABASE_ENTRY, SECRET_ENTRY)

#: A step that deletes from the copy of the database what does not belong in a backup. It gets the copy's connection;
#: the commit and the VACUUM after all steps are ``write_archive``'s.
KeepOut = Callable[[sqlite3.Connection], None]

#: The steps of the features, in the order they were added.
KEEP_OUT: list[KeepOut] = []

#: What the manifest counts: the name in the manifest and the facts beside a backup, and the table it counts. The
#: features add theirs (``count``): ``drawers`` (TRANS-2), ``shares`` (TRANS-7), ``links`` (TRANS-10).
COUNTED: dict[str, str] = {"accounts": "accounts"}

#: A step on the restored database, after the swap and before the start goes on: it gets the database's connection and
#: the files folder (TRANS-1 EC-1: an entry whose file is missing is marked, never dropped). The commit is
#: ``after_restore``'s.
AfterRestore = Callable[[sqlite3.Connection, Path], None]

#: The steps of the features, in the order they were added.
AFTER_RESTORE: list[AfterRestore] = []


def keep_out(step: KeepOut) -> KeepOut:
    """Adds a step to ``KEEP_OUT`` (usable as a decorator)."""
    KEEP_OUT.append(step)
    return step


def count(name: str, table: str) -> None:
    """Counts ``table`` in every new backup's manifest under ``name`` (and in the facts beside it)."""
    COUNTED[name] = table


def after_restore_step(step: AfterRestore) -> AfterRestore:
    """Adds a step to ``AFTER_RESTORE`` (usable as a decorator)."""
    AFTER_RESTORE.append(step)
    return step


def after_restore(database: Path) -> None:
    """Runs the ``AFTER_RESTORE`` steps on the restored database, in one transaction."""
    if not AFTER_RESTORE:
        return
    connection = sqlite3.connect(database)
    try:
        for step in AFTER_RESTORE:
            step(connection, get_settings().files_dir)
        connection.commit()
    finally:
        connection.close()


def _manifest(archive: zipfile.ZipFile) -> dict[str, Any]:
    try:
        raw = json.loads(tools.read_small(archive, MANIFEST, limit=64 * 1024 * 1024).decode("utf-8"))
    except (KeyError, ValueError, *DAMAGE) as exc:
        raise BackupError("backup_invalid", "the archive has no readable manifest") from exc
    if not isinstance(raw, dict):
        raise BackupError("backup_invalid", "the manifest has the wrong shape")
    return raw


def _count(connection: sqlite3.Connection, table: str) -> int:
    try:
        # ``table`` is one of this file's own names, never anything from outside.
        return int(connection.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0])  # noqa: S608
    except sqlite3.DatabaseError:
        return 0


def _thin(database: Path) -> dict[str, int]:
    """Runs the ``KEEP_OUT`` steps on the copy, then gives its space back; answers the counts of the manifest."""
    connection = sqlite3.connect(database)
    try:
        for step in KEEP_OUT:
            step(connection)
        connection.commit()
        if KEEP_OUT:
            connection.execute("VACUUM")
        return {name: _count(connection, table) for name, table in COUNTED.items()}
    finally:
        connection.close()


def write_archive(target: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """The database through the backup API, thinned, then the key, the manifest last (an archive without it is
    recognisably incomplete). Returns the manifest written."""
    settings = get_settings()
    database = target.with_name(target.name + ".db")
    try:
        private.new_file(database)
        tools.copy_database(settings.database_path, database)
        manifest = {**manifest, **_thin(database)}
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.write(database, DATABASE_ENTRY)
            key = settings.data_dir / "secret.key"
            if key.is_file():
                archive.write(key, SECRET_ENTRY)
            archive.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False))
    finally:
        database.unlink(missing_ok=True)
        # The settings show what nextrans takes; a new archive should be in it at once, not a minute later.
        storage.forget_footprint()
    logger.info("Backup written kind=%s accounts=%s", manifest.get("kind"), manifest.get("accounts"))
    return manifest


def _end_restored_sessions(database: Path) -> None:
    """Sign-ins stored in the backup would come back to life, even ones ended since: everybody signs in anew."""
    connection = sqlite3.connect(database)
    try:
        if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='auth_sessions'").fetchone():
            connection.execute("DELETE FROM auth_sessions")
            connection.commit()
    finally:
        connection.close()


class NextransHooks(nexsicherung.AppHooks):
    # --- What goes in

    def pack(self, target: Path, *, kind: str, note: str, created: str) -> None:
        from .. import __version__

        write_archive(target, {"version": __version__, "created": created, "kind": kind, "note": note})

    def describe(self, path: Path) -> Described:
        try:
            with zipfile.ZipFile(path) as archive:
                manifest = _manifest(archive)
                if DATABASE_ENTRY not in archive.namelist():
                    raise BackupError("backup_invalid", "the archive holds no database")
        except zipfile.BadZipFile as exc:
            raise BackupError("backup_invalid", "not a ZIP archive") from exc
        return Described(
            created=str(manifest.get("created") or "") or None, kind=str(manifest.get("kind") or "manual"),
            note=str(manifest.get("note") or ""), version=str(manifest.get("version") or ""),
            facts={name: int(manifest.get(name) or 0) for name in COUNTED},
        )

    def check(self, path: Path, *, viewer: Any = None, archive_password: str | None = None) -> Checked:
        """The trial run: is the archive whole? Nothing in it is read beyond the database's integrity."""
        scratch = nexsicherung.archives.scratch("check")
        damaged: list[str] = []
        try:
            with zipfile.ZipFile(path) as archive:
                _manifest(archive)
                members = {info.filename: info for info in archive.infolist()}
                try:
                    database_ok = DATABASE_ENTRY in members and tools.read_database(
                        archive, DATABASE_ENTRY, scratch, limit=DATABASE_MAX, tries=DATABASE_TRIES,
                        pause=DATABASE_PAUSE_SECONDS)
                except (BackupError, zlib.error):
                    database_ok = False
                if not database_ok:
                    logger.warning("The database in the backup is damaged or could not be read name=%s", path.name)
                damaged = sorted(name for name, info in members.items() if not info.is_dir() and name not in MEMBERS)
        except zipfile.BadZipFile as exc:
            raise BackupError("backup_invalid", "not a ZIP archive") from exc
        finally:
            try:
                scratch.unlink(missing_ok=True)
            except OSError:
                # Still held for a moment: a hidden name the module tidies away later.
                pass
        return Checked(database_ok=database_ok, files_ok=not damaged, damaged=damaged, details={})

    # --- How it comes back, at the next start

    def unpack(self, path: Path, pending: Path, *, archive_password: str | None = None) -> None:
        with zipfile.ZipFile(path) as archive:
            _manifest(archive)
            tools.extract(archive, DATABASE_ENTRY, pending / "nextrans.db", limit=DATABASE_MAX)
            if SECRET_ENTRY in archive.namelist():
                (pending / "secret.key").write_bytes(tools.read_small(archive, SECRET_ENTRY, limit=4096))

    def apply(self, pending: Path) -> None:
        """The database (its WAL left behind would be read into the restored one) and the key. All or nothing: on a
        failure the database and the key from before are put back. The connection the server holds (``db.hold_open``)
        is closed meanwhile."""
        from .. import db

        with db.released():
            self._swap(pending)

    @staticmethod
    def _swap(pending: Path) -> None:
        settings = get_settings()
        target = settings.database_path
        key = settings.data_dir / "secret.key"
        stamp = time.time_ns()
        database_aside = target.with_name(f"{target.name}.replaced-{stamp}")
        key_aside = key.with_name(f"{key.name}.replaced-{stamp}")
        # A server that was killed left what it wrote last in the log only: it stays with its database.
        logs = [(target.with_name(target.name + suffix), database_aside.with_name(database_aside.name + suffix))
                for suffix in ("-wal", "-journal")]
        shared = target.with_name(target.name + "-shm")
        logs_moved: list[tuple[Path, Path]] = []
        database_moved = key_moved = False
        try:
            # SQLite makes this one anew.
            shared.unlink(missing_ok=True)
            for log, aside in logs:
                if log.exists():
                    os.replace(log, aside)
                    logs_moved.append((log, aside))
            if target.exists():
                os.replace(target, database_aside)
                database_moved = True
            shutil.copyfile(pending / "nextrans.db", target)
            _end_restored_sessions(target)
            after_restore(target)
            if (pending / "secret.key").is_file():
                if key.exists():
                    os.replace(key, key_aside)
                    key_moved = True
                shutil.copyfile(pending / "secret.key", key)
                private.tighten(key)
        except Exception:
            logger.exception("Restoring the backup failed, the previous state is put back")
            # What the restored one may have written beside itself must not be read into the one from before.
            if database_moved:
                for path in (shared, *(log for log, _aside in logs)):
                    path.unlink(missing_ok=True)
                os.replace(database_aside, target)
            for log, aside in logs_moved:
                os.replace(aside, log)
            if key_moved:
                os.replace(key_aside, key)
            raise
        for aside in (database_aside, *(aside for _log, aside in logs_moved)):
            aside.unlink(missing_ok=True)
        if key_moved:
            key_aside.unlink(missing_ok=True)
        logger.info("Backup restored")

    # --- The schedule, under nextrans's own keys

    def load_schedule(self) -> Schedule:
        from ..db import SessionLocal

        with SessionLocal() as db:
            every = settings_service.get(db, "backup_schedule")
            at = settings_service.get(db, "backup_time")
            keep = settings_service.get(db, "backup_keep")
        return Schedule(
            every=every if every in nexsicherung.EVERY else DEFAULT_EVERY,
            time=at if isinstance(at, str) and nexsicherung.model.TIME.match(at) else DEFAULT_TIME,
            keep=keep if isinstance(keep, int) and nexsicherung.model.KEEP_MIN <= keep <= nexsicherung.model.KEEP_MAX
            else DEFAULT_KEEP,
        )

    def save_schedule(self, schedule: Schedule) -> None:
        from ..db import SessionLocal

        with SessionLocal() as db:
            settings_service.save(db, {"backup_schedule": schedule.every, "backup_time": schedule.time,
                                       "backup_keep": schedule.keep})


def configure() -> NextransHooks:
    """The module set up for nextrans: its folders, version and hooks. At the start, before ``apply_pending``; done on
    import too, so the tests find it configured."""
    from .. import __version__

    settings = get_settings()
    hooks = NextransHooks()
    nexsicherung.configure(nexsicherung.AppConfig(
        app_name="nextrans", data_dir=settings.data_dir, version=__version__, hooks=hooks,
        database_path=settings.database_path,
        # The card "Speicher" names the files of the drawers on their own ("Dateien"; TRANS-12 AC-7).
        parts={"files": (settings.files_dir.name,)} if settings.files_dir.parent == settings.data_dir else {},
    ))
    return hooks
