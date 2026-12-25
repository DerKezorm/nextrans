"""A slow disk under the database: what only reads never fails or waits for a lock because of the note "last used",
one connection stays open while the server runs (the write-ahead log is not made anew by every writer), and a restore
still swaps the file safely. The stream of changes is no slow request."""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update

from app import db as db_module
from app import middleware
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.models import Account, ApiKey, ApiToken, AuthSession, Setting, utcnow
from app.services import backup_hooks, backups
from app.vendor.nexsicherung import restore

from .conftest import PASSWORD, make_account, new_client, pair_device
from .drawer_helpers import make_drawer, put_in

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


def test_a_file_opens_and_downloads_while_another_writer_holds_the_database(client: TestClient,
                                                                            operator: Account) -> None:
    """That a file is no longer new is a note as well: it stays new until it is opened again."""
    drawer = make_drawer(client)["id"]
    ben = make_account("ben")
    assert client.put(f"/api/sharing/drawer/{drawer}/people/{ben.id}", json={"level": "edit"},
                      headers={"X-Nextrans-Share-Mail": "off"}).status_code == 200
    with new_client(ben) as ben_page:
        file = put_in(ben_page, drawer, "Liste.txt", b"1234")

        def new() -> int:
            return client.get(f"/api/drawers/{drawer}").json()["new"]

        for path in (f"/api/downloads/entries/{file}", f"/api/previews/entries/{file}",
                     f"/api/downloads/drawers/{drawer}/zip"):
            with locked():
                soon(client, path)
                # For the one who put it in nothing was new in the first place.
                soon(ben_page, path)
            assert new() == 1
        soon(client, f"/api/downloads/entries/{file}")
        assert new() == 0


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


# --- One connection stays open (``test_held_database.py`` has the rest) --------------------------------------------


def wal() -> Path:
    path = get_settings().database_path
    return path.with_name(path.name + "-wal")


def test_the_log_stays_while_the_server_runs_and_goes_when_it_stops() -> None:
    with TestClient(app):
        assert db_module.held.is_open is True
        assert wal().stat().st_size > 0, "made at the start, not by the first writer"
        inode = wal().stat().st_ino
        for number in range(3):
            with SessionLocal() as db:
                db.merge(Setting(key="probe", value=str(number)))
                db.commit()
        assert wal().stat().st_ino == inode, "every writer used the same log"
    assert db_module.held.is_open is False and not wal().exists()


@pytest.mark.parametrize("fails", [False, True])
def test_a_restore_while_the_database_is_held(client: TestClient, operator: Account, monkeypatch: pytest.MonkeyPatch,
                                              fails: bool) -> None:
    """The whole way: a backup, a change after it, the staged restore. Restored, the change is gone; failed, it is
    there, and so is the key of the server."""
    key = get_settings().data_dir / "secret.key"
    key.write_text("the key of the backup", encoding="utf-8")
    try:
        name = backups.create().name
        key.write_text("a key made later", encoding="utf-8")
        with SessionLocal() as db:
            db.merge(Setting(key="probe", value="after the backup"))
            db.commit()
        monkeypatch.setattr(restore, "restart_soon", lambda: None)
        answer = client.post(f"/api/server/storage/backups/{name}/restore", json={"password": PASSWORD})
        assert answer.status_code == 202, answer.text
        held: list[bool] = []

        def step(_database: Path) -> None:
            held.append(db_module.held.is_open)
            if fails:
                raise RuntimeError("a step after the restore fails")

        monkeypatch.setattr(backup_hooks, "after_restore", step)
        assert backups.apply_pending() is not fails
        assert held == [False] and db_module.held.is_open is True
        with SessionLocal() as db:
            assert db.scalar(select(Setting.value).where(Setting.key == "probe")) == (
                "after the backup" if fails else None)
        assert key.read_text(encoding="utf-8") == ("a key made later" if fails else "the key of the backup")
        assert not [path.name for path in get_settings().data_dir.iterdir()
                    if ".replaced-" in path.name or ".restored-" in path.name]
    finally:
        key.unlink(missing_ok=True)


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
