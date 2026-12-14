"""API keys (the shared module schluessel): what a key of each right reaches, what no key ever reaches, keys that do not
work, putting a file in over tus with a key, the log, backups, and an older database.

A key acts as its account, never with more: the routes check the account's own rights as for its browser, the key's
right limits what it reaches at all (``deps.KEY_RIGHTS``).
"""

from __future__ import annotations

import logging
import sqlite3
import zipfile
from collections.abc import Iterator
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app.db import SessionLocal, engine, init_db
from app.main import app
from app.models import Account as AccountRow
from app.models import ApiKey, utcnow
from app.services import backup_hooks, backups, logs, schluessel_store, settings_service
from app.vendor import nexschluessel
from tests.conftest import make_account, new_client
from tests.drawer_helpers import TUS, make_drawer, metadata, new_folder, put_in, share

KEYS = "/api/connections/keys"


@pytest.fixture
def kim() -> Iterator[TestClient]:
    """A member signed in in a browser."""
    with new_client(make_account("kim")) as browser:
        yield browser


def make_key(browser: TestClient, right: str, days: int | None = 90) -> str:
    made = browser.post(KEYS, json={"kind": "api", "name": f"Widget {right}", "right": right, "days": days})
    assert made.status_code == 201, made.text
    secret = made.json()["secret"]
    assert secret.startswith("ntr_")
    return secret


def program(secret: str, tab: bool = False) -> TestClient:
    """A program with the key: no cookie and, unless asked, no tab (``X-Nextrans-Client``)."""
    headers = {"Authorization": f"Bearer {secret}"}
    if tab:
        headers["X-Nextrans-Client"] = "kde-widget-0a1b2c3d"
    return TestClient(app, base_url="http://testserver", headers=headers)


def code(answer: Any) -> str:
    return answer.json()["detail"]["code"]


def tus_start(client: TestClient, drawer_id: int, name: str, length: int, folder: int | None = None) -> Any:
    meta: dict[str, object] = {"drawer": drawer_id, "name": name}
    if folder is not None:
        meta["folder"] = folder
    return client.post("/api/uploads", headers={**TUS, "Upload-Length": str(length),
                                                 "Upload-Metadata": metadata(**meta)})


def tus_send(client: TestClient, location: str, data: bytes, offset: int = 0) -> Any:
    return client.patch(location, content=data, headers={**TUS, "Upload-Offset": str(offset),
                                                         "Content-Type": "application/offset+octet-stream"})


# --- making keys -----------------------------------------------------------------------------------------------------


def test_a_member_makes_lists_and_revokes_a_key_in_the_browser(kim: TestClient) -> None:
    listing = kim.get(KEYS).json()
    assert listing["app"] == "nextrans" and listing["api"] is True and not listing["mcp"]
    assert [kind["id"] for kind in listing["kinds"]] == ["api"]
    assert listing["kinds"][0]["rights"] == ["read", "upload", "write"]
    secret = make_key(kim, "upload")
    keys = kim.get(KEYS).json()["keys"]
    assert [(key["name"], key["right"], key["prefix"]) for key in keys] == [("Widget upload", "upload", secret[:8])]
    assert secret not in kim.get(KEYS).text
    with SessionLocal() as db:
        row = db.query(ApiKey).one()
        assert row.token_hash == nexschluessel.digest(secret) and secret not in (row.prefix + row.name)
    assert kim.delete(f"{KEYS}/{keys[0]['id']}").status_code == 204
    assert kim.get(KEYS).json()["keys"] == []


def test_the_module_configuration_is_nextrans_own() -> None:
    kind = schluessel_store.CONFIG.kind("api")
    assert kind is not None and kind.prefix == "ntr_" and schluessel_store.CONFIG.kind("mcp") is None
    # Beside the API, the switches of the iPhone and iPad app (module geraete) sit in the same card.
    assert schluessel_store.CONFIG.switches == ("api", "app", "pairing") and schluessel_store.CONFIG.programs is False
    assert logs.KEY_PREFIXES.count("ntr_") == 1


# --- each right ------------------------------------------------------------------------------------------------------


def test_a_reading_key_lists_drawers_reads_one_and_downloads_but_puts_nothing_in(kim: TestClient) -> None:
    drawer = make_drawer(kim, "Fotos")
    entry = put_in(kim, drawer["id"], "a.txt", b"hello")
    with program(make_key(kim, "read")) as reader:
        listed = reader.get("/api/drawers")
        assert listed.status_code == 200 and drawer["id"] in [row["id"] for row in listed.json()["own"]]
        assert [row["name"] for row in reader.get(f"/api/drawers/{drawer['id']}").json()["entries"]] == ["a.txt"]
        assert reader.get(f"/api/downloads/entries/{entry}").content == b"hello"
        assert reader.get(f"/api/downloads/drawers/{drawer['id']}/zip").status_code == 200
        assert reader.get(f"/api/previews/entries/{entry}").status_code == 200
        me = reader.get("/api/auth/me").json()
        assert me == {"id": me["id"], "name": "kim", "display_name": "Kim", "right": "read",
                      "key": {"name": "Widget read", "expires_at": me["key"]["expires_at"]}}
        refused = tus_start(reader, drawer["id"], "b.txt", 3)
        assert refused.status_code == 403 and code(refused) == "scope_missing"
        assert code(reader.post(f"/api/drawers/{drawer['id']}/folders", json={"name": "x"})) == "scope_missing"
        assert code(reader.post("/api/drawers", json={"name": "Neu", "expires_at": drawer["expires_at"]})) == \
            "scope_missing"
        assert code(reader.delete(f"/api/drawers/{drawer['id']}")) == "scope_missing"


def test_an_uploading_key_reads_and_puts_files_and_folders_in_but_makes_no_drawer(kim: TestClient) -> None:
    drawer = make_drawer(kim, "Abgabe")
    with program(make_key(kim, "upload"), tab=True) as widget:
        assert widget.get("/api/drawers").status_code == 200
        folder = widget.post(f"/api/drawers/{drawer['id']}/folders", json={"name": "Scans", "parent_id": None})
        assert folder.status_code == 201, folder.text
        started = tus_start(widget, drawer["id"], "scan.pdf", 6, folder=folder.json()["id"])
        assert started.status_code == 201, started.text
        location = started.headers["Location"]
        assert widget.head(location, headers=TUS).headers["Upload-Offset"] == "0"
        assert tus_send(widget, location, b"abc").status_code == 204
        assert widget.head(location, headers=TUS).headers["Upload-Offset"] == "3"
        done = tus_send(widget, location, b"def", offset=3)
        assert done.status_code == 204 and done.headers["Nextrans-Entry"]
        empty = tus_start(widget, drawer["id"], "leer.txt", 0)
        assert empty.status_code == 201 and empty.headers["Location"] == "/api/uploads/done"
        given_up = tus_start(widget, drawer["id"], "weg.bin", 10)
        assert widget.delete(given_up.headers["Location"], headers=TUS).status_code == 204
        refused = widget.post("/api/drawers", json={"name": "Neu", "expires_at": drawer["expires_at"]})
        assert refused.status_code == 403 and code(refused) == "scope_missing"
        assert code(widget.patch(f"/api/drawers/{drawer['id']}", json={"name": "Anders"})) == "scope_missing"
    files = {row["name"]: row for row in kim.get(f"/api/drawers/{drawer['id']}").json()["entries"]}
    assert set(files) == {"Scans", "scan.pdf", "leer.txt"}
    assert kim.get(f"/api/downloads/entries/{files['scan.pdf']['id']}").content == b"abcdef"


def test_a_writing_key_does_what_its_account_does_in_the_browser(kim: TestClient) -> None:
    with program(make_key(kim, "write")) as writer:
        made = make_drawer(writer, "Vom Skript")
        assert writer.patch(f"/api/drawers/{made['id']}", json={"name": "Umbenannt"}).status_code == 200
        put_in(writer, made["id"], "a.txt", b"1")
        assert writer.delete(f"/api/drawers/{made['id']}").status_code in (200, 204)


@pytest.mark.parametrize("right", ["read", "upload", "write"])
@pytest.mark.parametrize(("method", "path"), [
    ("GET", KEYS), ("POST", KEYS), ("GET", "/api/connections/interfaces"), ("GET", "/api/connections/admin/keys"),
    ("PUT", "/api/me/profile"), ("PUT", "/api/me/zone"), ("GET", "/api/me/notices"), ("PUT", "/api/auth/password"),
    ("GET", "/api/auth/sessions"), ("GET", "/api/auth/access"), ("PUT", "/api/auth/avatar"),
    ("POST", "/api/auth/totp/begin"), ("GET", "/api/server/storage/backups"), ("POST", "/api/server/storage/backups"),
    ("GET", "/api/server/limits"), ("GET", "/api/settings"), ("GET", "/api/accounts"), ("GET", "/api/invites"),
    ("GET", "/api/logs"), ("GET", "/api/oidc/me"),
])
def test_no_key_reaches_the_settings_of_the_account_or_the_server_backups_or_keys(right: str, method: str,
                                                                                  path: str) -> None:
    """Also an operator's key of the right "write": the account's and the server's settings stay in the browser."""
    from app.models import OPERATOR

    with new_client(make_account("chef", OPERATOR)) as browser, program(make_key(browser, right)) as key:
        answer = key.request(method, path, json={})
        assert answer.status_code == 403 and code(answer) == "browser_only", (method, path, answer.text)


def test_a_key_never_sees_more_than_its_account(kim: TestClient) -> None:
    with new_client(make_account("ben")) as ben:
        hidden = make_drawer(ben, "Nur Ben")
        shared = make_drawer(ben, "Mit Kim")
    kim_row = SimpleNamespace(id=kim.get("/api/auth/me").json()["id"])
    share(shared["id"], kim_row, "read")  # type: ignore[arg-type]
    with program(make_key(kim, "write")) as writer:
        listed = writer.get("/api/drawers").json()
        seen = [row["id"] for row in listed["own"]] + [row["id"] for row in listed["shared"]]
        assert shared["id"] in seen and hidden["id"] not in seen
        assert writer.get(f"/api/drawers/{hidden['id']}").status_code == 404
        refused = tus_start(writer, hidden["id"], "a.txt", 1)
        assert refused.status_code in (403, 404) and code(refused) in ("drawer_gone", "not_found")
        # Shared to read: the key may read, but put nothing in, as its account may not.
        assert writer.get(f"/api/drawers/{shared['id']}").status_code == 200
        assert code(tus_start(writer, shared["id"], "a.txt", 1)) == "read_only"
        assert code(writer.post(f"/api/drawers/{shared['id']}/folders", json={"name": "x"})) == "read_only"


# --- keys that do not work -------------------------------------------------------------------------------------------


def _row(secret: str) -> int:
    with SessionLocal() as db:
        found = db.query(ApiKey).filter_by(token_hash=nexschluessel.digest(secret)).one()
        return found.id


def test_a_revoked_key_answers_401(kim: TestClient) -> None:
    secret = make_key(kim, "read")
    with program(secret) as key:
        assert key.get("/api/drawers").status_code == 200
        assert kim.delete(f"{KEYS}/{_row(secret)}").status_code == 204
        refused = key.get("/api/drawers")
        assert refused.status_code == 401
        assert refused.json()["detail"]["code"] == "sign_in_required"
        assert refused.json()["detail"]["key_code"] == "token_invalid"


def test_an_expired_key_answers_401(kim: TestClient) -> None:
    secret = make_key(kim, "upload", days=30)
    with SessionLocal() as db:
        row = db.get(ApiKey, _row(secret))
        assert row is not None
        row.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    with program(secret) as key:
        assert key.get("/api/drawers").status_code == 401
        assert key.head("/api/uploads/done", headers=TUS).status_code == 401


def test_a_key_the_operator_blocked_or_of_a_blocked_account_answers_401(kim: TestClient) -> None:
    from app.models import OPERATOR

    secret = make_key(kim, "read")
    with new_client(make_account("chef", OPERATOR)) as operator, program(secret) as key:
        key_id = _row(secret)
        assert operator.post(f"/api/connections/admin/keys/{key_id}/block").status_code == 200
        assert key.get("/api/drawers").status_code == 401
        assert operator.post(f"/api/connections/admin/keys/{key_id}/unblock").status_code == 200
        assert key.get("/api/drawers").status_code == 200
        with SessionLocal() as db:
            row = db.query(AccountRow).filter_by(name="kim").one()
            row.blocked_at = utcnow()
            db.commit()
        assert key.get("/api/drawers").status_code == 401


def test_a_key_answers_api_off_while_the_operator_switched_the_interface_off(kim: TestClient) -> None:
    from app.models import OPERATOR

    secret = make_key(kim, "read")
    with new_client(make_account("chef", OPERATOR)) as operator, program(secret) as key:
        assert operator.put("/api/connections/interfaces", json={"api": False}).status_code == 200
        refused = key.get("/api/drawers")
        assert refused.status_code == 403 and code(refused) == "api_off"
        operator.put("/api/connections/interfaces", json={"api": True})
        assert key.get("/api/drawers").status_code == 200


def test_disconnect_all_and_deleting_the_account_take_the_keys(kim: TestClient) -> None:
    from app.services.konten_store import KontenStore

    secret = make_key(kim, "read")
    with SessionLocal() as db:
        account_id = db.query(AccountRow).filter_by(name="kim").one().id
        store = KontenStore(db)
        assert [access.kind for access in store.list_access(account_id)] == ["api_key"]
        assert store.revoke_access(account_id) == 1
        db.commit()
    with program(secret) as key:
        assert key.get("/api/drawers").status_code == 401
    make_key(kim, "read")
    with SessionLocal() as db:
        KontenStore(db).purge_account(account_id)
        db.commit()
        assert db.query(ApiKey).count() == 0


# --- the browser's walls stay ----------------------------------------------------------------------------------------


def test_a_browser_change_still_needs_its_tab_while_a_key_needs_none(kim: TestClient) -> None:
    drawer = make_drawer(kim, "Wand")
    with TestClient(app, base_url="http://testserver") as bare:
        bare.cookies.update(kim.cookies)
        refused = bare.post(f"/api/drawers/{drawer['id']}/folders", json={"name": "x"})
        assert refused.status_code == 400 and code(refused) == "client_required"
    with program(make_key(kim, "upload")) as key:
        assert key.post(f"/api/drawers/{drawer['id']}/folders", json={"name": "x"}).status_code == 201


def test_a_key_beside_a_cookie_counts_as_the_key_and_a_wrong_key_never_falls_back_to_the_cookie(
        kim: TestClient) -> None:
    secret = make_key(kim, "read")
    with new_client(make_account("ben")) as ben:
        ben.headers["Authorization"] = f"Bearer {secret}"
        assert ben.get("/api/auth/me").json()["name"] == "kim"
        assert code(ben.post("/api/drawers", json={"name": "x", "expires_at": "2099-01-01T00:00:00Z"})) == \
            "scope_missing"
        ben.headers["Authorization"] = "Bearer ntr_" + "x" * 43
        assert ben.get("/api/auth/me").status_code == 401


# --- the log ---------------------------------------------------------------------------------------------------------


def test_a_key_never_reaches_the_log(kim: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    secret = make_key(kim, "read")
    assert secret[4:] not in logs.redact(f"GET /api/drawers Authorization: Bearer {secret}")
    assert logs.redact(f"key {secret} used") == "key ntr_… used"
    with caplog.at_level(logging.DEBUG), program(secret) as key:
        key.get("/api/drawers")
        key.get("/api/auth/me")
    assert secret[4:] not in caplog.text


# --- backups ---------------------------------------------------------------------------------------------------------


def test_keys_go_into_a_backup_as_their_hash_and_come_back_with_it(kim: TestClient, tmp_path: Any,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    secret = make_key(kim, "upload")
    made = backups.create(kind=backups.MANUAL)
    pending = tmp_path / "pending"
    pending.mkdir()
    with zipfile.ZipFile(backups.folder() / made.name) as archive:
        database = archive.read(backup_hooks.DATABASE_ENTRY)
        assert secret.encode() not in database
        (pending / "nextrans.db").write_bytes(database)
    data = tmp_path / "data"
    (data / "files").mkdir(parents=True)
    settings = SimpleNamespace(database_path=data / "nextrans.db", data_dir=data, files_dir=data / "files")
    monkeypatch.setattr(backup_hooks, "get_settings", lambda: settings)
    backup_hooks.NextransHooks().apply(pending)
    with sqlite3.connect(data / "nextrans.db") as connection:
        rows = connection.execute("SELECT token_hash, right FROM api_keys").fetchall()
    assert rows == [(nexschluessel.digest(secret), "upload")]


# --- an older database -----------------------------------------------------------------------------------------------


def test_a_database_without_the_table_gets_it_at_the_start_and_keeps_its_rows(kim: TestClient) -> None:
    drawer = make_drawer(kim, "Bleibt")
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE api_keys"))
    assert not inspect(engine).has_table("api_keys")
    init_db()
    assert inspect(engine).has_table("api_keys")
    with engine.connect() as connection:
        made_sql = connection.execute(text("SELECT sql FROM sqlite_master WHERE name = 'api_keys'")).scalar_one()
    assert "AUTOINCREMENT" in made_sql
    assert kim.get(f"/api/drawers/{drawer['id']}").json()["name"] == "Bleibt"
    with program(make_key(kim, "read")) as key:
        assert key.get(f"/api/drawers/{drawer['id']}").status_code == 200


def test_the_switch_is_on_from_the_start() -> None:
    with SessionLocal() as db:
        assert settings_service.get(db, "api_enabled") is True


def test_folders_by_a_key_come_from_its_account(kim: TestClient) -> None:
    drawer = make_drawer(kim, "Ordner")
    with program(make_key(kim, "upload")) as key:
        made = new_folder(key, drawer["id"], "Von unterwegs")
    assert made["name"] == "Von unterwegs"
