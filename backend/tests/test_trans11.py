"""TRANS-11, the mailbox, on the server's side: opening, changing and closing only by the owner (AC-1, AC-6, AC-7,
EC-13, EC-19); what a guest drops, sees and may take back (AC-2, AC-3, AC-8, AC-14, EC-4, EC-7, EC-8, EC-14, EC-20);
the limit (AC-4, AC-13, EC-1, EC-10, EC-14), the room of the owner and the largest file (AC-10, AC-11, EC-9); the
owner's label and mail (AC-5, AC-9, EC-5); closing while a file comes (EC-11), guessing (EC-3), running out, deleting,
blocking and the operator's switch (AC-12, EC-2, EC-12, EC-21, EC-22); the walls: the drawer API, other guests, path
tricks in names and the address for guests. The page's side is ``frontend/src/trans11.test.tsx``."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any, Self

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import clock, guest_host
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.models import Account, utcnow
from app.models_accounts import MailOutbox
from app.models_drawers import Entry, Mailbox, MailboxGuest, Upload
from app.services import expiry, mailboxes, settings_service, uploads
from app.vendor.nexkonten.brake import BRAKE

from .conftest import PASSWORD, TAB, make_account, new_client
from .drawer_helpers import TUS, make_drawer, metadata, new_folder, put_in

GUEST_URL = "https://abholen.example.com"
BROWSER = {"user-agent": "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"}
MB = 1024 * 1024


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    BRAKE.forget()
    guest_host.forget()
    with SessionLocal() as db:
        settings_service.save(db, {"guest_url": GUEST_URL})
    yield
    BRAKE.forget()
    guest_host.forget()


class Guest:
    """A browser without an account at a mailbox: its key as its own storage keeps it."""

    def __init__(self, token: str, key: str = "") -> None:
        self.token = token
        self.key = key
        self.http = TestClient(app, base_url="http://testserver", headers={**TAB, **BROWSER})

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.http.close()

    def headers(self) -> dict[str, str]:
        return {"X-Nextrans-Guest": self.key}

    def visit(self, password: str | None = None) -> Any:
        body: dict[str, Any] = {"key": self.key}
        if password is not None:
            body["password"] = password
        answer = self.http.post(f"/api/b/{self.token}/visit", json=body)
        if answer.status_code == 200:
            self.key = answer.json()["key"]
        return answer

    def opened(self, password: str | None = None) -> dict[str, Any]:
        answer = self.visit(password)
        assert answer.status_code == 200, answer.text
        return answer.json()

    def page(self) -> Any:
        return self.http.get(f"/api/b/{self.token}", headers=self.headers())

    def start(self, name: str, length: int, folder: int | None = None, who: str = "") -> Any:
        meta: dict[str, object] = {"name": name, "guest": who}
        if folder is not None:
            meta["folder"] = folder
        return self.http.post(f"/api/b/{self.token}/uploads", headers={
            **TUS, **self.headers(), "Upload-Length": str(length), "Upload-Metadata": metadata(**meta)})

    def send(self, location: str, data: bytes, offset: int = 0) -> Any:
        return self.http.patch(location, content=data, headers={
            **TUS, **self.headers(), "Upload-Offset": str(offset), "Content-Type": "application/offset+octet-stream"})

    def drop(self, name: str, data: bytes, folder: int | None = None, who: str = "") -> int:
        started = self.start(name, len(data), folder, who)
        assert started.status_code == 201, started.text
        if not data:
            return int(started.headers["Nextrans-Entry"])
        done = self.send(started.headers["Location"], data)
        assert done.status_code == 204, done.text
        return int(done.headers["Nextrans-Entry"])

    def folder(self, name: str, parent: int | None = None, who: str = "") -> Any:
        return self.http.post(f"/api/b/{self.token}/folders", headers=self.headers(),
                              json={"name": name, "parent_id": parent, "guest_name": who})

    def remove(self, entry_id: int) -> Any:
        return self.http.delete(f"/api/b/{self.token}/entries/{entry_id}", headers=self.headers())


def open_box(client: TestClient, drawer_id: int) -> str:
    answer = client.post(f"/api/drawers/{drawer_id}/mailbox")
    assert answer.status_code == 200, answer.text
    url = answer.json()["box"]["url"]
    assert url.startswith(f"{GUEST_URL}/b/")
    return url.rsplit("/", 1)[1]


def options(client: TestClient, drawer_id: int, **values: Any) -> Any:
    return client.patch(f"/api/drawers/{drawer_id}/mailbox", json=values)


def rows(drawer_id: int) -> list[Entry]:
    with SessionLocal() as db:
        found = list(db.scalars(select(Entry).where(Entry.drawer_id == drawer_id).order_by(Entry.id)))
        for row in found:
            db.expunge(row)
    return found


def names(drawer_id: int, parent: int | None = None) -> list[str]:
    return sorted(row.name for row in rows(drawer_id) if row.parent_id == parent)


@pytest.fixture
def box(client: TestClient, operator: Account) -> dict[str, Any]:
    drawer = make_drawer(client)["id"]
    put_in(client, drawer, "Vom Besitzer.txt", b"geheim")
    return {"drawer": drawer, "token": open_box(client, drawer)}


# --- The owner --------------------------------------------------------------------------------------------------------


def test_trans11_ac1_ac7_one_mailbox_per_drawer_with_the_servers_suggestion(client: TestClient,
                                                                           box: dict[str, Any]) -> None:
    drawer, token = box["drawer"], box["token"]
    # A second click, a second window: the same mailbox.
    assert open_box(client, drawer) == token
    with SessionLocal() as db:
        assert len(list(db.scalars(select(Mailbox)))) == 1
    view = client.get(f"/api/drawers/{drawer}/mailbox").json()
    assert view == {"allowed": True, "https": True, "suggest": 5 * 1024**3,
                    "box": {"url": f"{GUEST_URL}/b/{token}", "readable": True, "limit": 5 * 1024**3, "used": 0,
                            "password": False, "until": None}}
    # 192 random bits.
    assert len(token) == 32
    assert client.get(f"/api/drawers/{drawer}").json()["mailbox_state"] == {"limit": 5 * 1024**3, "used": 0,
                                                                            "allowed": True}
    # The suggestion is the operator's (TRANS-12).
    with SessionLocal() as db:
        settings_service.save(db, {"mailbox_suggest_gb": 2})
    other = make_drawer(client, "Zweite")["id"]
    open_box(client, other)
    assert client.get(f"/api/drawers/{other}/mailbox").json()["box"]["limit"] == 2 * 1024**3


def test_trans11_ac1_ac13_ec10_limit_and_password_change_at_once(client: TestClient, box: dict[str, Any]) -> None:
    drawer, token = box["drawer"], box["token"]
    with Guest(token) as one:
        one.opened()
        one.drop("a.bin", b"a" * MB)
        assert options(client, drawer, limit=MB).status_code == 200
        # Lowered to what lies there: nothing more fits, nothing is deleted (EC-10).
        refused = one.start("b.bin", 1)
        assert refused.status_code == 413 and refused.json()["detail"]["code"] == "mailbox_full"
        assert len([row for row in rows(drawer) if row.via_mailbox]) == 1
        assert options(client, drawer, limit=3 * MB).status_code == 200
        assert one.page().json()["free"] == 2 * MB
        assert one.start("b.bin", MB).status_code == 201
        for wrong in (0, -1, 1.5, "3", True, None):
            assert options(client, drawer, limit=wrong).status_code == 422, wrong
        assert options(client, drawer, password="").status_code == 422
        assert options(client, drawer, password="geheim-123").json()["box"]["password"] is True
        # The guest's browser has to give the new password before it goes on.
        assert one.page().status_code == 403
        asked = one.visit()
        assert asked.status_code == 401 and asked.json()["detail"]["code"] == "guest_password"
        assert asked.json()["detail"]["owner"]["name"] == "Tester"
        assert one.visit("geheim-123").status_code == 200
        assert options(client, drawer, password=None).json()["box"]["password"] is False


def test_trans11_ac6_ec11_ec13_closing_stops_at_once_keeps_what_came_and_a_new_one_has_a_new_address(
        client: TestClient, box: dict[str, Any]) -> None:
    drawer, token = box["drawer"], box["token"]
    with Guest(token) as one:
        one.opened()
        came = one.drop("da.txt", b"angekommen")
        started = one.start("unterwegs.bin", 2 * MB)
        location = started.headers["Location"]
        assert one.send(location, b"x" * MB).status_code == 204
        assert client.delete(f"/api/drawers/{drawer}/mailbox").status_code == 204
        # The rest of the file in flight is refused; what came stays (AC-6, EC-11).
        rest = one.send(location, b"x" * MB, offset=MB)
        assert rest.status_code == 404
        assert came in [row.id for row in rows(drawer)]
        assert "unterwegs.bin" not in names(drawer)
        with SessionLocal() as db:
            assert list(db.scalars(select(Upload))) == []
            assert list(db.scalars(select(MailboxGuest))) == []
        assert not list((get_settings().data_dir / "files" / "uploads").glob("*.part"))
        assert one.visit().json()["detail"]["code"] == "guest_gone"
    again = open_box(client, drawer)
    assert again != token
    with Guest(token) as late:
        assert late.visit().status_code == 404
    # What came before is the owner's now: no guest sees or removes it.
    with Guest(again) as fresh:
        assert fresh.opened()["mine"] == []
        assert fresh.remove(came).status_code == 404


def test_trans11_ec19_editors_and_readers_reach_no_mailbox(client: TestClient, box: dict[str, Any]) -> None:
    from .drawer_helpers import share

    drawer = box["drawer"]
    for level in ("edit", "read"):
        person = make_account(f"p{level}")
        share(drawer, person, level)
        with new_client(person) as other:
            for method, body in (("GET", None), ("POST", None), ("PATCH", {"limit": 5}), ("DELETE", None)):
                answer = other.request(method, f"/api/drawers/{drawer}/mailbox", json=body)
                assert answer.status_code in (403, 404), (level, method)
            assert other.get(f"/api/drawers/{drawer}").json()["mailbox_state"] is None
    assert client.get(f"/api/drawers/{drawer}/mailbox").json()["box"]["url"].endswith(box["token"])


# --- The guest --------------------------------------------------------------------------------------------------------


def test_trans11_ac2_ac3_ec14_two_guests_see_only_their_own(client: TestClient, box: dict[str, Any]) -> None:
    drawer, token = box["drawer"], box["token"]
    with Guest(token) as anna, Guest(token) as ben:
        page = anna.opened()
        assert page["name"] == "Urlaub Kroatien" and page["owner"]["name"] == "Tester"
        assert page["free"] == 5 * 1024**3 and page["mine"] == []
        assert set(page) == {"key", "name", "owner", "expires_at", "limit", "free", "largest_file", "mine"}
        ben.opened()
        anna.drop("anna.txt", b"von anna", who="Anna")
        ben.drop("ben.txt", b"von ben!", who="Ben")
        assert [row["name"] for row in anna.page().json()["mine"]] == ["anna.txt"]
        assert [row["name"] for row in ben.page().json()["mine"]] == ["ben.txt"]
        # Never the rest of the drawer, never anybody's name.
        text = anna.page().text
        assert "Vom Besitzer" not in text and "ben" not in text.lower().replace("benutzer", "")
        # Another guest's entry cannot be taken back.
        theirs = next(row.id for row in rows(drawer) if row.name == "ben.txt")
        assert anna.remove(theirs).status_code == 404
        owner_file = next(row.id for row in rows(drawer) if row.name == "Vom Besitzer.txt")
        assert anna.remove(owner_file).status_code == 404
        assert "ben.txt" in names(drawer) and "Vom Besitzer.txt" in names(drawer)


def test_trans11_ac8_ec4_ec20_the_same_browser_after_reload_removes_its_own_another_sees_nothing(
        client: TestClient, box: dict[str, Any]) -> None:
    drawer, token = box["drawer"], box["token"]
    with Guest(token) as first:
        first.opened()
        one = first.drop("eins.txt", b"1")
        two = first.drop("zwei.txt", b"2")
        key = first.key
    with Guest(token, key) as reloaded:
        # The same browser again: its own still there, and still its to remove (EC-4, AC-8).
        assert [row["name"] for row in reloaded.opened()["mine"]] == ["eins.txt", "zwei.txt"]
        assert reloaded.remove(one).status_code == 204
        assert "eins.txt" not in names(drawer)
    with Guest(token) as elsewhere:
        assert elsewhere.opened()["mine"] == []
        assert elsewhere.remove(two).status_code == 404
    # The owner deletes one: gone from the guest's list too (EC-20).
    assert client.post(f"/api/drawers/{drawer}/entries/delete", json={"ids": [two]}).status_code in (200, 204)
    with Guest(token, key) as later:
        assert later.opened()["mine"] == []


def test_trans11_ac14_ec7_ec8_folders_keep_their_shape_at_the_top_with_numbers_and_empty_things(
        client: TestClient, box: dict[str, Any]) -> None:
    drawer, token = box["drawer"], box["token"]
    new_folder(client, drawer, "Fotos")
    put_in(client, drawer, "Foto.jpg", b"alt")
    with Guest(token) as guest:
        guest.opened()
        top = guest.folder("Fotos").json()
        assert top["name"] == "Fotos (2)" and top["parent_id"] is None
        inner = guest.folder("Leer", top["id"]).json()
        guest.drop("Strand.jpg", b"strand", top["id"])
        guest.drop("leer.txt", b"", inner["id"])
        assert guest.drop("foto.jpg", b"neu") != 0
        assert names(drawer) == ["Foto.jpg", "Fotos", "Fotos (2)", "Vom Besitzer.txt", "foto (2).jpg"]
        assert names(drawer, top["id"]) == ["Leer", "Strand.jpg"]
        assert names(drawer, inner["id"]) == ["leer.txt"]
        mine = guest.page().json()["mine"]
        assert [(row["name"], row["kind"], row["files"], row["size"]) for row in mine] == [
            ("Fotos (2)", "folder", 2, 6), ("foto (2).jpg", "file", 1, 3)]
        # Not into the owner's folder, nor into another drawer's.
        owners = next(row.id for row in rows(drawer) if row.name == "Fotos")
        assert guest.folder("x", owners).status_code == 404
        assert guest.start("x.txt", 1, owners).status_code == 404
        # Removing a folder takes what is in it.
        assert guest.remove(top["id"]).status_code == 204
        assert names(drawer) == ["Foto.jpg", "Fotos", "Vom Besitzer.txt", "foto (2).jpg"]


def test_trans11_path_tricks_in_names_stay_names(client: TestClient, box: dict[str, Any]) -> None:
    drawer, token = box["drawer"], box["token"]
    files = get_settings().data_dir / "files"
    before = {path for path in files.parent.rglob("*")}
    with Guest(token) as guest:
        guest.opened()
        # A mark of direction would make a name look like another (TRANS-3 EC-12): refused too.
        for bad in ("../../etc/passwd", "a/b.txt", "/abs.txt", "..", ".", "\u202etxt.exe"):
            assert guest.start(bad, 3).status_code == 422, bad
            assert guest.folder(bad).status_code == 422, bad
        for odd in ("..\\..\\evil.txt", ".hidden"):
            made = guest.drop(odd, b"odd")
            assert made in [row.id for row in rows(drawer)]
    # Nothing landed outside the files folder; names never touch the disk.
    after = {path for path in files.parent.rglob("*")}
    assert all(files in path.parents or path == files for path in after - before)
    assert not (Path("/etc") / "evil.txt").exists()


def test_trans11_ac5_ec5_the_owner_sees_new_files_from_the_guest_by_name(client: TestClient,
                                                                        box: dict[str, Any]) -> None:
    drawer, token = box["drawer"], box["token"]
    with Guest(token) as guest:
        guest.opened()
        guest.drop("a.txt", b"a", who="  Anna  ")
        guest.drop("b.txt", b"b", who="<img src=x onerror=alert(1)>")
        guest.drop("c.txt", b"c", who="   ")
        guest.drop("d.txt", b"d")
    body = client.get(f"/api/drawers/{drawer}").json()
    shown = {row["name"]: (row["via_mailbox"], row["guest_name"], row["added_by"], row["new"])
             for row in body["entries"]}
    assert shown["a.txt"] == (True, "Anna", None, True)
    assert shown["b.txt"] == (True, "<img src=x onerror=alert(1)>", None, True)
    assert shown["c.txt"] == (True, "", None, True)
    assert shown["d.txt"] == (True, "", None, True)
    assert shown["Vom Besitzer.txt"][0] is False
    assert body["new"] == 4
    assert [(row["name"], row.get("mailbox")) for row in body["new_by"]] == [
        ("Anna", True), ("<img src=x onerror=alert(1)>", True), ("", True)]


# --- Limits -----------------------------------------------------------------------------------------------------------


def test_trans11_ac4_ec1_ac13_a_file_past_the_limit_is_refused_smaller_ones_go_room_again_after_deleting(
        client: TestClient, box: dict[str, Any]) -> None:
    drawer, token = box["drawer"], box["token"]
    options(client, drawer, limit=50 * MB)
    with Guest(token) as guest:
        guest.opened()
        guest.drop("gross.bin", b"g" * (40 * MB))
        refused = guest.start("zu-gross.bin", 20 * MB)
        assert refused.status_code == 413
        assert refused.json()["detail"] == {"code": "mailbox_full", "message": "The mailbox is full.",
                                            "limit": 50 * MB, "owner": refused.json()["detail"]["owner"]}
        assert refused.json()["detail"]["owner"]["name"] == "Tester"
        # A smaller one still fits (EC-1).
        guest.drop("klein.bin", b"k" * (10 * MB))
        assert guest.page().json()["free"] == 0
        assert guest.start("noch.txt", 1).status_code == 413
        # The owner deletes something: it takes files again (AC-13).
        big = next(row.id for row in rows(drawer) if row.name == "gross.bin")
        assert client.post(f"/api/drawers/{drawer}/entries/delete", json={"ids": [big]}).status_code in (200, 204)
        assert guest.page().json()["free"] == 40 * MB
        assert guest.start("noch.txt", 1).status_code == 201


def test_trans11_ec14_two_guests_at_the_same_moment_never_pass_the_limit_together(client: TestClient,
                                                                                  box: dict[str, Any]) -> None:
    drawer, token = box["drawer"], box["token"]
    options(client, drawer, limit=10 * MB)
    guests_ = [Guest(token) for _ in range(8)]
    for one in guests_:
        one.opened()
    answers: list[int] = []
    barrier = threading.Barrier(len(guests_))

    def go(one: Guest) -> None:
        barrier.wait()
        answers.append(one.start("teil.bin", 3 * MB).status_code)

    threads = [threading.Thread(target=go, args=(one,)) for one in guests_]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(answers) == [201, 201, 201, 413, 413, 413, 413, 413]
    with SessionLocal() as db:
        found = db.scalar(select(Mailbox))
        assert found is not None and mailboxes.used(db, found) == 9 * MB
    for one in guests_:
        one.http.close()


def test_trans11_ac10_ac11_ec9_room_of_the_owner_and_the_largest_file(client: TestClient,
                                                                     box: dict[str, Any]) -> None:
    drawer, token = box["drawer"], box["token"]
    with SessionLocal() as db:
        settings_service.save(db, {"largest_file_gb": 1, "room_per_account_gb": 1})
    with Guest(token) as guest:
        guest.opened()
        too_large = guest.start("riesig.bin", 2 * 1024**3)
        assert too_large.status_code == 413
        assert too_large.json()["detail"]["code"] == "file_too_large"
        assert too_large.json()["detail"]["maximum"] == 1024**3
        guest.drop("zaehlt.bin", b"z" * MB)
        # It counts in the owner's room (AC-10).
        room = client.get("/api/me/room").json()
        assert room["used"] >= MB
        # The owner's room nearly full: the guest hears only "full", never the owner's room (EC-9).
        with SessionLocal() as db:
            settings_service.save(db, {"room_per_account_gb": 1})
        put_in(client, drawer, "platz.bin", b"p" * 10)
        refused = guest.start("passt-nicht.bin", 1024**3 - MB)
        assert refused.status_code == 413
        detail = refused.json()["detail"]
        assert detail["code"] == "mailbox_full" and "room" not in json.dumps(detail)


# --- Mail -------------------------------------------------------------------------------------------------------------


def _mail_on() -> None:
    with SessionLocal() as db:
        settings_service.save(db, {"smtp_host": "smtp.example.com", "smtp_from": "trans@example.com",
                                   "public_url": "https://trans.example.com"})
        for account in db.scalars(select(Account)):
            account.language = "de"
        db.commit()


def _letters(kind: str) -> list[dict[str, Any]]:
    with SessionLocal() as db:
        found = [json.loads(row.letter) for row in db.scalars(select(MailOutbox).order_by(MailOutbox.id))]
    return [row for row in found if row["kind"] == kind]


def _later(minutes: float) -> None:
    clock.shift(timedelta(minutes=minutes))
    with SessionLocal() as db:
        mailboxes.send_due(db)


def test_trans11_ac9_ac4_ten_drops_in_five_minutes_make_one_mail_with_what_did_not_fit(
        client: TestClient, box: dict[str, Any]) -> None:
    _mail_on()
    drawer, token = box["drawer"], box["token"]
    options(client, drawer, limit=10)
    with Guest(token) as guest:
        guest.opened()
        for number in range(10):
            guest.drop(f"{number}.txt", b"1", who="Anna")
            clock.shift(timedelta(seconds=30))
        assert guest.start("zu-viel.txt", 5, who="Anna").status_code == 413
    _later(5)
    assert _letters("mailbox") == []
    _later(11)
    letters = _letters("mailbox")
    assert len(letters) == 1
    letter = letters[0]
    assert letter["subject"] == "10 Dateien im Briefkasten von „Urlaub Kroatien“"
    assert "0.txt · 1 B · von Anna" in letter["text"]
    assert "zu-viel.txt · 5 B · von Anna · passt nicht mehr hinein" in letter["text"]
    assert "Der Briefkasten ist voll." in letter["text"]
    # The owner gets no mail "Neue Dateien" for the same files.
    from app.services import news

    with SessionLocal() as db:
        news.send_due(db, utcnow() + timedelta(hours=1))
    assert _letters("news") == []
    _later(30)
    assert len(_letters("mailbox")) == 1


def test_trans11_ac9_the_switch_off_sends_no_mail(client: TestClient, box: dict[str, Any]) -> None:
    _mail_on()
    assert client.put("/api/me/notices", json={"mailbox": False}).status_code == 200
    with Guest(box["token"]) as guest:
        guest.opened()
        guest.drop("a.txt", b"a")
    _later(16)
    assert _letters("mailbox") == []
    # "Neu" stays in the app.
    assert client.get(f"/api/drawers/{box['drawer']}").json()["new"] == 1


# --- Passwords, ends, walls -------------------------------------------------------------------------------------------


def test_trans11_ec3_a_hundred_wrong_passwords_are_braked(client: TestClient, box: dict[str, Any]) -> None:
    options(client, box["drawer"], password="richtig-123")
    braked = 0
    with Guest(box["token"]) as guest:
        for number in range(100):
            answer = guest.visit(f"falsch-{number}")
            assert answer.status_code in (401, 429)
            braked += answer.status_code == 429
        assert braked >= 90
        assert guest.page().status_code == 403
        assert guest.start("x.txt", 1).status_code == 403


def test_trans11_ec2_ec12_expired_closed_unknown_and_deleted_say_only_that(client: TestClient,
                                                                          box: dict[str, Any]) -> None:
    drawer, token = box["drawer"], box["token"]
    with Guest(token) as guest:
        guest.opened()
        clock.shift(timedelta(days=8))
        early = guest.visit()
        assert early.status_code == 410 and early.json()["detail"]["code"] == "guest_expired"
        with SessionLocal() as db:
            assert expiry.sweep_expired(db) == 1
        late = guest.visit()
        assert late.status_code == 410 and "Urlaub" not in late.text
    clock.reset()
    for made_up in ("x" * 32, "a", "A" * 200):
        with Guest(made_up) as nobody:
            answer = nobody.visit()
            assert answer.status_code == 404 and answer.json()["detail"]["code"] == "guest_gone"
    other = make_drawer(client, "Zweite")["id"]
    second = open_box(client, other)
    assert client.delete(f"/api/drawers/{other}").status_code == 204
    with Guest(second) as guest:
        assert guest.visit().json()["detail"]["code"] == "guest_gone"
    del drawer


def test_trans11_ec21_ec22_ac12_the_operators_switch_and_the_owner_blocked_or_deleted(client: TestClient,
                                                                                     operator: Account) -> None:
    owner = make_account("lea")
    with new_client(owner) as lea:
        mine = make_drawer(lea, "Leas Sachen")["id"]
        token = open_box(lea, mine)
    with SessionLocal() as db:
        settings_service.save(db, {"guest_links": False})
    with Guest(token) as guest:
        assert guest.visit().json()["detail"]["code"] == "guest_gone"
    with SessionLocal() as db:
        settings_service.save(db, {"guest_links": True})
        row = db.get(Account, owner.id)
        assert row is not None
        row.blocked_at = utcnow()
        db.commit()
    with Guest(token) as guest:
        # Back on, and the owner blocked: it takes files as before.
        guest.opened()
        guest.drop("weiter.txt", b"ok")
    assert client.request("DELETE", f"/api/accounts/{owner.id}",
                          json={"current_password": PASSWORD}).status_code in (200, 204)
    with Guest(token) as guest:
        gone = guest.visit()
        assert gone.status_code == 404 and "Leas" not in gone.text


def test_trans11_walls_the_drawer_api_and_the_owners_uploads_stay_closed(client: TestClient,
                                                                        box: dict[str, Any]) -> None:
    drawer, token = box["drawer"], box["token"]
    with Guest(token) as guest:
        guest.opened()
        started = guest.start("halb.bin", 10)
        location = started.headers["Location"]
        upload_id = location.rsplit("/", 1)[1]
        for path in (f"/api/drawers/{drawer}", "/api/drawers", f"/api/drawers/{drawer}/mailbox"):
            assert guest.http.get(path, headers=guest.headers()).status_code == 401, path
        assert guest.http.patch(f"/api/uploads/{upload_id}", content=b"x", headers={
            **TUS, "Upload-Offset": "0", "Content-Type": "application/offset+octet-stream"}).status_code == 401
        # Without the browser's key nothing goes.
        assert guest.http.get(f"/api/b/{token}").status_code == 403
        assert guest.http.patch(location, content=b"x", headers={
            **TUS, "Upload-Offset": "0", "Content-Type": "application/offset+octet-stream"}).status_code == 403
    # Nor does the owner's own session reach the guest's upload through the account's routes.
    assert client.head(f"/api/uploads/{upload_id}", headers=TUS).status_code == 404
    with Guest(token) as other:
        other.opened()
        assert other.send(location, b"x").status_code == 404


def test_trans11_ec16_the_address_for_guests_takes_files(client: TestClient, box: dict[str, Any]) -> None:
    token = box["token"]
    with TestClient(app, base_url=GUEST_URL, headers={**TAB, **BROWSER}) as outside:
        key = outside.post(f"/api/b/{token}/visit", json={"key": ""}).json()["key"]
        started = outside.post(f"/api/b/{token}/uploads", headers={
            **TUS, "X-Nextrans-Guest": key, "Upload-Length": "3", "Upload-Metadata": metadata(name="a.txt")})
        assert started.status_code == 201
        location = started.headers["Location"]
        assert outside.head(location, headers={**TUS, "X-Nextrans-Guest": key}).status_code == 200
        done = outside.patch(location, content=b"abc", headers={
            **TUS, "X-Nextrans-Guest": key, "Upload-Offset": "0", "Content-Type": "application/offset+octet-stream"})
        assert done.status_code == 204
        entry = int(done.headers["Nextrans-Entry"])
        assert outside.delete(f"/api/b/{token}/entries/{entry}", headers={"X-Nextrans-Guest": key}).status_code == 204
        assert outside.get(f"/api/drawers/{box['drawer']}").status_code == 404


def test_trans11_ec8_a_guest_makes_at_most_200_folders_without_a_file_also_as_a_chain(
        client: TestClient, box: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mailboxes, "EMPTY_FOLDERS_MAX", 3)
    with Guest(box["token"]) as guest:
        guest.opened()
        top = guest.folder("Urlaub").json()["id"]
        # A chain of folders in folders counts folder by folder.
        inner = guest.folder("Tag 1", top).json()["id"]
        guest.folder("Abend", inner)
        refused = guest.folder("Noch einer")
        assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "mailbox_folders")
        assert refused.json()["detail"]["maximum"] == 3
        # A file in one frees it.
        guest.drop("foto.jpg", b"jpeg", folder=inner)
        assert guest.folder("Noch einer").status_code == 201
        # Another guest has its own count.
        with Guest(box["token"]) as other:
            other.opened()
            assert other.folder("Meins").status_code == 201


def test_trans11_ec1_an_announced_length_without_bytes_gives_the_room_back_after_half_an_hour(
        client: TestClient, box: dict[str, Any]) -> None:
    options(client, box["drawer"], limit=10)
    with Guest(box["token"]) as guest:
        guest.opened()
        started = guest.start("gross.bin", 10)
        assert started.status_code == 201
        upload_id = started.headers["Location"].rsplit("/", 1)[1]
        assert guest.start("noch.bin", 1).json()["detail"]["code"] == "mailbox_full"
        clock.shift(uploads.GUEST_QUIET_FOR - timedelta(minutes=1))
        uploads.sweep()
        assert guest.start("noch.bin", 1).json()["detail"]["code"] == "mailbox_full"
        # Half an hour without a byte: the room is free, the upload gone (an account's stays a day).
        clock.shift(timedelta(minutes=2))
        _old(upload_id)
        uploads.sweep()
        assert guest.start("noch.bin", 1).status_code == 201
        assert guest.send(started.headers["Location"], b"x" * 10).status_code == 404


def _old(upload_id: str) -> None:
    """The part file as old as the app's clock says: nothing was written since it was made."""
    moment = (utcnow() - timedelta(minutes=31)).timestamp()
    os.utime(uploads.part_of(upload_id), (moment, moment))
