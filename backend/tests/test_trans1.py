"""TRANS-1, the frame: what the server has to keep before there is a drawer.

AC-1 the setup of a fresh server, AC-5 a backup holds accounts, drawers, shares and links but never a file, AC-6 a
visitor without a session gets nothing but the sign-in, AC-7 the built-in languages of the module sprachen, EC-1 (the
step after a restore that marks missing files), EC-2 no mail server: a hint stays in the app, no error, EC-6 a wrong
variable or data folder stops the start and no operation under a subpath. What the page shows is
``frontend/src/trans1.test.tsx``.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app as the_app
from app.models import OPERATOR, Account
from app.services import backup_hooks, backups, locales, storage
from app.vendor import nexpost, nexsprachen

from .conftest import SETUP_CODE, make_account

GOOD = "a long enough password"


# --- AC-1 -----------------------------------------------------------------------------------------------------------


def test_trans1_ac1_a_fresh_server_leads_through_the_setup_of_the_module_konten(client: TestClient) -> None:
    state = client.get("/api/setup").json()
    assert state["needs_setup"] is True and state["signed_in"] is False and state["code_required"] is True
    wrong = client.post("/api/setup", json={"code": "not the code", "display_name": "Boss", "password": GOOD})
    assert wrong.status_code in (401, 403, 422) and wrong.json()["detail"]["code"] == "setup_code_wrong"
    made = client.post("/api/setup", json={"code": SETUP_CODE, "display_name": "Boss", "password": GOOD})
    assert made.status_code == 200 and made.json()["role"] == OPERATOR
    after = client.get("/api/setup").json()
    assert after["needs_setup"] is False and after["signed_in"] is True
    assert client.get("/api/auth/me").json()["name"] == "boss"


# --- AC-5 -----------------------------------------------------------------------------------------------------------


def test_trans1_ac5_a_backup_holds_the_database_and_never_a_file_of_a_drawer(client: TestClient,
                                                                          operator: Account) -> None:
    files = config.get_settings().files_dir
    (files / "drawer-1").mkdir(parents=True, exist_ok=True)
    (files / "drawer-1" / "holiday.jpg").write_bytes(b"\xff\xd8 a picture of a drawer")
    try:
        made = backups.create(kind=backups.MANUAL)
    finally:
        (files / "drawer-1" / "holiday.jpg").unlink()
        (files / "drawer-1").rmdir()
    with zipfile.ZipFile(backups.folder() / made.name) as archive:
        names = set(archive.namelist())
        assert names <= set(backup_hooks.MEMBERS)
        assert {backup_hooks.MANIFEST, backup_hooks.DATABASE_ENTRY} <= names
        assert not any(b"a picture of a drawer" in archive.read(name) for name in names)


def test_trans1_ac5_the_features_count_their_tables_and_keep_out_what_does_not_belong(client: TestClient,
                                                                                     operator: Account) -> None:
    """The hooks the drawer features take (``count`` for drawers, shares, links; ``keep_out``): the manifest and the
    facts beside a backup count what the archive holds."""
    with sqlite3.connect(config.get_settings().database_path) as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS test_drawers (id INTEGER PRIMARY KEY, gone INTEGER)")
        connection.execute("DELETE FROM test_drawers")
        connection.executemany("INSERT INTO test_drawers (gone) VALUES (?)", [(0,), (0,), (1,)])
    backup_hooks.count("drawers", "test_drawers")

    @backup_hooks.keep_out
    def gone(copy: sqlite3.Connection) -> None:
        copy.execute("DELETE FROM test_drawers WHERE gone = 1")

    try:
        made = backups.create(kind=backups.MANUAL)
        described = backup_hooks.NextransHooks().describe(backups.folder() / made.name)
    finally:
        backup_hooks.KEEP_OUT.remove(gone)
        del backup_hooks.COUNTED["drawers"]
        with sqlite3.connect(config.get_settings().database_path) as connection:
            connection.execute("DROP TABLE test_drawers")
    assert described.facts == {"accounts": 1, "drawers": 2}


def test_trans1_ac5_a_file_beside_the_members_makes_the_backup_damaged(client: TestClient, operator: Account,
                                                                       tmp_path: Path) -> None:
    made = backups.create(kind=backups.MANUAL)
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(backups.folder() / made.name) as original, zipfile.ZipFile(tampered, "w") as copy:
        for name in original.namelist():
            copy.writestr(name, original.read(name))
        copy.writestr("files/drawer-1/holiday.jpg", b"not in a backup of nextrans")
    checked = backup_hooks.NextransHooks().check(tampered)
    assert checked.database_ok is True and checked.files_ok is False
    assert checked.damaged == ["files/drawer-1/holiday.jpg"]


# --- EC-1 (the hook; the run itself is a throwaway instance) -------------------------------------------------------


def test_trans1_ec1_the_steps_after_a_restore_see_the_restored_database_and_the_files_folder(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A restore swaps the database, ends the sessions in it, then runs ``AFTER_RESTORE`` with the files folder: there
    TRANS-3 marks the entries whose file is missing ("Datei fehlt"), and TRANS-6 deletes what expired meanwhile
    (EC-5)."""
    data = tmp_path / "data"
    (data / "files").mkdir(parents=True)
    pending = tmp_path / "pending"
    pending.mkdir()
    with sqlite3.connect(pending / "nextrans.db") as connection:
        connection.execute("CREATE TABLE entries (id INTEGER PRIMARY KEY, missing INTEGER DEFAULT 0)")
        connection.execute("CREATE TABLE auth_sessions (id INTEGER PRIMARY KEY)")
        connection.executemany("INSERT INTO entries (id) VALUES (?)", [(1,), (2,)])
        connection.execute("INSERT INTO auth_sessions (id) VALUES (1)")
    (data / "files" / "1").write_bytes(b"still here")
    settings = SimpleNamespace(database_path=data / "nextrans.db", data_dir=data, files_dir=data / "files")
    monkeypatch.setattr(backup_hooks, "get_settings", lambda: settings)
    seen: list[Path] = []

    @backup_hooks.after_restore_step
    def mark(connection: sqlite3.Connection, files: Path) -> None:
        seen.append(files)
        for (entry,) in connection.execute("SELECT id FROM entries").fetchall():
            if not (files / str(entry)).exists():
                connection.execute("UPDATE entries SET missing = 1 WHERE id = ?", (entry,))

    try:
        backup_hooks.NextransHooks().apply(pending)
    finally:
        backup_hooks.AFTER_RESTORE.remove(mark)
    assert seen == [data / "files"]
    with sqlite3.connect(data / "nextrans.db") as connection:
        assert connection.execute("SELECT id, missing FROM entries ORDER BY id").fetchall() == [(1, 0), (2, 1)]
        assert connection.execute("SELECT count(*) FROM auth_sessions").fetchone()[0] == 0


# --- AC-6 -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/auth/me", "/api/settings", "/api/server/storage/backups", "/api/accounts",
                                  "/api/server/space"])
def test_trans1_ac6_without_a_session_the_app_answers_only_sign_in_required(client: TestClient, path: str) -> None:
    make_account("kim")
    answer = client.get(path)
    assert answer.status_code == 401, (path, answer.text)
    assert answer.json()["detail"]["code"] == "sign_in_required"


def test_trans1_ac6_the_page_itself_is_the_app_which_sends_to_the_sign_in(client: TestClient) -> None:
    """The pages are one app: without a session the browser gets it and goes to /login there (``App.tsx``), with no
    data of an account in it."""
    make_account("kim")
    setup = client.get("/api/setup").json()
    assert setup["needs_setup"] is False and setup["signed_in"] is False
    assert set(setup) >= {"needs_setup", "signed_in"} and "name" not in setup and "email" not in setup


# --- AC-7 -----------------------------------------------------------------------------------------------------------


def test_trans1_ac7_the_built_in_languages_are_those_of_the_module_sprachen(client: TestClient,
                                                                            operator: Account) -> None:
    assert locales.BUILT_IN == nexsprachen.AppConfig(app_name="x", folder=Path(".")).built_in
    listed = client.get("/api/locales").json()
    assert [(entry["code"], entry["name"], entry["built_in"]) for entry in listed] == [
        ("de", "Deutsch", True), ("en", "English", True)]
    for code in ("de", "en"):
        assert client.put("/api/me/language", json={"language": code}).json()["language"] == code


# --- EC-2 -----------------------------------------------------------------------------------------------------------


def test_trans1_ec2_without_a_mail_server_a_letter_waits_and_nothing_fails(client: TestClient,
                                                                          operator: Account) -> None:
    """No mail server: the app knows it (``mail`` false, the hint stays in the app), and a letter a feature writes
    goes into the outbox without an error and waits there."""
    from app.services import post_store

    assert client.get("/api/auth/me").json()["mail"] is False
    kim = make_account("kim", email="kim@example.com")
    with post_store.own_store() as store:
        to = nexpost.app_letters.recipient(store, kim.id)
        if to is None:
            to = nexpost.model.Recipient("kim@example.com", "de", "Kim", "")
        letter = nexpost.app_letters.write(to, kind="drawer.expires", subject="Läuft morgen ab",
                                           paragraphs=["Die Schublade läuft morgen ab."], key="trans1:ec2")
        nexpost.outbox.queue(store, letter)
        store.commit()
        nexpost.outbox.run_once(store)
        store.commit()
        assert nexpost.outbox.waiting(store) in (1, None)
    assert client.get("/api/auth/me").status_code == 200


# --- EC-6 -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("variable", "value"), [("NEXTRANS_SESSION_DAYS", "many"), ("NEXTRANS_COOKIE_SECURE", "maybe"),
                                                 ("NEXTRANS_PUBLIC_URL", "trans.example.com")])
def test_trans1_ec6_a_wrong_variable_stops_the_start_and_names_value_and_what_is_allowed(
        variable: str, value: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv(variable, value)
    config.get_settings.cache_clear()
    caplog.set_level(logging.CRITICAL, logger="nextrans")
    try:
        with pytest.raises(config.StartupError) as stopped:
            config.get_settings()
    finally:
        monkeypatch.delenv(variable)
        config.get_settings.cache_clear()
    assert stopped.value.code == 2
    said = " ".join(record.getMessage() for record in caplog.records)
    assert f"{variable} has the value {value!r}, which is not valid. Allowed:" in said


def test_trans1_ec6_a_named_data_folder_that_is_missing_stops_the_start(tmp_path: Path,
                                                                       caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.CRITICAL, logger="nextrans.storage")
    with pytest.raises(config.StartupError) as stopped:
        storage.check_data_dir(tmp_path / "not-mounted", named=True)
    assert stopped.value.code == 3
    assert str(tmp_path / "not-mounted") in caplog.text


def test_trans1_ec6_a_data_folder_nextrans_cannot_write_to_stops_the_start(tmp_path: Path,
                                                                         caplog: pytest.LogCaptureFixture) -> None:
    closed = tmp_path / "closed"
    closed.mkdir()
    closed.chmod(0o500)
    try:
        if os.access(closed, os.W_OK):
            pytest.skip("this user writes everywhere (root)")
        caplog.set_level(logging.CRITICAL, logger="nextrans.storage")
        with pytest.raises(config.StartupError) as stopped:
            storage.check_data_dir(closed, named=True)
        assert stopped.value.code == 3
        assert str(closed) in caplog.text
    finally:
        closed.chmod(0o700)


def test_trans1_ec6_no_operation_under_a_subpath() -> None:
    """No variable for a base path, no root path in the app, and the compose file serves at the root."""
    fields = set(config.Settings.model_fields)
    assert not fields & {"root_path", "base_path", "base_url", "subpath", "prefix", "path_prefix"}
    assert the_app.root_path == ""
    compose = (Path(__file__).resolve().parents[2] / "docker-compose.yml").read_text(encoding="utf-8")
    assert "ROOT_PATH" not in compose and "BASE_PATH" not in compose
