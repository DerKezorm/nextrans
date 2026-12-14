"""TRANS-14, a drawer that stays while its contents run out, on the server's side, with the server's clock moved instead
of waiting: making one and its days (AC-2, AC-14, EC-18), each file going to the minute with its folders (AC-3, AC-4,
AC-5, EC-2, EC-11, EC-12, EC-13), what stays untouched (EC-3, EC-4, EC-5, EC-6), the sidebar's order and the room (AC-7,
AC-8, AC-20, EC-1, EC-21), switching both ways with the question (AC-9 to AC-13, EC-7), the time of its link and mailbox
(AC-15 to AC-19, EC-17, EC-22, EC-23), the owner only (EC-9, EC-10), no notice (AC-21), a restore (EC-16) and a database
of the version before. The page's side is ``frontend/src/trans14.test.tsx``."""

from __future__ import annotations

import io
import json
import shutil
import sqlite3
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update

from app import clock, guest_host
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.models import Account, AuthSession, utcnow
from app.models_accounts import MailOutbox
from app.models_drawers import Drawer, DrawerLink, Entry, LapsedGuestToken, Mailbox, Pickup, Unseen
from app.services import backup_hooks, blobs, content, expiry, settings_service
from app.vendor.nexkonten.brake import BRAKE
from app.vendor.nexsicherung import tools

from .conftest import TAB, make_account, new_client
from .drawer_helpers import TUS, later, make_drawer, metadata, new_folder, put_in, send, share, start_upload

GUEST_URL = "https://abholen.example.com"
BERLIN = ZoneInfo("Europe/Berlin")
BROWSER = {"user-agent": "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"}


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    BRAKE.forget()
    guest_host.forget()
    with SessionLocal() as db:
        settings_service.save(db, {"guest_url": GUEST_URL})
    yield
    BRAKE.forget()
    guest_host.forget()


def _to(moment: datetime) -> None:
    """The server's clock at ``moment``; the sign-ins move along (the module dates them by the real time)."""
    clock.shift(moment - utcnow())
    with SessionLocal() as db:
        db.execute(update(AuthSession).values(expires_at=utcnow() + timedelta(days=30)))
        db.commit()


def _berlin(year: int, month: int, day: int, hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=BERLIN).astimezone(UTC)


def _stays(client: TestClient, name: str = "Fotos Familie", days: object = 7) -> dict[str, Any]:
    answer = client.post("/api/drawers", json={"name": name, "content_days": days})
    assert answer.status_code == 201, answer.text
    return answer.json()


def _expiry(client: TestClient, drawer_id: int, **body: Any) -> Any:
    return client.post(f"/api/drawers/{drawer_id}/expiry", json=body)


def _ids(client: TestClient, drawer_id: int) -> set[int]:
    answer = client.get(f"/api/drawers/{drawer_id}")
    assert answer.status_code == 200, answer.text
    return {row["id"] for row in answer.json()["entries"]}


def _blob(entry_id: int) -> str:
    with SessionLocal() as db:
        return db.get(Entry, entry_id).blob


def _round() -> int:
    with SessionLocal() as db:
        return content.sweep(db)


def _guest() -> TestClient:
    return TestClient(app, base_url="http://testserver", headers={**TAB, **BROWSER})


def _token(url: str) -> str:
    return url.rsplit("/", 1)[1]


def _link(client: TestClient, drawer_id: int) -> dict[str, Any]:
    answer = client.post(f"/api/drawers/{drawer_id}/guest-link")
    assert answer.status_code == 200, answer.text
    return answer.json()["link"]


def _box(client: TestClient, drawer_id: int) -> dict[str, Any]:
    answer = client.post(f"/api/drawers/{drawer_id}/mailbox")
    assert answer.status_code == 200, answer.text
    return answer.json()["box"]


def _until(row: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(row["until"])


@pytest.fixture
def berlin(client: TestClient, operator: Account) -> TestClient:
    """The owner's browser speaks Berlin time; the clock stands on a Thursday afternoon in December."""
    assert client.put("/api/me/zone", json={"zone": "Europe/Berlin"}).status_code == 204
    _to(_berlin(2026, 12, 10, 14, 37, 30))
    return client


# --- Making one -------------------------------------------------------------------------------------------------------


def test_trans14_ac2_a_drawer_that_stays_has_no_expiry_and_its_days(client: TestClient, operator: Account) -> None:
    made = _stays(client, days=7)
    assert (made["expires_at"], made["content_days"], made["notice_at"]) == (None, 7, None)
    seen = client.get(f"/api/drawers/{made['id']}").json()
    assert (seen["expires_at"], seen["content_days"]) == (None, 7)
    # A drawer that runs out has no days.
    plain = make_drawer(client, "Kurz", days=3)
    assert plain["content_days"] is None and plain["expires_at"] is not None


@pytest.mark.parametrize("days", [0, -3, 91, 1.5, "7", "abc", "<script>alert(1)</script>", True, None, [7]])
def test_trans14_ac14_ec18_days_that_are_no_whole_number_up_to_the_longest_are_refused(
        client: TestClient, operator: Account, days: object) -> None:
    answer = client.post("/api/drawers", json={"name": "Falsch", "content_days": days})
    assert answer.status_code == 422, answer.text
    if days is not None:
        assert answer.json()["detail"]["code"] == "content_days_invalid"
        assert answer.json()["detail"]["days"] == 90
    drawer = _stays(client, "Bleibt", 7)
    if days is not None:
        changed = _expiry(client, drawer["id"], content_days=days)
        assert (changed.status_code, changed.json()["detail"]["code"]) == (422, "content_days_invalid")
    with SessionLocal() as db:
        assert db.scalar(select(Drawer.content_days).where(Drawer.id == drawer["id"])) == 7


def test_trans14_ac14_the_longest_duration_is_the_limit_and_90_days_are_allowed(client: TestClient,
                                                                                 operator: Account) -> None:
    assert _stays(client, "Lang", 90)["content_days"] == 90
    assert client.put("/api/server/limits", json={"longest_days": "14"}).status_code == 200
    answer = client.post("/api/drawers", json={"name": "Zu lang", "content_days": 15})
    assert (answer.status_code, answer.json()["detail"]["days"]) == (422, 14)


# --- Each file its own time -------------------------------------------------------------------------------------------


def test_trans14_ac3_ac4_ec12_a_file_goes_in_the_minute_it_came_days_later_for_everybody(
        berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = _stays(client, days=7)["id"]
    anna = make_account("anna")
    share(drawer, anna, "read")
    first = put_in(client, drawer, "Hafen.jpg", b"h" * 100)
    blob = _blob(first)
    _to(_berlin(2026, 12, 12, 9, 0))
    second = put_in(client, drawer, "Plan.pdf", b"p" * 50)
    # A minute before: still there, for the owner and for Anna.
    _to(_berlin(2026, 12, 17, 14, 36, 30))
    assert _ids(client, drawer) == {first, second}
    with new_client(anna) as other:
        assert {row["id"] for row in other.get(f"/api/drawers/{drawer}").json()["entries"]} == {first, second}
        # In the minute it came, seven days later: gone for everybody, its room free at once.
        _to(_berlin(2026, 12, 17, 14, 37, 5))
        assert {row["id"] for row in other.get(f"/api/drawers/{drawer}").json()["entries"]} == {second}
        assert other.get(f"/api/downloads/entries/{first}").status_code == 404
    assert _ids(client, drawer) == {second}
    assert client.get(f"/api/previews/entries/{first}").status_code == 404
    with zipfile.ZipFile(io.BytesIO(client.get(f"/api/downloads/drawers/{drawer}/zip").content)) as archive:
        assert archive.namelist() == ["Plan.pdf"]
    room = client.get("/api/me/room").json()
    assert room["used"] == 50
    assert not blobs.path_of(blob).exists()
    # The drawer stays.
    assert client.get(f"/api/drawers/{drawer}").json()["name"] == "Fotos Familie"


def test_trans14_ac5_ec2_a_folder_goes_once_empty_and_as_old_and_its_parents_with_it(
        berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = _stays(client, days=7)["id"]
    new_folder(client, drawer, "Leer")
    outer = new_folder(client, drawer, "Außen")["id"]
    inner = new_folder(client, drawer, "Innen", outer)["id"]
    _to(_berlin(2026, 12, 12, 10, 0))
    late = put_in(client, drawer, "spät.txt", b"s", inner)
    _to(_berlin(2026, 12, 13, 10, 0))
    young = new_folder(client, drawer, "Jung")["id"]
    # Seven days on: the empty old folder goes; the folders holding a younger file stay, as does the young empty one.
    _to(_berlin(2026, 12, 17, 14, 38))
    assert _ids(client, drawer) == {outer, inner, late, young}
    # Once the file went, its folders go in the same minute; the young empty one waits for its own time.
    _to(_berlin(2026, 12, 19, 10, 0, 5))
    assert _ids(client, drawer) == {young}
    _to(_berlin(2026, 12, 20, 10, 0, 5))
    assert _ids(client, drawer) == set()


def test_trans14_ec11_summer_time_keeps_the_hour_on_the_owners_clock(client: TestClient, operator: Account) -> None:
    assert client.put("/api/me/zone", json={"zone": "Europe/Berlin"}).status_code == 204
    for came, goes in ((_berlin(2027, 3, 25, 14, 37, 20), _berlin(2027, 4, 1, 14, 37, 5)),
                       (_berlin(2027, 10, 28, 14, 37, 20), _berlin(2027, 11, 4, 14, 37, 5))):
        _to(came)
        drawer = _stays(client, f"Umstellung {came.month}", 7)["id"]
        entry = put_in(client, drawer, "a.txt", b"a")
        _to(goes - timedelta(minutes=1))
        assert _ids(client, drawer) == {entry}
        _to(goes)
        assert _ids(client, drawer) == set()


def test_trans14_ec13_the_round_catches_up_after_a_pause_and_meanwhile_nobody_reaches_the_files(
        berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = _stays(client, days=1)["id"]
    entry = put_in(client, drawer, "a.txt", b"a" * 10)
    blob = _blob(entry)
    _to(_berlin(2026, 12, 14, 8, 0))
    # Before the round ran, the way in already hides it (and does the round's work for this drawer).
    assert client.get(f"/api/downloads/entries/{entry}").status_code == 404
    assert _ids(client, drawer) == set()
    other = _stays(client, "Zweite", 1)["id"]
    second = put_in(client, other, "b.txt", b"b")
    _to(_berlin(2026, 12, 16, 8, 0))
    assert _round() == 1
    with SessionLocal() as db:
        assert db.get(Entry, second) is None
    assert not blobs.path_of(blob).exists()


def test_trans14_ec3_a_file_on_its_way_counts_from_when_it_arrived_and_its_folder_stays(
        berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = make_drawer(client, "Wird Dauer", days=30)["id"]
    folder = new_folder(client, drawer, "Ziel")["id"]
    started = start_upload(client, drawer, "groß.bin", 20, folder)
    location = started.headers["Location"]
    assert send(client, location, b"x" * 10).status_code == 204
    # Switched while the file is on its way: the kind when it arrives counts.
    assert _expiry(client, drawer, content_days=7).status_code == 200
    _to(_berlin(2026, 12, 18, 15, 0))
    # Eight days later the folder is older than the time, but a file is on its way into it.
    assert _ids(client, drawer) == {folder}
    done = send(client, location, b"y" * 10, offset=10)
    assert done.status_code == 204, done.text
    entry = int(done.headers["Nextrans-Entry"])
    _to(_berlin(2026, 12, 25, 14, 59, 5))
    assert _ids(client, drawer) == {folder, entry}
    _to(_berlin(2026, 12, 25, 15, 0, 5))
    assert _ids(client, drawer) == set()


def test_trans14_ec4_moving_and_renaming_keep_the_time_and_the_same_file_again_is_a_new_one(
        berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = _stays(client, days=7)["id"]
    entry = put_in(client, drawer, "a.txt", b"a")
    _to(_berlin(2026, 12, 13, 9, 0))
    folder = new_folder(client, drawer, "Neu")["id"]
    assert client.patch(f"/api/drawers/{drawer}/entries/{entry}", json={"name": "b.txt"}).status_code == 200
    assert client.post(f"/api/drawers/{drawer}/entries/move", json={"ids": [entry], "target_id": folder}).status_code == 200
    again = put_in(client, drawer, "b.txt", b"a", folder)
    names = {row["id"]: row["name"] for row in client.get(f"/api/drawers/{drawer}").json()["entries"]}
    assert names[again] == "b (2).txt"
    _to(_berlin(2026, 12, 17, 14, 38))
    assert _ids(client, drawer) == {folder, again}


def test_trans14_ec5_a_download_in_progress_runs_to_its_end_and_ec6_a_late_action_is_refused(
        berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = _stays(client, days=1)["id"]
    entry = put_in(client, drawer, "a.txt", b"a" * 10)
    blob = _blob(entry)
    blobs.hold([blob])
    try:
        _to(_berlin(2026, 12, 11, 14, 38))
        # Renaming or moving in the minute it goes: going wins, the action is refused as for a deleted file.
        renamed = client.patch(f"/api/drawers/{drawer}/entries/{entry}", json={"name": "c.txt"})
        assert renamed.status_code == 404
        moved = client.post(f"/api/drawers/{drawer}/entries/move", json={"ids": [entry], "target_id": None})
        assert moved.status_code == 404, moved.text
        # Deleting what is gone already does nothing, as after a second click.
        assert client.post(f"/api/drawers/{drawer}/entries/delete", json={"ids": [entry]}).json() == {"deleted": 0}
        # The running download still has its file; a new one does not.
        assert blobs.path_of(blob).exists()
        assert client.get(f"/api/downloads/entries/{entry}").status_code == 404
    finally:
        blobs.release([blob])
    assert not blobs.path_of(blob).exists()


# --- The sidebar and the room -----------------------------------------------------------------------------------------


def test_trans14_ac7_drawers_that_stay_come_first_by_name_then_the_others_by_expiry(
        client: TestClient, operator: Account) -> None:
    make_drawer(client, "Später", days=20)
    _stays(client, "beta", 7)
    make_drawer(client, "Bald", days=2)
    _stays(client, "Alpha", 30)
    make_drawer(client, "Mitte", days=10)
    own = client.get("/api/drawers").json()["own"]
    assert [row["name"] for row in own] == ["Alpha", "beta", "Bald", "Mitte", "Später"]
    assert [row["expires_at"] is None for row in own] == [True, True, False, False, False]
    assert [row["content_days"] for row in own[:2]] == [30, 7]
    anna = make_account("anna")
    with new_client(anna) as other:
        _stays(other, "zeta", 7)
        _stays(other, "Eta", 7)
        made = make_drawer(other, "Kurz", days=1)
        for row in other.get("/api/drawers").json()["own"]:
            share(row["id"], operator, "read")
        assert made["content_days"] is None
    shared = client.get("/api/drawers").json()["shared"]
    assert [row["name"] for row in shared] == ["Eta", "zeta", "Kurz"]


def test_trans14_ac8_ac20_ec1_the_room_counts_it_and_an_empty_one_stays(berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = _stays(client, "Fotos Familie", 7)["id"]
    put_in(client, drawer, "a.bin", b"a" * 300)
    room = client.get("/api/me/room").json()
    assert room["used"] == 300
    assert room["drawers"] == [{"id": drawer, "name": "Fotos Familie", "expires_at": None, "content_days": 7,
                                "bytes": 300}]
    _to(_berlin(2026, 12, 17, 14, 38))
    room = client.get("/api/me/room").json()
    assert room["used"] == 0 and room["drawers"][0]["bytes"] == 0
    assert client.get(f"/api/drawers/{drawer}").json()["entries"] == []
    assert [row["name"] for row in client.get("/api/drawers").json()["own"]] == ["Fotos Familie"]
    # The owner deletes it like any other.
    assert client.delete(f"/api/drawers/{drawer}").status_code == 204


def test_trans14_ec21_a_new_file_that_goes_no_longer_counts_and_its_pickups_go_with_it(
        berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = _stays(client, days=1)["id"]
    anna, ben = make_account("anna"), make_account("ben")
    share(drawer, anna, "read")
    share(drawer, ben, "edit")
    picked = put_in(client, drawer, "a.txt", b"a" * 10)
    put_in(client, drawer, "b.txt", b"b" * 10)
    with new_client(ben) as other:
        assert other.get(f"/api/downloads/entries/{picked}").status_code == 200
    with new_client(anna) as other:
        assert other.get("/api/drawers").json()["shared"][0]["new"] == 2
        _to(_berlin(2026, 12, 11, 14, 38))
        assert other.get("/api/drawers").json()["shared"][0]["new"] == 0
    with SessionLocal() as db:
        assert db.scalars(select(Pickup).where(Pickup.entry_id == picked)).all() == []
        assert db.scalars(select(Unseen)).all() == []


# --- Switching --------------------------------------------------------------------------------------------------------


def test_trans14_ac11_ac13_ec7_from_running_out_to_staying_asks_with_the_number_first(
        berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = make_drawer(client, "Projekt", days=30)["id"]
    old = put_in(client, drawer, "alt.txt", b"o" * 10)
    _to(_berlin(2026, 12, 20, 10, 0))
    second = put_in(client, drawer, "zwei.txt", b"z")
    third = put_in(client, drawer, "drei.txt", b"d")
    asked = _expiry(client, drawer, content_days=7)
    assert asked.status_code == 409
    assert {key: asked.json()["detail"][key] for key in ("code", "count", "days")} == {
        "code": "content_would_vanish", "count": 1, "days": 7}
    # Nothing changed while the question stands.
    assert _ids(client, drawer) == {old, second, third}
    assert client.get(f"/api/drawers/{drawer}").json()["content_days"] is None
    # The number rose meanwhile (another file old enough): the question comes again with the new one.
    with SessionLocal() as db:
        db.execute(update(Entry).where(Entry.id == second).values(created_at=utcnow() - timedelta(days=8)))
        db.commit()
    again = _expiry(client, drawer, content_days=7, confirm=1)
    assert (again.status_code, again.json()["detail"]["count"]) == (409, 2)
    done = _expiry(client, drawer, content_days=7, confirm=2)
    assert done.status_code == 200, done.text
    assert (done.json()["expires_at"], done.json()["content_days"], done.json()["notice_at"]) == (None, 7, None)
    assert _ids(client, drawer) == {third}


def test_trans14_ac13_nothing_to_go_no_question(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client, "Frisch", days=3)["id"]
    put_in(client, drawer, "a.txt", b"a")
    answer = _expiry(client, drawer, content_days=1)
    assert answer.status_code == 200, answer.text
    assert answer.json()["content_days"] == 1


def test_trans14_ac11_ac21_switched_the_band_and_an_unsent_mail_fall_away(client: TestClient,
                                                                          operator: Account) -> None:
    with SessionLocal() as db:
        settings_service.save(db, {"smtp_host": "smtp.example.com", "smtp_from": "trans@example.com",
                                   "public_url": "https://trans.example.com"})
    drawer = make_drawer(client, "Morgen", days=1.5)["id"]
    clock.shift(timedelta(hours=13))
    assert client.get(f"/api/drawers/{drawer}").json()["notice_at"] is not None
    assert _expiry(client, drawer, content_days=7).status_code == 200
    seen = client.get(f"/api/drawers/{drawer}").json()
    assert (seen["notice_at"], seen["expires_at"]) == (None, None)
    clock.shift(timedelta(days=3))
    with SessionLocal() as db:
        assert expiry.send_notices(db) == 0
        assert expiry.sweep_expired(db) == 0
        assert db.scalars(select(MailOutbox)).all() == []
    assert client.get(f"/api/drawers/{drawer}").status_code == 200


def test_trans14_ac10_other_days_hold_at_once_longer_and_shorter(berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = _stays(client, days=30)["id"]
    old = put_in(client, drawer, "alt.txt", b"a")
    _to(_berlin(2026, 12, 20, 10, 0))
    young = put_in(client, drawer, "neu.txt", b"n")
    asked = _expiry(client, drawer, content_days=7)
    assert (asked.status_code, asked.json()["detail"]["count"]) == (409, 1)
    assert _expiry(client, drawer, content_days=7, confirm=1).status_code == 200
    assert _ids(client, drawer) == {young}
    # Longer: no question, the file keeps its arrival.
    assert _expiry(client, drawer, content_days=30).json()["content_days"] == 30
    _to(_berlin(2027, 1, 19, 9, 59, 5))
    assert _ids(client, drawer) == {young}
    _to(_berlin(2027, 1, 19, 10, 0, 5))
    assert _ids(client, drawer) == set()
    assert old not in _ids(client, drawer)


def test_trans14_ac12_from_staying_to_running_out_every_file_stays_until_then(berlin: TestClient,
                                                                              operator: Account) -> None:
    client = berlin
    drawer = _stays(client, days=7)["id"]
    entry = put_in(client, drawer, "a.txt", b"a")
    _to(_berlin(2026, 12, 16, 12, 0))
    moment = (utcnow() + timedelta(days=5)).replace(second=0, microsecond=0)
    answer = _expiry(client, drawer, expires_at=moment.isoformat())
    assert answer.status_code == 200, answer.text
    assert (answer.json()["content_days"], datetime.fromisoformat(answer.json()["expires_at"])) == (None, moment)
    # Its old file stays past the seven days, until the drawer runs out (TRANS-6 from then on).
    _to(_berlin(2026, 12, 19, 12, 0))
    assert _ids(client, drawer) == {entry}
    _to(moment + timedelta(minutes=1))
    assert client.get(f"/api/drawers/{drawer}").status_code == 410


def test_trans14_ac9_ec8_the_same_values_twice_change_nothing_more(client: TestClient, operator: Account) -> None:
    drawer = _stays(client, days=7)["id"]
    for _ in range(2):
        assert _expiry(client, drawer, content_days=30).json()["content_days"] == 30
    with SessionLocal() as db:
        assert db.get(Drawer, drawer).content_days == 30
    # "Verlängern" of TRANS-6 on a drawer that stays makes it run out, as the dialog does.
    extended = client.post(f"/api/drawers/{drawer}/extend", json={"expires_at": later(3)})
    assert extended.status_code == 200 and extended.json()["content_days"] is None
    assert _expiry(client, drawer).status_code == 422


def test_trans14_ec9_only_the_owner_switches_or_extends(client: TestClient, operator: Account) -> None:
    drawer = _stays(client, days=7)["id"]
    _link(client, drawer)
    _box(client, drawer)
    for level in ("edit", "read"):
        someone = make_account(f"gast-{level}")
        share(drawer, someone, level)
        with new_client(someone) as other:
            seen = other.get(f"/api/drawers/{drawer}").json()
            assert seen["content_days"] == 7
            assert _expiry(other, drawer, content_days=1).status_code == 403
            assert _expiry(other, drawer, expires_at=later(3)).status_code == 403
            assert other.post(f"/api/drawers/{drawer}/guest-link/extend", json={"days": 1}).status_code in (403, 404)
            assert other.post(f"/api/drawers/{drawer}/mailbox/extend", json={"days": 1}).status_code in (403, 404)
    with SessionLocal() as db:
        assert db.get(Drawer, drawer).content_days == 7


def test_trans14_ec10_a_blocked_owner_the_files_go_on_and_a_deleted_one_takes_the_drawer(
        berlin: TestClient, operator: Account) -> None:
    owner = make_account("eigner")
    with new_client(owner) as client:
        assert client.put("/api/me/zone", json={"zone": "Europe/Berlin"}).status_code == 204
        drawer = _stays(client, days=1)["id"]
        entry = put_in(client, drawer, "a.txt", b"a")
        token = _token(_link(client, drawer)["url"])
    with SessionLocal() as db:
        db.get(Account, owner.id).blocked = True
        db.commit()
    _to(_berlin(2026, 12, 11, 14, 38))
    assert _round() == 1
    with SessionLocal() as db:
        assert db.get(Entry, entry) is None and db.get(Drawer, drawer) is not None
    with _guest() as browser:
        assert browser.post(f"/api/g/{token}/visit", json={"key": ""}).status_code == 200


# --- The link and the mailbox -----------------------------------------------------------------------------------------


def test_trans14_ac15_ac17_ac18_the_link_holds_30_days_extends_and_then_says_expired(
        berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = _stays(client, days=7)["id"]
    link = _link(client, drawer)
    token = _token(link["url"])
    assert _until(link) == _berlin(2027, 1, 9, 14, 37)
    with _guest() as browser:
        page = browser.post(f"/api/g/{token}/visit", json={"key": ""}).json()
        # "Abholbar bis" names the link's time, never the contents'.
        assert datetime.fromisoformat(page["expires_at"]) == _berlin(2027, 1, 9, 14, 37)
        assert "content_days" not in page
    # Extended with 7 days: shorter than before, from now.
    _to(_berlin(2026, 12, 12, 8, 0, 20))
    answer = client.post(f"/api/drawers/{drawer}/guest-link/extend", json={"days": 7})
    assert answer.status_code == 200, answer.text
    assert _until(answer.json()["link"]) == _berlin(2026, 12, 19, 8, 0)
    for wrong in (0, 91, "7", 1.5, "<b>", None):
        refused = client.post(f"/api/drawers/{drawer}/guest-link/extend", json={"days": wrong})
        assert refused.status_code == 422, wrong
    _to(_berlin(2026, 12, 19, 7, 59, 30))
    with _guest() as browser:
        assert browser.post(f"/api/g/{token}/visit", json={"key": ""}).status_code == 200
    # In the minute: gone like a revoked link, its address says "abgelaufen" without a name.
    _to(_berlin(2026, 12, 19, 8, 0, 5))
    with _guest() as browser:
        gone = browser.post(f"/api/g/{token}/visit", json={"key": ""})
        assert (gone.status_code, gone.json()["detail"]["code"]) == (410, "guest_expired")
        assert "Fotos" not in gone.text
    assert client.get(f"/api/drawers/{drawer}/guest-link").json()["link"] is None
    fresh = _token(_link(client, drawer)["url"])
    assert fresh != token
    with _guest() as browser:
        assert browser.post(f"/api/g/{token}/visit", json={"key": ""}).status_code == 410
        assert browser.post(f"/api/g/{fresh}/visit", json={"key": ""}).status_code == 200


def test_trans14_ac17_the_round_lapses_links_and_mailboxes_nobody_opened(berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = _stays(client, days=7)["id"]
    _link(client, drawer)
    _box(client, drawer)
    _to(_berlin(2027, 1, 9, 14, 38))
    _round()
    with SessionLocal() as db:
        assert db.scalars(select(DrawerLink)).all() == [] and db.scalars(select(Mailbox)).all() == []
        assert len(db.scalars(select(LapsedGuestToken)).all()) == 2
    # Thirty days on, the addresses are forgotten.
    _to(_berlin(2027, 2, 9, 14, 38))
    _round()
    with SessionLocal() as db:
        assert db.scalars(select(LapsedGuestToken)).all() == []


def _drop(token: str, key: str, name: str, data: bytes) -> tuple[Any, str]:
    with _guest() as browser:
        opened = browser.post(f"/api/b/{token}/visit", json={"key": key})
        assert opened.status_code == 200, opened.text
        key = opened.json()["key"]
        headers = {**TUS, "X-Nextrans-Guest": key}
        started = browser.post(f"/api/b/{token}/uploads", headers={
            **headers, "Upload-Length": str(len(data)), "Upload-Metadata": metadata(name=name, guest="Gast")})
        if started.status_code != 201:
            return started, key
        done = browser.patch(started.headers["Location"], content=data, headers={
            **headers, "Upload-Offset": "0", "Content-Type": "application/offset+octet-stream"})
        return done, key


def test_trans14_ac16_ac17_ec22_ec23_the_mailbox_holds_its_own_time_and_dropped_files_theirs(
        berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = _stays(client, days=7)["id"]
    box = _box(client, drawer)
    token = _token(box["url"])
    assert _until(box) == _berlin(2027, 1, 9, 14, 37)
    assert client.patch(f"/api/drawers/{drawer}/mailbox", json={"limit": 100}).status_code == 200
    done, key = _drop(token, "", "voll.bin", b"v" * 100)
    assert done.status_code == 204, done.text
    dropped = int(done.headers["Nextrans-Entry"])
    full, key = _drop(token, key, "mehr.bin", b"m" * 10)
    assert full.status_code in (409, 413)
    with _guest() as browser:
        page = browser.get(f"/api/b/{token}", headers={"X-Nextrans-Guest": key}).json()
        assert datetime.fromisoformat(page["expires_at"]) == _berlin(2027, 1, 9, 14, 37)
        assert [row["name"] for row in page["mine"]] == ["voll.bin"]
    # Seven days on, the dropped file goes, also from the guest's list, and the mailbox takes again (EC-22).
    _to(_berlin(2026, 12, 17, 14, 38))
    with _guest() as browser:
        page = browser.get(f"/api/b/{token}", headers={"X-Nextrans-Guest": key}).json()
        assert page["mine"] == [] and page["free"] == 100
    again, key = _drop(token, key, "mehr.bin", b"m" * 10)
    assert again.status_code == 204, again.text
    later_file = int(again.headers["Nextrans-Entry"])
    # Extended: from now.
    answer = client.post(f"/api/drawers/{drawer}/mailbox/extend", json={"days": 1})
    assert _until(answer.json()["box"]) == _berlin(2026, 12, 18, 14, 38)
    # A guest dropping when the time comes: broken off, what arrived stays with its own time (EC-23).
    with _guest() as browser:
        headers = {**TUS, "X-Nextrans-Guest": key}
        started = browser.post(f"/api/b/{token}/uploads", headers={
            **headers, "Upload-Length": "20", "Upload-Metadata": metadata(name="halb.bin", guest="Gast")})
        assert started.status_code == 201, started.text
        _to(_berlin(2026, 12, 18, 14, 38, 5))
        cut = browser.patch(started.headers["Location"], content=b"h" * 20, headers={
            **headers, "Upload-Offset": "0", "Content-Type": "application/offset+octet-stream"})
        assert cut.status_code in (404, 410)
        assert browser.post(f"/api/b/{token}/visit", json={"key": key}).status_code == 410
    assert client.get(f"/api/drawers/{drawer}/mailbox").json()["box"] is None
    assert _ids(client, drawer) == {later_file}
    assert dropped not in _ids(client, drawer)


def test_trans14_ac19_switching_gives_link_and_mailbox_a_time_and_takes_it_again(
        berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = make_drawer(client, "Wechsel", days=10)["id"]
    _link(client, drawer)
    _box(client, drawer)
    assert client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]["until"] is None
    refused = client.post(f"/api/drawers/{drawer}/guest-link/extend", json={"days": 7})
    assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "drawer_not_staying")
    assert _expiry(client, drawer, content_days=7).status_code == 200
    assert _until(client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]) == _berlin(2027, 1, 9, 14, 37)
    assert _until(client.get(f"/api/drawers/{drawer}/mailbox").json()["box"]) == _berlin(2027, 1, 9, 14, 37)
    assert _expiry(client, drawer, expires_at=later(3)).status_code == 200
    assert client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]["until"] is None
    assert client.get(f"/api/drawers/{drawer}/mailbox").json()["box"]["until"] is None


def test_trans14_ec17_a_lower_longest_duration_keeps_what_is_and_shortens_new_links(
        berlin: TestClient, operator: Account) -> None:
    client = berlin
    drawer = _stays(client, days=30)["id"]
    first = _link(client, drawer)
    assert client.put("/api/server/limits", json={"longest_days": "14"}).status_code == 200
    with SessionLocal() as db:
        assert db.get(Drawer, drawer).content_days == 30
    assert _until(client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]) == _until(first)
    assert _until(_box(client, drawer)) == _berlin(2026, 12, 24, 14, 37)


# --- No notice --------------------------------------------------------------------------------------------------------


def test_trans14_ac21_nothing_tells_before_files_go(berlin: TestClient, operator: Account) -> None:
    client = berlin
    with SessionLocal() as db:
        settings_service.save(db, {"smtp_host": "smtp.example.com", "smtp_from": "trans@example.com",
                                   "public_url": "https://trans.example.com"})
    drawer = _stays(client, days=1)["id"]
    put_in(client, drawer, "a.txt", b"a")
    _link(client, drawer)
    seen = client.get(f"/api/drawers/{drawer}").json()
    assert seen["notice_at"] is None
    assert all("expires" not in key and "left" not in key for row in seen["entries"] for key in row)
    _to(_berlin(2026, 12, 11, 14, 38))
    with SessionLocal() as db:
        expiry.send_notices(db)
        content.sweep(db)
        letters = [json.loads(row.letter) for row in db.scalars(select(MailOutbox))]
    assert letters == []


# --- A restore and a database of the version before -------------------------------------------------------------------


def test_trans14_ec16_after_a_restore_files_whose_time_passed_go_and_the_rest_comes_back(
        berlin: TestClient, operator: Account, tmp_path: Path) -> None:
    client = berlin
    drawer = _stays(client, days=7)["id"]
    old = put_in(client, drawer, "alt.txt", b"a")
    _to(_berlin(2026, 12, 15, 9, 0))
    young = put_in(client, drawer, "jung.txt", b"j")
    token = _token(_link(client, drawer)["url"])
    old_blob = _blob(old)
    copy = tmp_path / "restored.db"
    tools.copy_database(get_settings().database_path, copy)
    _to(_berlin(2026, 12, 18, 9, 0))
    backup_hooks.after_restore(copy)
    connection = sqlite3.connect(copy)
    try:
        assert connection.execute("SELECT expires_at, content_days FROM drawers WHERE id = ?",
                                  (drawer,)).fetchone() == (None, 7)
        assert [row[0] for row in connection.execute("SELECT id FROM entries ORDER BY id")] == [young]
        assert connection.execute("SELECT count(*) FROM guest_links WHERE until IS NOT NULL").fetchone()[0] == 1
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
    assert not blobs.path_of(old_blob).exists()
    assert token
    shutil.rmtree(tmp_path, ignore_errors=True)


C0F8854_DRAWERS = """CREATE TABLE drawers (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL,
    name VARCHAR(200) NOT NULL,
    color VARCHAR(16) DEFAULT '' NOT NULL,
    icon VARCHAR(48) DEFAULT '' NOT NULL,
    created_at DATETIME NOT NULL,
    expires_at DATETIME NOT NULL,
    expiry_set_at DATETIME,
    notice_for VARCHAR(40) DEFAULT '' NOT NULL,
    FOREIGN KEY(owner_id) REFERENCES accounts (id) ON DELETE CASCADE
)"""


def test_trans14_a_database_of_the_version_before_is_rebuilt_with_every_row(client: TestClient,
                                                                            operator: Account) -> None:
    from app import db as database

    drawer = make_drawer(client, "Alt", days=5)
    entry = put_in(client, drawer["id"], "a.txt", b"alt")
    token = _token(_link(client, drawer["id"])["url"])
    share(drawer["id"], make_account("anna"), "read")
    # The drawers as the version before made them: expiry required, no days; link and mailbox without a time.
    # It knew no clock of changes either (SRV-7): an old database has no triggers that name the tables rebuilt.
    database._drop_change_triggers()
    raw = database.engine.raw_connection()
    try:
        cursor = raw.cursor()
        cursor.execute("PRAGMA foreign_keys=OFF")
        cursor.execute(C0F8854_DRAWERS.replace("CREATE TABLE drawers", 'CREATE TABLE "_old"'))
        cursor.execute('INSERT INTO "_old" SELECT id, owner_id, name, color, icon, created_at, expires_at, '
                       "expiry_set_at, notice_for FROM drawers")
        cursor.execute("DROP TABLE drawers")
        cursor.execute('ALTER TABLE "_old" RENAME TO drawers')
        cursor.execute("ALTER TABLE guest_links DROP COLUMN until")
        cursor.execute("ALTER TABLE mailboxes DROP COLUMN until")
        cursor.execute("DROP TABLE lapsed_guest_tokens")
        raw.commit()
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        raw.close()
    database.init_db()
    with database.engine.connect() as connection:
        columns = {row[1]: row[3] for row in connection.execute(text("PRAGMA table_info(drawers)"))}
        assert columns["expires_at"] == 0 and "content_days" in columns
        assert "until" in {row[1] for row in connection.execute(text("PRAGMA table_info(guest_links)"))}
        assert "until" in {row[1] for row in connection.execute(text("PRAGMA table_info(mailboxes)"))}
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
    seen = client.get(f"/api/drawers/{drawer['id']}").json()
    assert ([row["id"] for row in seen["entries"]], seen["content_days"], seen["expires_at"] is not None) == (
        [entry], None, True)
    with _guest() as browser:
        assert browser.post(f"/api/g/{token}/visit", json={"key": ""}).status_code == 200
    # And it can stay now.
    assert _expiry(client, drawer["id"], content_days=7).json()["content_days"] == 7
