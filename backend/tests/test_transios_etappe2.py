"""nextrans-ios Etappe 2, the server: "Zuletzt abgelegt" over every drawer one sees (SRV-5) and what changed since an
anchor (SRV-7), for the browser, a paired device and an API key with the right "read"."""

from __future__ import annotations

import io
import shutil
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select, text

from app import clock, guest_host
from app.config import get_settings
from app.db import SessionLocal, engine, init_db
from app.main import app
from app.models import Account
from app.models_drawers import ChangeClock, ChangeGone, DrawerShare, Entry
from app.services import backup_hooks, changes, expiry, settings_service
from app.vendor.nexsicherung import tools

from .conftest import make_account, new_client, pair_device
from .drawer_helpers import later, make_drawer, new_folder, put_in, share

SHARING = "/api/sharing/drawer"


def _png() -> bytes:
    data = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 120, 40)).save(data, "PNG")
    return data.getvalue()


def _recent(browser: TestClient, **params: Any) -> dict[str, Any]:
    answer = browser.get("/api/recent", params=params)
    assert answer.status_code == 200, answer.text
    return answer.json()


def _changes(browser: TestClient, since: str | None = None) -> dict[str, Any]:
    answer = browser.get("/api/changes", params={"since": since} if since is not None else {})
    assert answer.status_code == 200, answer.text
    return answer.json()


def _code(answer: Any) -> str:
    return answer.json()["detail"]["code"]


def _sweep_expired() -> None:
    with SessionLocal() as db:
        expiry.sweep_expired(db)


@pytest.fixture
def anna() -> Any:
    account = make_account("anna")
    with new_client(account) as browser:
        browser.account = account  # type: ignore[attr-defined]
        yield browser


# --- SRV-5: "Zuletzt abgelegt" --------------------------------------------------------------------------------------


def test_srv5_every_file_of_own_and_shared_drawers_newest_first_with_its_drawer_folder_and_who(
        client: TestClient, operator: Account, anna: TestClient) -> None:
    own = make_drawer(client, "Urlaub Kroatien", color="sky", icon="camera")
    folder = new_folder(client, own["id"], "Fotos")
    inner = new_folder(client, own["id"], "Strand", folder["id"])
    first = put_in(client, own["id"], "a.txt", b"eins")
    clock.shift(timedelta(minutes=1))
    deep = put_in(client, own["id"], "b.txt", b"zwei", inner["id"])
    hers = make_drawer(anna, "Annas Sachen")
    share(hers["id"], operator, "read")
    clock.shift(timedelta(minutes=1))
    theirs = put_in(anna, hers["id"], "von-anna.txt", b"drei")
    # A drawer of someone else, never shared: nothing of it shows.
    ben = make_account("ben")
    with new_client(ben) as other:
        put_in(other, make_drawer(other, "Bens")["id"], "geheim.txt", b"x")

    items = _recent(client)["items"]
    assert [row["id"] for row in items] == [theirs, deep, first]
    # Folders are no lines of their own (TRANSIOS-9 AC-16); the folder a file lies in comes with it (AC-3).
    assert [row["folder"] for row in items] == [[], [{"id": folder["id"], "name": "Fotos"},
                                                     {"id": inner["id"], "name": "Strand"}], []]
    shared_row, own_row = items[0], items[1]
    assert shared_row["drawer"] == {
        "id": hers["id"], "name": "Annas Sachen", "color": "", "icon": "", "expires_at": hers["expires_at"],
        "content_days": None, "level": "read", "owner": shared_row["drawer"]["owner"]}
    assert shared_row["drawer"]["owner"]["name"] == "Anna"
    assert own_row["drawer"]["level"] == "owner" and own_row["drawer"]["color"] == "sky"
    assert own_row["drawer"]["icon"] == "camera"
    assert shared_row["added_by"]["name"] == "Anna" and own_row["added_by"]["name"] == "Tester"
    # "Neu" for what others put in, never for one's own (AC-4).
    assert (shared_row["new"], own_row["new"]) == (True, False)
    assert {row["size"] for row in items} == {4} and all(row["created_at"] for row in items)
    assert all(row["kind"] == "text" and row["thumb"] is None and row["missing"] is False for row in items)
    # Anna sees her own drawer only: the operator's drawers are not shared with her.
    assert [row["id"] for row in _recent(anna)["items"]] == [theirs]


def test_srv5_pages_follow_the_cursor_without_a_file_twice_even_when_new_ones_arrive(client: TestClient,
                                                                                    operator: Account) -> None:
    drawer = make_drawer(client)
    made = []
    for number in range(5):
        made.append(put_in(client, drawer["id"], f"{number}.txt", b"x"))
    # Two files at the same moment: the id decides.
    clock.shift(timedelta(seconds=1))
    first = _recent(client, limit=2)
    assert [row["id"] for row in first["items"]] == [made[4], made[3]]
    late = put_in(client, drawer["id"], "spaet.txt", b"y")
    second = _recent(client, limit=2, cursor=first["next"])
    third = _recent(client, limit=2, cursor=second["next"])
    assert [row["id"] for row in second["items"] + third["items"]] == [made[2], made[1], made[0]]
    assert third["next"] is None
    assert _recent(client)["items"][0]["id"] == late
    for wrong in ({"cursor": "gestern"}, {"cursor": "1.2.3"}, {"limit": 0}, {"limit": 201}):
        answer = client.get("/api/recent", params=wrong)
        assert answer.status_code == 422 and _code(answer) == "invalid_input"


def test_srv5_an_empty_account_and_what_ran_out_or_is_due_is_not_listed(client: TestClient,
                                                                        operator: Account) -> None:
    assert _recent(client) == {"items": [], "next": None}
    short = make_drawer(client, "Kurz", days=1)
    put_in(client, short["id"], "weg.txt", b"x")
    staying = client.post("/api/drawers", json={"name": "Bleibt", "content_days": 2}).json()
    due = put_in(client, staying["id"], "alt.txt", b"x")
    clock.shift(timedelta(days=1, hours=1))
    fresh = put_in(client, staying["id"], "neu.txt", b"y")
    # The drawer ran out a moment ago, before the minute's round removed it: gone all the same.
    assert [row["id"] for row in _recent(client)["items"]] == [fresh, due]
    clock.shift(timedelta(days=1, hours=1))
    assert [row["id"] for row in _recent(client)["items"]] == [fresh]


def test_srv5_a_picture_has_its_small_picture_a_renamed_or_moved_file_keeps_its_place(client: TestClient,
                                                                                     operator: Account) -> None:
    drawer = make_drawer(client)
    photo = put_in(client, drawer["id"], "IMG_0001.png", _png())
    clock.shift(timedelta(minutes=1))
    later_file = put_in(client, drawer["id"], "notiz.txt", b"x")
    folder = new_folder(client, drawer["id"], "Fotos")
    assert client.patch(f"/api/drawers/{drawer['id']}/entries/{photo}", json={"name": "Strand.png"}).status_code == 200
    assert client.post(f"/api/drawers/{drawer['id']}/entries/move",
                       json={"ids": [photo], "target_id": folder["id"]}).status_code == 200
    items = _recent(client)["items"]
    assert [row["id"] for row in items] == [later_file, photo]
    picture = items[1]
    assert (picture["name"], picture["kind"], picture["folder"]) == (
        "Strand.png", "image", [{"id": folder["id"], "name": "Fotos"}])
    assert picture["thumb"] == f"/api/previews/entries/{photo}/thumb?s={picture['stamp']}"
    assert client.get(picture["thumb"]).status_code == 200
    with SessionLocal() as db:
        db.get(Entry, photo).missing = True
        db.commit()
    gone = _recent(client)["items"][1]
    assert (gone["missing"], gone["thumb"]) == (True, None)


def test_srv5_a_mailbox_drop_says_so(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    with SessionLocal() as db:
        db.add(Entry(drawer_id=drawer["id"], parent_key=0, kind="file", name="scan.pdf", name_fold="scan.pdf",
                     size=0, via_mailbox=True, guest_name="Lisa"))
        db.commit()
    row = _recent(client)["items"][0]
    assert (row["via_mailbox"], row["guest_name"], row["added_by"]) == (True, "Lisa", None)


def test_srv5_srv7_a_device_and_reading_or_uploading_keys_reach_both_a_stranger_does_not(
        client: TestClient, operator: Account) -> None:
    kim = make_account("kim")
    with new_client(kim) as browser:
        drawer = make_drawer(browser, "Kims")
        entry = put_in(browser, drawer["id"], "a.txt", b"x")
        keys = {}
        for right in ("read", "upload"):
            made = browser.post("/api/connections/keys", json={"kind": "api", "name": f"Widget {right}",
                                                               "right": right, "days": 90})
            assert made.status_code == 201, made.text
            keys[right] = made.json()["secret"]
    callers = [TestClient(app, base_url="http://testserver",
                          headers={"Authorization": f"Bearer {pair_device(kim.id)}",
                                   "X-Nex-App": "nextrans-ios/1.0.0 (iPhone; iOS 26.1)"})]
    callers += [TestClient(app, base_url="http://testserver", headers={"Authorization": f"Bearer {secret}"})
                for secret in keys.values()]
    for caller in callers:
        assert [row["id"] for row in _recent(caller)["items"]] == [entry]
        assert [row["id"] for row in _changes(caller)["entries"]] == [entry]
    with TestClient(app, base_url="http://testserver") as nobody:
        assert nobody.get("/api/recent").status_code == 401
        assert nobody.get("/api/changes").status_code == 401
        # The app learns that the server has both before it asks.
        assert {"recent", "changes"} <= set(nobody.get("/api/app/1/hello").json()["features"])


# --- SRV-7: what changed since an anchor ------------------------------------------------------------------------------


def test_srv7_without_an_anchor_everything_with_an_anchor_nothing_until_something_changes(
        client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client, "Alles")
    folder = new_folder(client, drawer["id"], "Ordner")
    entry = put_in(client, drawer["id"], "a.txt", b"x", folder["id"])
    full = _changes(client)
    assert full["full"] is True and full["complete"] == [drawer["id"]]
    assert [row["id"] for row in full["drawers"]] == [drawer["id"]]
    assert {row["id"] for row in full["entries"]} == {folder["id"], entry}
    assert all(row["drawer_id"] == drawer["id"] for row in full["entries"])
    head = full["drawers"][0]
    # The head as the drawer's page has it, without the entries.
    page = client.get(f"/api/drawers/{drawer['id']}").json()
    assert head == {key: value for key, value in page.items() if key not in ("entries", "limits", "room_used")}
    assert full["limits"] == page["limits"] and full["room_used"] == 1
    assert next(row for row in full["entries"] if row["id"] == entry)["picked"] == {"people": [], "guests": 0,
                                                                                   "zip": False}
    quiet = _changes(client, full["anchor"])
    assert (quiet["full"], quiet["drawers"], quiet["entries"], quiet["complete"], quiet["gone"],
            quiet["gone_entries"]) == (False, [], [], [], [], [])
    assert quiet["anchor"] == full["anchor"]


def test_srv7_every_kind_of_change_comes_once(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client, "Vorher")
    folder = new_folder(client, drawer["id"], "Ordner")
    keep = put_in(client, drawer["id"], "bleibt.txt", b"x")
    doomed = put_in(client, drawer["id"], "weg.txt", b"x")
    anchor = _changes(client)["anchor"]

    def step() -> dict[str, Any]:
        nonlocal anchor
        found = _changes(client, anchor)
        anchor = found["anchor"]
        return found

    assert client.patch(f"/api/drawers/{drawer['id']}", json={"name": "Nachher", "color": "red",
                                                               "icon": "star"}).status_code == 200
    found = step()
    assert [(row["name"], row["color"], row["icon"]) for row in found["drawers"]] == [("Nachher", "red", "star")]
    assert found["entries"] == []
    moment = later(20)
    assert client.post(f"/api/drawers/{drawer['id']}/extend", json={"expires_at": moment}).status_code == 200
    assert step()["drawers"][0]["expires_at"][:16] == moment[:16]
    assert client.patch(f"/api/drawers/{drawer['id']}/entries/{keep}", json={"name": "neu.txt"}).status_code == 200
    found = step()
    assert [(row["id"], row["name"]) for row in found["entries"]] == [(keep, "neu.txt")]
    assert client.post(f"/api/drawers/{drawer['id']}/entries/move",
                       json={"ids": [keep], "target_id": folder["id"]}).status_code == 200
    assert [(row["id"], row["parent_id"]) for row in step()["entries"]] == [(keep, folder["id"])]
    made = put_in(client, drawer["id"], "dazu.txt", b"y")
    sub = new_folder(client, drawer["id"], "Unter", folder["id"])
    assert {row["id"] for row in step()["entries"]} == {made, sub["id"]}
    assert client.post(f"/api/drawers/{drawer['id']}/entries/delete", json={"ids": [doomed]}).status_code == 200
    found = step()
    assert found["gone_entries"] == [{"id": doomed, "drawer_id": drawer["id"]}] and found["entries"] == []
    assert [row["files"] for row in found["drawers"]] == [2]
    # A folder deleted takes what is in it; each goes as an entry.
    assert client.post(f"/api/drawers/{drawer['id']}/entries/delete", json={"ids": [folder["id"]]}).status_code == 200
    assert {row["id"] for row in step()["gone_entries"]} == {folder["id"], keep, sub["id"]}
    second = make_drawer(client, "Zweite")
    assert [row["id"] for row in step()["drawers"]] == [second["id"]]
    assert client.delete(f"/api/drawers/{second['id']}").status_code == 204
    found = step()
    assert found["gone"] == [{"id": second["id"], "reason": "deleted"}] and found["drawers"] == []
    # Nothing more: each change came once.
    quiet = step()
    assert (quiet["drawers"], quiet["entries"], quiet["gone"], quiet["gone_entries"]) == ([], [], [], [])


def test_srv7_a_drawer_that_ran_out_goes_before_and_after_the_round(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client, "Kurz", days=1)
    put_in(client, drawer["id"], "a.txt", b"x")
    anchor = _changes(client)["anchor"]
    clock.shift(timedelta(days=1, minutes=5))
    assert _changes(client, anchor)["gone"] == [{"id": drawer["id"], "reason": "expired"}]
    _sweep_expired()
    found = _changes(client, anchor)
    assert found["gone"] == [{"id": drawer["id"], "reason": "expired"}]
    # Its entries go with it, without a tombstone each.
    assert found["gone_entries"] == []
    with SessionLocal() as db:
        assert db.scalar(select(ChangeGone).where(ChangeGone.kind == "entry")) is None


def test_srv7_the_contents_of_a_drawer_that_stays_run_out_as_deleted_entries(client: TestClient,
                                                                          operator: Account) -> None:
    staying = client.post("/api/drawers", json={"name": "Bleibt", "content_days": 1}).json()
    old = put_in(client, staying["id"], "alt.txt", b"x")
    anchor = _changes(client)["anchor"]
    clock.shift(timedelta(days=1, hours=1))
    assert _changes(client, anchor)["gone_entries"] == [{"id": old, "drawer_id": staying["id"]}]


def test_srv7_sharing_brings_the_whole_drawer_ending_it_takes_it_away_and_nothing_leaks(
        client: TestClient, operator: Account, anna: TestClient) -> None:
    drawer = make_drawer(client, "Geteilt")
    folder = new_folder(client, drawer["id"], "Fotos")
    entry = put_in(client, drawer["id"], "a.txt", b"x", folder["id"])
    private = make_drawer(client, "Privat")
    anchor = _changes(anna)["anchor"]
    owner_anchor = _changes(client)["anchor"]
    assert client.put(f"{SHARING}/{drawer['id']}/people/{anna.account.id}", json={"level": "read"},
                      headers={"X-Nextrans-Share-Mail": "off"}).status_code == 200
    found = _changes(anna, anchor)
    assert [row["id"] for row in found["drawers"]] == [drawer["id"]]
    assert found["drawers"][0]["level"] == "read" and found["complete"] == [drawer["id"]]
    assert {row["id"] for row in found["entries"]} == {folder["id"], entry}
    # "Lesen" never sees who picked up (TRANS-9 AC-7).
    assert all("picked" not in row for row in found["entries"])
    anchor = found["anchor"]
    # The owner sees the drawer's head changed: who has it.
    owner = _changes(client, owner_anchor)
    assert [row["access"][0]["name"] for row in owner["drawers"]] == ["Anna"]
    assert owner["complete"] == []
    # A change in a drawer anna does not see stays out of her answer.
    put_in(client, private["id"], "geheim.txt", b"x")
    assert client.delete(f"/api/drawers/{private['id']}").status_code == 204
    quiet = _changes(anna, anchor)
    assert (quiet["drawers"], quiet["entries"], quiet["gone"], quiet["gone_entries"]) == ([], [], [], [])
    # "Bearbeiten": the drawer comes whole again, now with who picked up.
    assert client.put(f"{SHARING}/{drawer['id']}/people/{anna.account.id}", json={"level": "edit"},
                      headers={"X-Nextrans-Share-Mail": "off"}).status_code == 200
    found = _changes(anna, anchor)
    assert found["complete"] == [drawer["id"]] and all("picked" in row for row in found["entries"])
    anchor = found["anchor"]
    assert client.delete(f"{SHARING}/{drawer['id']}/people/{anna.account.id}").status_code in (200, 204)
    found = _changes(anna, anchor)
    assert found["gone"] == [{"id": drawer["id"], "reason": "unshared"}] and found["drawers"] == []
    # Shared again before the app asked: the drawer is there, no tombstone says otherwise.
    share(drawer["id"], anna.account, "read")
    found = _changes(anna, anchor)
    assert found["gone"] == [] and found["complete"] == [drawer["id"]]
    # Its owner deleting it: gone for anna as well.
    anchor = found["anchor"]
    assert client.delete(f"/api/drawers/{drawer['id']}").status_code == 204
    assert _changes(anna, anchor)["gone"] == [{"id": drawer["id"], "reason": "deleted"}]


def test_srv7_new_seen_and_picked_up_show_on_the_entry(client: TestClient, operator: Account,
                                                       anna: TestClient) -> None:
    drawer = make_drawer(client, "Neu")
    share(drawer["id"], anna.account, "read")
    owner_anchor = _changes(client)["anchor"]
    anchor = _changes(anna)["anchor"]
    entry = put_in(client, drawer["id"], "a.txt", b"hallo")
    found = _changes(anna, anchor)
    assert [(row["id"], row["new"]) for row in found["entries"]] == [(entry, True)]
    assert found["drawers"][0]["new"] == 1
    anchor = found["anchor"]
    owner_anchor = _changes(client, owner_anchor)["anchor"]
    # "Alle als gesehen markieren": only "Neu" changes, nothing was picked up.
    assert anna.post(f"/api/drawers/{drawer['id']}/seen").status_code == 204
    found = _changes(anna, anchor)
    assert [(row["id"], row["new"]) for row in found["entries"]] == [(entry, False)]
    assert found["drawers"][0]["new"] == 0
    owner_anchor = _changes(client, owner_anchor)["anchor"]
    assert anna.get(f"/api/downloads/entries/{entry}").content == b"hallo"
    picked = _changes(client, owner_anchor)
    assert [row["picked"]["people"][0]["name"] for row in picked["entries"]] == ["Anna"]


def test_srv7_a_link_for_guests_and_a_new_name_of_a_person_come_as_changes(client: TestClient, operator: Account,
                                                                          anna: TestClient) -> None:
    with SessionLocal() as db:
        settings_service.save(db, {"guest_url": "https://abholen.example.com"})
    guest_host.forget()
    drawer = make_drawer(client, "Link")
    share(drawer["id"], anna.account, "edit")
    entry = put_in(anna, drawer["id"], "von-anna.txt", b"x")
    anchor = _changes(client)["anchor"]
    assert client.post(f"/api/drawers/{drawer['id']}/guest-link").status_code == 200
    found = _changes(client, anchor)
    assert [row["guest_link"] for row in found["drawers"]] == [True]
    anchor = found["anchor"]
    with SessionLocal() as db:
        db.get(Account, anna.account.id).display_name = "Anna Berg"
        db.commit()
    found = _changes(client, anchor)
    assert [(row["id"], row["added_by"]["name"]) for row in found["entries"]] == [(entry, "Anna Berg")]
    assert found["drawers"][0]["access"][0]["name"] == "Anna Berg"
    guest_host.forget()


def test_srv7_an_unknown_foreign_future_or_too_old_anchor_answers_410(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    anchor = _changes(client)["anchor"]
    epoch, seq = anchor.split("-")
    for wrong in ("", "gestern", f"{epoch}-", f"0123456789abcdef-{seq}", f"{epoch}-{int(seq) + 5}", f"{epoch}--1"):
        answer = client.get("/api/changes", params={"since": wrong})
        assert answer.status_code == 410 and _code(answer) == "anchor_expired", wrong
    # A tombstone ages: kept 30 days, then cleared, and an anchor from before it is refused. (Asked of the service: a
    # session of the browser does not live through a month of the app's clock.)
    assert client.delete(f"/api/drawers/{drawer['id']}").status_code == 204
    newer = _changes(client)["anchor"]

    def asked(since: str) -> dict[str, Any]:
        with SessionLocal() as db:
            return changes.collect(db, operator.id, since)

    with SessionLocal() as db:
        assert changes.sweep(db) == 0
    clock.shift(timedelta(days=changes.KEEP_DAYS - 1))
    with SessionLocal() as db:
        assert changes.sweep(db) == 0
    assert asked(anchor)["gone"] == [{"id": drawer["id"], "reason": "deleted"}]
    clock.shift(timedelta(days=2))
    with SessionLocal() as db:
        assert changes.sweep(db) == 1
    with pytest.raises(HTTPException) as refused:
        asked(anchor)
    assert refused.value.status_code == 410 and refused.value.detail["code"] == "anchor_expired"
    assert asked(newer)["gone"] == []
    with SessionLocal() as db:
        assert db.get(ChangeClock, 1).floor > int(anchor.split("-")[1])


def test_srv7_a_restored_backup_counts_in_a_new_epoch(client: TestClient, operator: Account,
                                                      tmp_path: Path) -> None:
    make_drawer(client)
    anchor = _changes(client)["anchor"]
    copy = tmp_path / "restored.db"
    tools.copy_database(get_settings().database_path, copy)
    backup_hooks.after_restore(copy)
    connection = sqlite3.connect(copy)
    try:
        epoch = connection.execute("SELECT epoch FROM change_clock WHERE id = 1").fetchone()[0]
    finally:
        connection.close()
    assert epoch and epoch != anchor.split("-")[0]
    shutil.rmtree(tmp_path, ignore_errors=True)


def test_srv7_the_triggers_come_back_at_every_start_and_an_old_database_gets_the_columns(
        client: TestClient, operator: Account) -> None:
    from app import db as database
    from app.change_triggers import CHANGE_TRIGGERS

    drawer = make_drawer(client)
    entry = put_in(client, drawer["id"], "a.txt", b"x")
    database._drop_change_triggers()
    with engine.begin() as connection:
        connection.execute(text("DROP INDEX ix_entries_seq"))
        connection.execute(text("ALTER TABLE entries DROP COLUMN seq"))
    init_db()
    with engine.connect() as connection:
        made = set(connection.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'")).scalars())
        assert set(CHANGE_TRIGGERS) <= made
        assert "seq" in {row[1] for row in connection.execute(text("PRAGMA table_info(entries)"))}
    # Rows of before stand at 0; a full load brings them, the next change stamps them.
    assert [row["id"] for row in _changes(client)["entries"]] == [entry]
    anchor = _changes(client)["anchor"]
    assert client.patch(f"/api/drawers/{drawer['id']}/entries/{entry}", json={"name": "b.txt"}).status_code == 200
    assert [row["name"] for row in _changes(client, anchor)["entries"]] == ["b.txt"]


def test_srv7_the_clock_counts_in_order_and_a_share_row_is_stamped(client: TestClient, operator: Account,
                                                                  anna: TestClient) -> None:
    drawer = make_drawer(client)
    share(drawer["id"], anna.account, "read")
    with SessionLocal() as db:
        now = db.get(ChangeClock, 1)
        stamp = db.scalar(select(DrawerShare.seq).where(DrawerShare.drawer_id == drawer["id"]))
        assert now is not None and 0 < stamp <= now.seq
