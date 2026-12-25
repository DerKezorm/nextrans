"""nextrans-ios Etappe 1, the server: a paired iPhone or iPad works on nextrans's member routes with its key
(SRV-2), uploads that resume over long pauses (SRV-8), ``Idempotency-Key`` on what makes something (SRV-10), and the
module geraete in nextrans (SRV-1: ``hello``, ``me``, switches, the mail after pairing, the sweep)."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import clock
from app.db import SessionLocal
from app.main import app
from app.models import Account, ApiToken, IdempotentAnswer
from app.models_accounts import MailOutbox
from app.models_drawers import Drawer, Entry, Upload
from app.routers import live as live_router
from app.services import geraete, idempotency, settings_service, uploads
from app.services.konten_store import KontenStore
from app.vendor.nexkonten import manage

from .conftest import make_account, new_client, pair_device
from .drawer_helpers import TUS, later, make_drawer, metadata, send, share, start_upload

DEVICE_HEADERS = {"X-Nex-App": "nextrans-ios/1.0.0 (iPhone; iOS 26.1)"}


def _device(token: str) -> TestClient:
    """What the app is: no cookie, no tab header, only its key."""
    return TestClient(app, base_url="http://testserver",
                      headers={"Authorization": f"Bearer {token}", **DEVICE_HEADERS})


def _code(answer) -> str:  # type: ignore[no-untyped-def]
    return answer.json()["detail"]["code"]


@pytest.fixture
def kim() -> Account:
    return make_account("kim")


@pytest.fixture
def phone(kim: Account) -> TestClient:
    return _device(pair_device(kim.id, "Kims iPhone"))


# --- SRV-2: the key on the member routes -------------------------------------------------------------------------


def test_srv2_a_device_works_with_its_drawers_as_its_account(client: TestClient, operator: Account, kim: Account,
                                                             phone: TestClient) -> None:
    made = phone.post("/api/drawers", json={"name": "Fotos Sommer", "expires_at": later(7)})
    assert made.status_code == 201, made.text
    drawer = made.json()
    listing = phone.get("/api/drawers").json()
    assert [row["name"] for row in listing["own"]] == ["Fotos Sommer"]
    # The own room taken and the limits beside it: what the app checks before it puts a file in.
    assert listing["room_used"] == 0 and "limits" in listing and "largest_file" in str(listing["limits"])
    folder = phone.post(f"/api/drawers/{drawer['id']}/folders", json={"name": "Strand", "parent_id": None})
    assert folder.status_code == 201
    started = start_upload(phone, drawer["id"], "bild.jpg", 5, folder.json()["id"])
    assert started.status_code == 201, started.text
    done = send(phone, started.headers["Location"], b"hallo")
    assert done.status_code == 204 and done.headers["Nextrans-Entry"]
    entry = int(done.headers["Nextrans-Entry"])
    assert phone.get(f"/api/downloads/entries/{entry}").content == b"hallo"
    assert phone.get(f"/api/drawers/{drawer['id']}").json()["level"] == "owner"
    assert phone.get("/api/me/room").status_code == 200
    me = phone.get("/api/auth/me").json()
    assert me["name"] == "kim"
    # Someone else's drawer stays out of reach.
    other = make_drawer(client, "Betreiber")
    assert phone.get(f"/api/drawers/{other['id']}").status_code == 404


def test_srv2_a_device_shares_with_and_without_the_mail(client: TestClient, operator: Account, kim: Account,
                                                        phone: TestClient) -> None:
    with SessionLocal() as db:
        settings_service.save(db, {"smtp_host": "smtp.example.com", "smtp_from": "trans@example.com",
                                   "public_url": "https://trans.example.com"})
    drawer = phone.post("/api/drawers", json={"name": "Geteilt", "expires_at": later(3)}).json()
    ben, anna = make_account("ben"), make_account("anna")
    quiet = phone.put(f"/api/sharing/drawer/{drawer['id']}/people/{ben.id}", json={"level": "read"},
                      headers={"X-Nextrans-Share-Mail": "off"})
    assert quiet.status_code == 200, quiet.text
    loud = phone.put(f"/api/sharing/drawer/{drawer['id']}/people/{anna.id}", json={"level": "edit"})
    assert loud.status_code == 200
    with SessionLocal() as db:
        letters = [json.loads(row.letter) for row in db.scalars(select(MailOutbox))]
    shared = [letter["to"] for letter in letters if letter["kind"] == "share"]
    assert shared == ["anna@example.com"]


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/api/accounts"),
    ("GET", "/api/settings"),
    ("GET", "/api/connections/keys"),
    ("PUT", "/api/auth/password"),
    ("GET", "/api/auth/sessions"),
    ("GET", "/api/server/space"),
    ("GET", "/api/app-devices"),
    ("POST", "/api/app-pairing"),
    ("GET", "/api/logs"),
    ("PUT", "/api/me/theme"),
])
def test_srv2_the_operators_and_security_routes_answer_browser_only(method: str, path: str, operator: Account) -> None:
    """Even an operator's phone: none of the account's security, keys or the operator's pages."""
    phone = _device(pair_device(operator.id))
    answer = phone.request(method, path, json={})
    assert answer.status_code == 403, (path, answer.text)
    assert _code(answer) == "browser_only"


def test_srv2_the_members_own_pages_stay_open(phone: TestClient) -> None:
    assert phone.get("/api/me/notices").status_code == 200
    assert phone.put("/api/me/zone", json={"zone": "Europe/Berlin"}).status_code in (200, 204)


def test_srv2_a_disconnected_device_and_a_blocked_account_hear_the_modules_reasons(
        client: TestClient, operator: Account, kim: Account) -> None:
    token = pair_device(kim.id)
    phone = _device(token)
    assert phone.get("/api/drawers").status_code == 200
    with SessionLocal() as db:
        manage.block(KontenStore(db), kim.id, actor_id=operator.id, actor_confirmed=True)
    refused = phone.get("/api/drawers")
    assert refused.status_code == 401 and _code(refused) == "account_blocked"
    with SessionLocal() as db:
        manage.unblock(KontenStore(db), kim.id, actor_id=operator.id, actor_confirmed=True)
    # The device rested while the account was out (G26) and works again.
    assert phone.get("/api/drawers").status_code == 200
    with SessionLocal() as db:
        assert geraete.disconnect_all(db, kim.id) == 1
        db.commit()
    gone = phone.get("/api/drawers")
    assert gone.status_code == 401 and _code(gone) == "device_disconnected"
    unknown = _device("trd_" + "x" * 43).get("/api/drawers")
    assert unknown.status_code == 401


def test_srv2_the_operators_switch_app_turns_every_device_away(operator: Account, phone: TestClient) -> None:
    with SessionLocal() as db:
        settings_service.save(db, {"app_enabled": False})
    answer = phone.get("/api/drawers")
    assert answer.status_code in (401, 403) and _code(answer) == "app_disabled"
    with SessionLocal() as db:
        settings_service.save(db, {"app_enabled": True})
    assert phone.get("/api/drawers").status_code == 200


def test_srv2_the_stream_of_changes_follows_the_device(kim: Account) -> None:
    """``/api/live`` checks a device's key each beat: disconnected, the stream ends."""
    token = pair_device(kim.id)
    assert live_router._still_signed_in(None, kim.id, token) is True
    with SessionLocal() as db:
        geraete.disconnect_all(db, kim.id)
        db.commit()
    assert live_router._still_signed_in(None, kim.id, token) is False


# --- SRV-1: the module in nextrans -------------------------------------------------------------------------------


def test_srv1_hello_names_the_ways_in_and_what_nextrans_offers(operator: Account) -> None:
    hello = TestClient(app, base_url="http://testserver").get("/api/app/1/hello").json()
    assert hello["app"] == "nextrans" and hello["sign_in"] == ["password"]
    assert {"drawers", "uploads", "idempotency", "sharing", "guest_links", "mailbox", "live"} <= set(hello["features"])


def test_srv1_me_names_the_device_and_the_account(kim: Account, phone: TestClient) -> None:
    me = phone.get("/api/app/1/me").json()
    assert me["account"]["login"] == "kim" and me["device"]["name"] == "Kims iPhone"
    assert "drawers" in me["features"]


def test_srv1_the_switches_sit_beside_the_api_in_the_interfaces_card(client: TestClient, operator: Account,
                                                                       phone: TestClient) -> None:
    assert client.get("/api/connections/interfaces").json() == {"api": True, "app": True, "pairing": True}
    changed = client.put("/api/connections/interfaces", json={"pairing": False})
    assert changed.status_code == 200 and changed.json()["pairing"] is False
    # No new device while pairing is off; the paired one works on.
    refused = client.post("/api/app-pairing", json={})
    assert refused.status_code == 403
    assert phone.get("/api/drawers").status_code == 200


def test_srv1_a_block_keeps_the_device_but_drops_open_pairings(client: TestClient, operator: Account,
                                                              kim: Account) -> None:
    pair_device(kim.id)
    with new_client(kim) as browser:
        assert browser.post("/api/app-pairing", json={}).status_code == 201
    with SessionLocal() as db:
        manage.block(KontenStore(db), kim.id, actor_id=operator.id, actor_confirmed=True)
    with SessionLocal() as db:
        from app.models import AppPairing

        assert db.scalar(select(func.count()).select_from(AppPairing)) == 0
        assert db.scalar(select(func.count()).select_from(ApiToken).where(ApiToken.account_id == kim.id)) == 1


# --- SRV-10: Idempotency-Key ---------------------------------------------------------------------------------------


def test_srv10_the_same_key_gives_the_same_drawer_and_never_a_second(phone: TestClient) -> None:
    key = str(uuid.uuid4())
    body = {"name": "Umzug", "expires_at": later(5)}
    first = phone.post("/api/drawers", json=body, headers={"Idempotency-Key": key})
    again = phone.post("/api/drawers", json=body, headers={"Idempotency-Key": key})
    assert first.status_code == again.status_code == 201
    assert first.json()["id"] == again.json()["id"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Drawer)) == 1
    # Another request under the same key is refused; another key makes another drawer.
    other = phone.post("/api/drawers", json={**body, "name": "Anders"}, headers={"Idempotency-Key": key})
    assert other.status_code == 409 and _code(other) == "idempotency_key_reused"
    assert phone.post("/api/drawers", json=body, headers={"Idempotency-Key": str(uuid.uuid4())}).status_code == 201


def test_srv10_a_key_belongs_to_its_account(kim: Account, phone: TestClient) -> None:
    key = str(uuid.uuid4())
    body = {"name": "Gleich", "expires_at": later(5)}
    mine = phone.post("/api/drawers", json=body, headers={"Idempotency-Key": key}).json()
    other = _device(pair_device(make_account("lea").id))
    theirs = other.post("/api/drawers", json=body, headers={"Idempotency-Key": key})
    assert theirs.status_code == 201 and theirs.json()["id"] != mine["id"]


def test_srv10_a_bad_key_is_refused_and_without_one_nothing_changes(phone: TestClient) -> None:
    body = {"name": "Ohne", "expires_at": later(5)}
    bad = phone.post("/api/drawers", json=body, headers={"Idempotency-Key": "kurz"})
    assert bad.status_code == 400 and _code(bad) == "invalid_input"
    assert phone.post("/api/drawers", json=body).json()["id"] != phone.post("/api/drawers", json=body).json()["id"]


def test_srv10_the_same_key_gives_the_same_folder_never_a_2(phone: TestClient) -> None:
    drawer = phone.post("/api/drawers", json={"name": "Fotos", "expires_at": later(5)}).json()
    key = str(uuid.uuid4())
    body = {"name": "Strand", "parent_id": None}
    first = phone.post(f"/api/drawers/{drawer['id']}/folders", json=body, headers={"Idempotency-Key": key})
    again = phone.post(f"/api/drawers/{drawer['id']}/folders", json=body, headers={"Idempotency-Key": key})
    assert first.json() == again.json() and again.json()["name"] == "Strand"
    names = [row["name"] for row in phone.get(f"/api/drawers/{drawer['id']}").json()["entries"]]
    assert names == ["Strand"]


def test_srv10_the_same_key_gives_the_same_upload_and_after_it_arrived_its_entry(phone: TestClient) -> None:
    drawer = phone.post("/api/drawers", json={"name": "Fotos", "expires_at": later(5)}).json()
    key = str(uuid.uuid4())
    headers = {**TUS, "Upload-Length": "6", "Idempotency-Key": key,
               "Upload-Metadata": metadata(drawer=drawer["id"], name="a.jpg")}
    first = phone.post("/api/uploads", headers=headers)
    assert send(phone, first.headers["Location"], b"abc").status_code == 204
    again = phone.post("/api/uploads", headers=headers)
    assert again.status_code == 201
    assert again.headers["Location"] == first.headers["Location"] and again.headers["Upload-Offset"] == "3"
    done = send(phone, first.headers["Location"], b"def", offset=3)
    entry = done.headers["Nextrans-Entry"]
    after = phone.post("/api/uploads", headers=headers)
    assert after.status_code == 201
    assert after.headers["Location"] == "/api/uploads/done" and after.headers["Nextrans-Entry"] == entry
    assert after.headers["Upload-Offset"] == "6"
    names = [row["name"] for row in phone.get(f"/api/drawers/{drawer['id']}").json()["entries"]]
    assert names == ["a.jpg"]


@pytest.mark.parametrize("deleted", [False, True])
def test_srv8_an_upload_that_arrived_answers_all_there_and_never_comes_twice(phone: TestClient, deleted: bool) -> None:
    """The share sheet hands a file to iOS and never hears that it arrived; the app asks with HEAD. A 404 there made
    it send the file again, also one deleted meanwhile (25.12.2026)."""
    drawer = phone.post("/api/drawers", json={"name": "Fotos", "expires_at": later(5)}).json()
    headers = {**TUS, "Upload-Length": "6", "Idempotency-Key": str(uuid.uuid4()),
               "Upload-Metadata": metadata(drawer=drawer["id"], name="a.jpg")}
    location = phone.post("/api/uploads", headers=headers).headers["Location"]
    entry = send(phone, location, b"abcdef").headers["Nextrans-Entry"]
    if deleted:
        assert phone.post(f"/api/drawers/{drawer['id']}/entries/delete",
                          json={"ids": [int(entry)]}).json() == {"deleted": 1}
    asked = phone.head(location, headers=TUS)
    assert asked.status_code == 200
    assert (asked.headers["Upload-Offset"], asked.headers["Upload-Length"]) == ("6", "6")
    assert asked.headers["Nextrans-Entry"] == entry
    # The last piece once more (its answer was lost): where the upload stands, nothing changes.
    again = send(phone, location, b"abcdef")
    assert again.status_code == 409 and again.headers["Upload-Offset"] == "6" and _code(again) == "offset_mismatch"
    names = [row["name"] for row in phone.get(f"/api/drawers/{drawer['id']}").json()["entries"]]
    assert names == ([] if deleted else ["a.jpg"])


def test_srv8_a_browsers_upload_without_a_key_answers_all_there_too(client: TestClient, operator: Account) -> None:
    location = start_upload(client, make_drawer(client)["id"], "a.txt", 3).headers["Location"]
    entry = send(client, location, b"abc").headers["Nextrans-Entry"]
    asked = client.head(location, headers=TUS)
    assert asked.status_code == 200 and asked.headers["Nextrans-Entry"] == entry
    assert asked.headers["Upload-Offset"] == asked.headers["Upload-Length"] == "3"
    clock.shift(timedelta(days=7, hours=1))
    assert client.head(location, headers=TUS).status_code == 404


def test_srv8_an_upload_that_arrived_before_the_update_answers_while_its_file_is_there(phone: TestClient) -> None:
    drawer = phone.post("/api/drawers", json={"name": "Fotos", "expires_at": later(5)}).json()
    headers = {**TUS, "Upload-Length": "3", "Idempotency-Key": str(uuid.uuid4()),
               "Upload-Metadata": metadata(drawer=drawer["id"], name="a.jpg")}
    location = phone.post("/api/uploads", headers=headers).headers["Location"]
    entry = send(phone, location, b"abc").headers["Nextrans-Entry"]
    with SessionLocal() as db:
        db.scalars(select(IdempotentAnswer).where(IdempotentAnswer.entry == int(entry))).one().length = None
        db.commit()
    assert phone.head(location, headers=TUS).headers["Upload-Offset"] == "3"
    phone.post(f"/api/drawers/{drawer['id']}/entries/delete", json={"ids": [int(entry)]})
    assert phone.head(location, headers=TUS).status_code == 404


def test_srv8_an_upload_that_arrived_is_told_only_to_its_account(client: TestClient, operator: Account,
                                                                phone: TestClient) -> None:
    drawer = phone.post("/api/drawers", json={"name": "Fotos", "expires_at": later(5)}).json()
    headers = {**TUS, "Upload-Length": "1", "Idempotency-Key": str(uuid.uuid4()),
               "Upload-Metadata": metadata(drawer=drawer["id"], name="a.jpg")}
    location = phone.post("/api/uploads", headers=headers).headers["Location"]
    assert send(phone, location, b"a").status_code == 204
    assert client.head(location, headers=TUS).status_code == 404
    assert send(client, location, b"a").status_code == 404


def test_srv10_ec11_an_upload_given_up_starts_anew_under_the_same_key(phone: TestClient) -> None:
    drawer = phone.post("/api/drawers", json={"name": "Fotos", "expires_at": later(30)}).json()
    key = str(uuid.uuid4())
    headers = {**TUS, "Upload-Length": "4", "Idempotency-Key": key,
               "Upload-Metadata": metadata(drawer=drawer["id"], name="b.jpg")}
    first = phone.post("/api/uploads", headers=headers)
    clock.shift(uploads.DEVICE_QUIET_FOR + timedelta(hours=1))
    uploads.sweep()
    again = phone.post("/api/uploads", headers=headers)
    assert again.status_code == 201 and again.headers["Location"] != first.headers["Location"]
    assert send(phone, again.headers["Location"], b"data").status_code == 204


def test_srv10_the_answers_go_after_seven_days(phone: TestClient) -> None:
    phone.post("/api/drawers", json={"name": "Alt", "expires_at": later(30)},
               headers={"Idempotency-Key": str(uuid.uuid4())})
    clock.shift(timedelta(days=6))
    idempotency.sweep()
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(IdempotentAnswer)) == 1
    clock.shift(timedelta(days=2))
    idempotency.sweep()
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(IdempotentAnswer)) == 0


# --- SRV-8: resumable from outside ---------------------------------------------------------------------------------


def test_srv8_a_devices_upload_waits_a_week_a_browsers_a_day(client: TestClient, operator: Account,
                                                            phone: TestClient) -> None:
    mine = phone.post("/api/drawers", json={"name": "Handy", "expires_at": later(30)}).json()
    theirs = make_drawer(client, "Browser", days=30)
    from_phone = start_upload(phone, mine["id"], "film.mov", 10)
    from_browser = start_upload(client, theirs["id"], "film.mov", 10)
    assert send(phone, from_phone.headers["Location"], b"12345").status_code == 204
    send(client, from_browser.headers["Location"], b"12345")
    with SessionLocal() as db:
        assert {row.by_device for row in db.scalars(select(Upload))} == {True, False}
    clock.shift(timedelta(days=3))
    uploads.sweep()
    with SessionLocal() as db:
        left = list(db.scalars(select(Upload)))
    assert [row.by_device for row in left] == [True]
    # A HEAD starts the week anew; after six more days the upload is still there and goes on.
    assert phone.head(from_phone.headers["Location"], headers=TUS).headers["Upload-Offset"] == "5"
    clock.shift(timedelta(days=6))
    uploads.sweep()
    done = send(phone, from_phone.headers["Location"], b"67890", offset=5)
    assert done.status_code == 204 and done.headers["Nextrans-Entry"]


def test_srv8_each_piece_its_own_patch_and_an_offset_conflict_is_repeatable(phone: TestClient) -> None:
    drawer = phone.post("/api/drawers", json={"name": "Stücke", "expires_at": later(5)}).json()
    location = start_upload(phone, drawer["id"], "gross.bin", 12).headers["Location"]
    assert send(phone, location, b"aaaa").headers["Upload-Offset"] == "4"
    # A piece sent again from the old offset: 409 with where it stands, as often as asked, nothing changes.
    for _ in range(2):
        conflict = send(phone, location, b"aaaa", offset=0)
        assert conflict.status_code == 409 and conflict.headers["Upload-Offset"] == "4"
        assert _code(conflict) == "offset_mismatch"
    # A piece that broke off half way: what came stays, HEAD tells, the rest follows.
    assert send(phone, location, b"bb", offset=4).headers["Upload-Offset"] == "6"
    assert phone.head(location, headers=TUS).headers["Upload-Offset"] == "6"
    done = send(phone, location, b"bbcccc", offset=6)
    assert done.status_code == 204
    entry = int(done.headers["Nextrans-Entry"])
    assert phone.get(f"/api/downloads/entries/{entry}").content == b"aaaabbbbcccc"


def test_srv8_an_editor_device_puts_into_a_shared_drawer(client: TestClient, operator: Account, kim: Account,
                                                         phone: TestClient) -> None:
    drawer = make_drawer(client, "Gemeinsam")
    share(drawer["id"], kim, "edit")
    started = start_upload(phone, drawer["id"], "x.txt", 1)
    assert send(phone, started.headers["Location"], b"x").status_code == 204
    with SessionLocal() as db:
        assert db.scalar(select(Entry.name).where(Entry.drawer_id == drawer["id"])) == "x.txt"


# --- the mail after pairing (as nexdiary) ------------------------------------------------------------------------


def test_srv1_pairing_by_qr_gives_a_key_that_works_and_tells_the_account_by_mail(client: TestClient,
                                                                                  operator: Account,
                                                                                  kim: Account) -> None:
    with SessionLocal() as db:
        settings_service.save(db, {"smtp_host": "smtp.example.com", "smtp_from": "trans@example.com",
                                   "public_url": "https://trans.example.com"})
    with new_client(kim) as browser:
        started = browser.post("/api/app-pairing", json={})
    assert started.status_code == 201, started.text
    picked = TestClient(app, base_url="http://testserver").post(
        f"/api/app/1/pairing/{started.json()['id']}/key",
        json={"secret": started.json()["secret"], "device_name": "Kims iPad", "device_kind": "ipados"},
        headers=DEVICE_HEADERS)
    assert picked.status_code == 200, picked.text
    token = picked.json()["token"]
    assert token.startswith("trd_")
    assert _device(token).get("/api/drawers").status_code == 200
    with SessionLocal() as db:
        letters = [json.loads(row.letter) for row in db.scalars(select(MailOutbox))]
    assert [letter["to"] for letter in letters] == ["kim@example.com"]
    assert "Kims iPad" in str(letters[0]["text"])
