"""A slow disk under the database: what only reads never fails or waits for a lock because of the note "last used",
one connection stays open while the server runs (the write-ahead log is not made anew by every writer), and a restore
still swaps the file safely. The stream of changes is no slow request."""

from __future__ import annotations

import logging
import shutil
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import new_client, pair_device
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update

from app import db as db_module
from app import middleware
from app.config import get_settings
from app.db import SessionLocal, engine
from app.main import app
from app.models import Account, ApiKey, ApiToken, AuthSession, Setting, utcnow
from app.services import backup_hooks

#: Well below the wait of an ordinary write (``db.BUSY_SECONDS``), with room for a busy machine.
SOON = 5.0


@contextmanager
def locked() -> Iterator[None]:
    """Another writer holds the write lock, as one that waits for the disk does."""
    other = sqlite3.connect(get_settings().database_path, isolation_level=None)
    try:
        other.execute("BEGIN IMMEDIATE")
        yield
    finally:
        other.execute("ROLLBACK")
        other.close()


def soon(client: TestClient, path: str, **headers: str) -> Any:
    start = time.perf_counter()
    answer = client.get(path, headers=headers)
    assert answer.status_code == 200, answer.text
    assert time.perf_counter() - start < SOON
    return answer


def used(column: Any, table: Any) -> Any:
    with SessionLocal() as db:
        return db.scalar(select(column).select_from(table))


# --- "Last used" is only a note ------------------------------------------------------------------------------------


def test_a_key_reads_while_another_writer_holds_the_database(client: TestClient, operator: Account) -> None:
    made = client.post("/api/connections/keys", json={"kind": "api", "name": "Backup", "right": "read", "days": 90})
    assert made.status_code == 201, made.text
    bearer = f"Bearer {made.json()['secret']}"
    with new_client() as program:
        with locked():
            for path in ("/api/recent", "/api/drawers"):
                soon(program, path, Authorization=bearer)
        assert used(ApiKey.last_used_at, ApiKey) is None
        # The next one notes it again.
        soon(program, "/api/recent", Authorization=bearer)
        assert used(ApiKey.last_used_at, ApiKey) is not None


def test_a_paired_device_reads_while_another_writer_holds_the_database(client: TestClient, operator: Account) -> None:
    """The app of a newer version, too: its model and version are noted together with the use."""
    bearer = f"Bearer {pair_device(operator.id)}"
    said = {"X-Nex-App": "nextrans-ios/1.1.4 (iPhone; iOS 27.2)"}
    with SessionLocal() as db:
        db.execute(update(ApiToken).values(last_used_at=None))
        db.commit()
    with new_client() as phone:
        with locked():
            soon(phone, "/api/recent", Authorization=bearer, **said)
        assert used(ApiToken.last_used_at, ApiToken) is None
        soon(phone, "/api/recent", Authorization=bearer, **said)
        assert used(ApiToken.last_used_at, ApiToken) is not None


def test_a_browser_reads_while_another_writer_holds_the_database(client: TestClient, operator: Account) -> None:
    with SessionLocal() as db:
        db.execute(update(AuthSession).values(last_seen_at=utcnow() - timedelta(hours=1)))
        db.commit()
    with locked():
        soon(client, "/api/drawers")


def test_a_note_waits_only_a_moment_and_a_real_write_as_long_as_before(operator: Account) -> None:
    def wait(db: Any) -> int:
        return db.execute(text("PRAGMA busy_timeout")).scalar()

    with SessionLocal() as db:
        seen: list[int] = []
        assert db_module.note(db, lambda: seen.append(wait(db))) is True
        assert seen == [db_module.NOTE_WAIT_MS]
        assert wait(db) == db_module.BUSY_SECONDS * 1000
        with locked():
            assert db_module.note(db, lambda: db.execute(update(Account).values(display_name="x"))) is False
        assert wait(db) == db_module.BUSY_SECONDS * 1000
        assert db.scalar(select(Account.display_name)) != "x"


def test_a_note_that_fails_for_another_reason_is_no_busy_database(operator: Account) -> None:
    with SessionLocal() as db, pytest.raises(Exception, match="no such table"):
        db_module.note(db, lambda: db.execute(text("UPDATE nothing_here SET x = 1")))


# --- One connection stays open -------------------------------------------------------------------------------------


def wal() -> Path:
    path = get_settings().database_path
    return path.with_name(path.name + "-wal")


def test_the_log_stays_while_the_server_runs_and_goes_when_it_stops() -> None:
    with TestClient(app):
        assert wal().stat().st_size > 0, "made at the start, not by the first writer"
        with SessionLocal() as db:
            db.scalar(select(Setting.key))
        inode = wal().stat().st_ino
        for number in range(3):
            with SessionLocal() as db:
                db.merge(Setting(key="probe", value=str(number)))
                db.commit()
        assert wal().stat().st_ino == inode, "every writer used the same log"
        # Nothing of it stays open: anybody may write.
        with locked():
            pass
    assert not wal().exists()


def test_the_first_write_goes_through_the_connection_that_stays(tmp_path: Path) -> None:
    """Held open alone is not enough: the first writer would still make the log and wait for the disk with the lock."""
    db_module.hold_open()
    try:
        assert wal().stat().st_size > 0
        assert db_module.held_open() is True
        db_module.hold_open()
    finally:
        db_module.let_go()
    assert db_module.held_open() is False and not wal().exists()


def test_a_connection_that_cannot_be_held_does_not_keep_the_server_from_starting(
        monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    def refuse() -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(engine, "raw_connection", refuse)
    with caplog.at_level(logging.WARNING):
        db_module.hold_open()
    assert db_module.held_open() is False
    assert "could not be held open" in caplog.text


# --- A restore -----------------------------------------------------------------------------------------------------


@pytest.fixture
def own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    """A data folder of its own with a database the server holds open, and a backup that waits to be restored."""
    data = tmp_path / "data"
    (data / "files").mkdir(parents=True)
    settings = SimpleNamespace(database_path=data / "nextrans.db", data_dir=data, files_dir=data / "files")
    monkeypatch.setattr(backup_hooks, "get_settings", lambda: settings)
    fresh = db_module.create_engine(f"sqlite:///{settings.database_path}", poolclass=db_module.NullPool,
                                    connect_args={"check_same_thread": False})
    db_module.event.listen(fresh, "connect", db_module._pragmas)
    monkeypatch.setattr(db_module, "engine", fresh)
    with fresh.begin() as connection:
        connection.execute(text("CREATE TABLE notes (word TEXT)"))
        connection.execute(text("INSERT INTO notes VALUES ('before')"))
    pending = tmp_path / "pending"
    pending.mkdir()
    with sqlite3.connect(pending / "nextrans.db") as backup:
        backup.execute("CREATE TABLE notes (word TEXT)")
        backup.execute("INSERT INTO notes VALUES ('restored')")
    backup.close()
    db_module.hold_open()
    yield SimpleNamespace(data=data, pending=pending, database=settings.database_path)
    db_module.let_go()


def words() -> list[str]:
    with db_module.engine.connect() as connection:
        return list(connection.execute(text("SELECT word FROM notes ORDER BY rowid")).scalars())


def write(word: str) -> None:
    with db_module.engine.begin() as connection:
        connection.execute(text("INSERT INTO notes VALUES (:word)"), {"word": word})


def leftovers(own: SimpleNamespace) -> list[str]:
    return sorted(path.name for path in own.data.iterdir() if "replaced" in path.name)


def test_a_restore_lets_go_of_the_database_and_holds_the_new_one(own: SimpleNamespace,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    held: list[bool] = []
    monkeypatch.setattr(backup_hooks, "after_restore", lambda _database: held.append(db_module.held_open()))
    backup_hooks.NextransHooks().apply(own.pending)
    assert held == [False], "nothing is held while the file is swapped"
    assert db_module.held_open() is True
    write("after")
    assert words() == ["restored", "after"]
    # What was written went into the new file, not into the one that is gone.
    with sqlite3.connect(own.database) as other:
        assert other.execute("SELECT count(*) FROM notes").fetchone()[0] == 2
    other.close()
    assert leftovers(own) == []


def fail(_database: Path) -> None:
    raise RuntimeError("a step after the restore fails")


def test_a_restore_that_fails_puts_the_database_back_and_holds_it_again(own: SimpleNamespace,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    write("the last one")
    monkeypatch.setattr(backup_hooks, "after_restore", fail)
    with pytest.raises(RuntimeError):
        backup_hooks.NextransHooks().apply(own.pending)
    assert db_module.held_open() is True
    write("after")
    assert words() == ["before", "the last one", "after"]
    assert leftovers(own) == []


@pytest.mark.parametrize("fails", [True, False])
def test_what_a_killed_server_left_in_the_log_survives_a_restore_that_fails(
        own: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, fails: bool) -> None:
    """The restart for a restore ends the process hard when a page still listens; then the log holds what was written
    last. Put back without it, the database had lost that. A restore that works must not read it into the new one."""
    write("only in the log")
    killed = {suffix: own.data / f"kept{suffix}" for suffix in ("", "-wal")}
    for suffix, kept in killed.items():
        shutil.copyfile(own.database.with_name(own.database.name + suffix), kept)
    db_module.let_go()
    for suffix, kept in killed.items():
        shutil.move(kept, own.database.with_name(own.database.name + suffix))
    if fails:
        monkeypatch.setattr(backup_hooks, "after_restore", fail)
        with pytest.raises(RuntimeError):
            backup_hooks.NextransHooks().apply(own.pending)
        assert words() == ["before", "only in the log"]
    else:
        backup_hooks.NextransHooks().apply(own.pending)
        assert words() == ["restored"]
    assert db_module.held_open() is False, "it was not held before (the start applies first)"
    assert leftovers(own) == []


# --- The log of slow requests --------------------------------------------------------------------------------------


@pytest.mark.parametrize(("path", "warned"), [("/api/live", False), ("/api/recent", True), ("/api/drawers/1", True)])
async def test_the_stream_of_changes_is_no_slow_request(path: str, warned: bool, monkeypatch: pytest.MonkeyPatch,
                                                        caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setattr(middleware, "SLOW_MS", 0)

    async def answer(_scope: dict, _receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def nothing(*_args: Any) -> None:
        return None

    with caplog.at_level(logging.DEBUG, logger="nextrans.api"):
        await middleware.RequestContextMiddleware(answer)(
            {"type": "http", "method": "GET", "path": path, "headers": []}, nothing, nothing)
    assert ("Slow request" in caplog.text) is warned


def test_an_error_of_the_stream_is_still_logged() -> None:
    assert "/api/live" not in middleware.QUIET_PATHS
    # An account's other routes keep their warning.
    assert not "/api/recent".startswith(middleware.SLOW_EXPECTED)
