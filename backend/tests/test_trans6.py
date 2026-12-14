"""TRANS-6, expiry and extending on the server's side, with the server's clock moved instead of waiting: extending (AC-2,
AC-8, AC-10, EC-7, EC-11, EC-14), the notice a day before as band and mail (AC-1, AC-6, AC-9, EC-1, EC-4, EC-5, EC-8,
EC-13, EC-19), running out (AC-3, EC-2, EC-3, EC-6, EC-9, EC-21), what the page "abgelaufen" learns (AC-4, AC-7) and a
restore with drawers that ran out meanwhile (EC-12). The page's side is ``frontend/src/trans6.test.tsx``."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text, update

from app import clock
from app.config import get_settings
from app.db import SessionLocal
from app.models import Account, AuthSession, utcnow
from app.models_accounts import MailOutbox
from app.models_drawers import Drawer, DrawerShare, Entry, ExpiredDrawer, Upload
from app.routers import downloads
from app.services import backup_hooks, blobs, cleanup, expiry, settings_service
from app.vendor.nexsicherung import tools

from .conftest import make_account, new_client
from .drawer_helpers import later, make_drawer, put_in, share, start_upload


def _mail_on() -> None:
    with SessionLocal() as db:
        settings_service.save(db, {"smtp_host": "smtp.example.com", "smtp_from": "trans@example.com",
                                   "public_url": "https://trans.example.com"})


def _letters() -> list[dict[str, object]]:
    with SessionLocal() as db:
        return [json.loads(row.letter) for row in db.scalars(select(MailOutbox).order_by(MailOutbox.id))]


def _notices() -> int:
    with SessionLocal() as db:
        return expiry.send_notices(db)


def _sweep() -> int:
    with SessionLocal() as db:
        return expiry.sweep_expired(db)


def _at(moment: datetime) -> str:
    return moment.isoformat()


# --- Extending --------------------------------------------------------------------------------------------------------


def test_trans6_ac2_ac8_ec11_extending_counts_from_now_to_the_minute_and_may_shorten(client: TestClient,
                                                                                     operator: Account) -> None:
    drawer = make_drawer(client, days=20)
    clock.shift(timedelta(days=3))
    moment = (utcnow() + timedelta(days=7)).replace(second=42)
    extended = client.post(f"/api/drawers/{drawer['id']}/extend", json={"expires_at": _at(moment)})
    assert extended.status_code == 200
    assert datetime.fromisoformat(extended.json()["expires_at"]) == moment.replace(second=0, microsecond=0)
    # A shorter one shortens (EC-11): one day from now, though 17 were left.
    shorter = (utcnow() + timedelta(days=1)).replace(second=0, microsecond=0)
    answer = client.post(f"/api/drawers/{drawer['id']}/extend", json={"expires_at": _at(shorter)}).json()
    assert datetime.fromisoformat(answer["expires_at"]) == shorter


def test_trans6_ec7_ac10_not_in_the_past_and_not_beyond_the_longest_duration(client: TestClient,
                                                                             operator: Account) -> None:
    drawer = make_drawer(client)
    past = client.post(f"/api/drawers/{drawer['id']}/extend", json={"expires_at": later(-0.01)})
    assert (past.status_code, past.json()["detail"]["code"]) == (422, "expiry_past")
    far = client.post(f"/api/drawers/{drawer['id']}/extend", json={"expires_at": later(91)})
    assert far.json()["detail"] == {"code": "expiry_too_far", "message": "A drawer lasts at most 90 days.", "days": 90}
    assert client.post(f"/api/drawers/{drawer['id']}/extend", json={"expires_at": later(90)}).status_code == 200
    with SessionLocal() as db:
        settings_service.save(db, {"longest_days": 14})
    assert client.post(f"/api/drawers/{drawer['id']}/extend",
                       json={"expires_at": later(15)}).json()["detail"]["code"] == "expiry_too_far"


def test_trans6_ec14_the_same_extension_twice_extends_once(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    moment = later(30)
    first = client.post(f"/api/drawers/{drawer['id']}/extend", json={"expires_at": moment}).json()
    second = client.post(f"/api/drawers/{drawer['id']}/extend", json={"expires_at": moment}).json()
    assert first["expires_at"] == second["expires_at"]


def test_trans6_only_the_owner_extends(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    for level in ("edit", "read"):
        guest = make_account(f"geteilt{level}")
        share(drawer["id"], guest, level)
        with new_client(guest) as other:
            refused = other.post(f"/api/drawers/{drawer['id']}/extend", json={"expires_at": later(30)})
            assert (refused.status_code, refused.json()["detail"]["code"]) == (403, "owner_only")


# --- "Läuft morgen ab": the band ---------------------------------------------------------------------------------------


def test_trans6_ac1_ac6_ec1_the_band_shows_a_day_before_for_owner_and_shared_but_not_for_a_one_day_drawer(
        client: TestClient, operator: Account) -> None:
    week = make_drawer(client, "Woche", days=7)
    day = make_drawer(client, "Tag", days=1)
    expires = datetime.fromisoformat(week["expires_at"])
    assert datetime.fromisoformat(week["notice_at"]) == expires - timedelta(hours=24)
    assert day["notice_at"] is None
    # "1 Tag" over the change from summer time lasts 25 hours on the clock: still no band.
    winter = client.post("/api/drawers", json={"name": "Umstellung", "expires_at": later(1 + 1 / 24)}).json()
    assert winter["notice_at"] is None
    reader = make_account("leserin")
    share(week["id"], reader, "read")
    with new_client(reader) as other:
        assert other.get(f"/api/drawers/{week['id']}").json()["notice_at"] == week["notice_at"]
    # Extended to a day: no band either (EC-1); to a week again: a band a day before the new moment.
    one_day = client.post(f"/api/drawers/{week['id']}/extend", json={"expires_at": later(1)}).json()
    assert one_day["notice_at"] is None
    again = client.post(f"/api/drawers/{week['id']}/extend", json={"expires_at": later(7)}).json()
    assert again["notice_at"] is not None


# --- "Läuft morgen ab": the mail ---------------------------------------------------------------------------------------


def test_trans6_ac1_ac9_ec13_the_owner_gets_one_mail_a_day_before_and_the_shared_none(
        client: TestClient, operator: Account) -> None:
    _mail_on()
    drawer = make_drawer(client, "<img src=x onerror=alert(1)> Urlaub", days=7)
    reader = make_account("leserin")
    share(drawer["id"], reader, "edit")
    clock.shift(timedelta(days=5, hours=23))
    assert _notices() == 0
    clock.shift(timedelta(hours=1, minutes=1))
    assert _notices() == 1
    assert _notices() == 0
    letters = _letters()
    assert [letter["to"] for letter in letters] == ["tester@example.com"]
    letter = letters[0]
    assert letter["kind"] == "expiry"
    assert letter["subject"] == "“<img src=x onerror=alert(1)> Urlaub” expires tomorrow"
    assert f"https://trans.example.com/d/{drawer['id']}?extend=1" in str(letter["text"])
    # The name as text in the HTML (EC-13), never as an element.
    assert "<img src=x" not in str(letter["html"])
    assert "&lt;img src=x onerror=alert(1)&gt;" in str(letter["html"])


def test_trans6_ac9_ec4_the_switch_off_means_no_mail_only_the_band(client: TestClient, operator: Account) -> None:
    _mail_on()
    assert client.get("/api/me/notices").json() == {"new_files": True, "expiring": True, "picked_up": False,
                                                    "mailbox": True, "shared": True}
    changed = client.put("/api/me/notices", json={"expiring": False})
    assert changed.json()["expiring"] is False
    assert client.get("/api/me/notices").json()["expiring"] is False
    drawer = make_drawer(client, days=3)
    clock.shift(timedelta(days=2, hours=1))
    assert _notices() == 0
    assert _letters() == []
    assert client.get(f"/api/drawers/{drawer['id']}").json()["notice_at"] is not None


def test_trans6_ec8_without_mail_the_band_stays_and_the_drawer_runs_out_in_time(client: TestClient,
                                                                               operator: Account) -> None:
    drawer = make_drawer(client, days=2)
    clock.shift(timedelta(days=1, hours=1))
    assert _notices() == 0
    # Set up before the moment: the mail still comes.
    _mail_on()
    assert _notices() == 1
    clock.shift(timedelta(days=1))
    assert _sweep() == 1
    assert client.get(f"/api/drawers/{drawer['id']}").status_code == 410


def test_trans6_ec19_a_notice_due_while_the_server_was_off_comes_later_one_mail_per_drawer(
        client: TestClient, operator: Account) -> None:
    _mail_on()
    make_drawer(client, "Erste", days=4)
    make_drawer(client, "Zweite", days=4)
    late = make_drawer(client, "Verpasst", days=2)
    # Off from before the notices were due until after "Verpasst" ran out.
    clock.shift(timedelta(days=3, hours=2))
    cleanup.run_once()
    subjects = sorted(str(letter["subject"]) for letter in _letters())
    assert subjects == ["“Erste” expires tomorrow", "“Zweite” expires tomorrow"]
    assert client.get(f"/api/drawers/{late['id']}").status_code == 410


def test_trans6_ec5_the_mail_speaks_the_owners_language_and_zone(client: TestClient, operator: Account) -> None:
    _mail_on()
    with SessionLocal() as db:
        db.get(Account, operator.id).language = "de"
        db.commit()
    assert client.put("/api/me/zone", json={"zone": "Asia/Tokyo"}).status_code == 204
    assert client.put("/api/me/zone", json={"zone": "Mars/Olympus"}).status_code == 204
    clock.shift(datetime(2026, 12, 9, 11, 30, tzinfo=UTC) - utcnow())
    moment = datetime(2026, 12, 11, 11, 30, tzinfo=UTC)
    assert client.post("/api/drawers", json={"name": "Urlaub Kroatien", "expires_at": _at(moment)}).status_code == 201
    clock.shift(timedelta(days=1, minutes=1))
    assert _notices() == 1
    letter = _letters()[0]
    assert letter["subject"] == "„Urlaub Kroatien“ läuft morgen ab"
    # 11:30 UTC is 20:30 in Tokyo, on Friday.
    assert "am Fr, 11.12. um 20:30" in str(letter["text"])


def test_trans6_the_zone_is_kept_only_when_it_is_one(client: TestClient, operator: Account) -> None:
    client.put("/api/me/zone", json={"zone": "Europe/Berlin"})
    client.put("/api/me/zone", json={"zone": "../../etc/passwd"})
    with SessionLocal() as db:
        assert db.get(Account, operator.id).preferences["zone"] == "Europe/Berlin"


# --- Running out ------------------------------------------------------------------------------------------------------


def test_trans6_ac3_ec6_at_its_moment_nobody_reaches_it_its_room_is_free_and_the_round_deletes_all(
        client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client, days=2)
    reader = make_account("leserin")
    share(drawer["id"], reader, "read")
    entry = put_in(client, drawer["id"], "a.bin", b"x" * 1000)
    started = start_upload(client, drawer["id"], "b.bin", 500)
    assert started.status_code == 201
    with SessionLocal() as db:
        blob = db.get(Entry, entry).blob
    assert blobs.path_of(blob).is_file()
    clock.shift(timedelta(days=2))
    # The moment has come, the round has not run: nobody reaches it, the room is free (EC-6).
    assert client.get("/api/me/room").json()["used"] == 0
    assert client.get(f"/api/downloads/entries/{entry}").status_code == 404
    with new_client(reader) as other:
        assert other.get("/api/drawers").json()["shared"] == []
    assert _sweep() == 1
    with SessionLocal() as db:
        assert db.get(Drawer, drawer["id"]) is None
        for table in (Entry, DrawerShare, Upload):
            assert db.scalar(select(func.count()).select_from(table)) == 0
    assert not blobs.path_of(blob).exists()


def test_trans6_ec2_a_server_that_was_off_catches_up_at_its_first_round(client: TestClient, operator: Account) -> None:
    gone = make_drawer(client, "Weg", days=1)
    stays = make_drawer(client, "Bleibt", days=5)
    clock.shift(timedelta(days=2))
    # The first round after a start runs every job (``cleanup.run_due`` with nothing run yet).
    cleanup._last.clear()
    cleanup.run_due()
    with SessionLocal() as db:
        assert db.get(Drawer, gone["id"]) is None
        assert db.get(Drawer, stays["id"]) is not None


def test_trans6_ec6_a_drawer_with_ten_thousand_files_goes_too(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client, days=1)
    with SessionLocal() as db:
        db.add_all(Entry(drawer_id=drawer["id"], parent_key=0, kind="file", name=f"{number}.txt",
                         name_fold=f"{number}.txt", size=10, blob=f"{number:032x}") for number in range(10_000))
        db.commit()
    clock.shift(timedelta(days=1))
    assert client.get("/api/me/room").json()["used"] == 0
    assert _sweep() == 1
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Entry)) == 0
        assert db.get(ExpiredDrawer, drawer["id"]).entries == 10_000


def test_trans6_ec3_a_download_in_progress_runs_to_its_end_a_new_one_is_refused(client: TestClient,
                                                                               operator: Account) -> None:
    data = bytes(range(256)) * 16384
    drawer = make_drawer(client, days=1)
    entry = put_in(client, drawer["id"], "Strand.mov", data)
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b""})
    running = downloads.download_file(entry, request, operator).body_iterator

    async def run_out_while() -> bytes:
        pieces = [await anext(running)]
        clock.shift(timedelta(days=1))
        assert await asyncio.to_thread(_sweep) == 1
        pieces.extend([piece async for piece in running])
        return b"".join(piece if isinstance(piece, bytes) else piece.encode() for piece in pieces)

    assert asyncio.run(run_out_while()) == data
    assert client.get(f"/api/downloads/entries/{entry}").status_code == 404


def test_trans6_ec9_putting_in_at_the_moment_does_not_arrive(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client, days=1)
    started = start_upload(client, drawer["id"], "spät.bin", 10)
    clock.shift(timedelta(days=1))
    refused = client.patch(started.headers["Location"], content=b"0123456789",
                           headers={"Tus-Resumable": "1.0.0", "Upload-Offset": "0",
                                    "Content-Type": "application/offset+octet-stream"})
    assert refused.status_code in (404, 410)
    _sweep()
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Entry)) == 0


def test_trans6_ec21_a_blocked_owners_drawer_runs_on_until_its_moment(client: TestClient, operator: Account) -> None:
    from app.services import accounts

    owner = make_account("besitzer")
    reader = make_account("leserin")
    with new_client(owner) as his:
        drawer = make_drawer(his, days=3)
        put_in(his, drawer["id"], "a.txt", b"abc")
    share(drawer["id"], reader, "read")
    with SessionLocal() as db:
        accounts.block(db, db.get(Account, owner.id))
        db.commit()
    with new_client(reader) as other:
        assert other.get(f"/api/drawers/{drawer['id']}").status_code == 200
        clock.shift(timedelta(days=3))
        _sweep()
        assert other.get(f"/api/drawers/{drawer['id']}").json()["detail"]["code"] == "drawer_expired"


# --- The page "abgelaufen" --------------------------------------------------------------------------------------------


def test_trans6_ac4_ac7_who_had_it_learns_what_ran_out_nobody_else(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client, "Urlaub Kroatien", days=2)
    folder = client.post(f"/api/drawers/{drawer['id']}/folders", json={"name": "Fotos"}).json()
    put_in(client, drawer["id"], "a.bin", b"x" * 1000)
    put_in(client, drawer["id"], "b.bin", b"x" * 500, folder=folder["id"])
    anna = make_account("anna")
    ben = make_account("ben")
    share(drawer["id"], anna, "edit")
    share(drawer["id"], ben, "read")
    clock.shift(timedelta(days=2, minutes=5))
    gone = client.get(f"/api/drawers/{drawer['id']}")
    assert gone.status_code == 410
    found = gone.json()["detail"]["expired"]
    assert (found["name"], found["entries"], found["bytes"], found["people"], found["guest_link"], found["own"]) == (
        "Urlaub Kroatien", 2, 1500, ["Anna", "Ben"], False, True)
    assert found["expired_at"] == drawer["expires_at"]
    with new_client(anna) as other:
        hers = other.get(f"/api/drawers/{drawer['id']}").json()["detail"]["expired"]
        assert (hers["people"], hers["own"]) == (["Ben"], False)
    with new_client(make_account("fremd")) as stranger:
        assert stranger.get(f"/api/drawers/{drawer['id']}").status_code == 404
    # Gone from the page after a month.
    clock.shift(timedelta(days=expiry.KEEP_EXPIRED_DAYS + 1))
    _sweep()
    with SessionLocal() as db:
        assert db.get(ExpiredDrawer, drawer["id"]) is None


# --- A restore --------------------------------------------------------------------------------------------------------


def test_trans6_ec12_drawers_that_ran_out_since_the_backup_go_right_after_the_restore(
        client: TestClient, operator: Account, tmp_path: Path) -> None:
    short = make_drawer(client, "Kurz", days=1)
    long = make_drawer(client, "Lang", days=10)
    short_entry = put_in(client, short["id"], "a.bin", b"x" * 10)
    put_in(client, long["id"], "b.bin", b"y" * 10)
    share(short["id"], make_account("anna"), "read")
    with SessionLocal() as db:
        short_blob = db.get(Entry, short_entry).blob
    copy = tmp_path / "restored.db"
    tools.copy_database(get_settings().database_path, copy)
    # The backup is restored two days later.
    clock.shift(timedelta(days=2))
    backup_hooks.after_restore(copy)
    connection = sqlite3.connect(copy)
    try:
        assert [row[0] for row in connection.execute("SELECT name FROM drawers")] == ["Lang"]
        assert connection.execute("SELECT count(*) FROM entries WHERE drawer_id = ?", (short["id"],)).fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM drawer_shares").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM entries").fetchone()[0] == 1
    finally:
        connection.close()
    assert not blobs.path_of(short_blob).exists()
    shutil.rmtree(tmp_path, ignore_errors=True)


@pytest.mark.parametrize("days", [3, 7, 30])
def test_trans6_ac8_a_drawer_lasts_to_the_minute_it_was_given(client: TestClient, operator: Account, days: int) -> None:
    moment = (utcnow() + timedelta(days=days)).replace(hour=14, minute=37, second=12)
    made = client.post("/api/drawers", json={"name": "Genau", "expires_at": _at(moment)}).json()
    assert datetime.fromisoformat(made["expires_at"]) == moment.replace(second=0, microsecond=0)
    clock.shift(moment.replace(second=0, microsecond=0) - utcnow() - timedelta(seconds=1))
    # Thirty days and more from now can outlast the session of the sign-in, which the shared module dates by the real
    # time: it is moved along with the server's clock, as if used the day before.
    with SessionLocal() as db:
        db.execute(update(AuthSession).values(expires_at=utcnow() + timedelta(days=1)))
        db.commit()
    seen = client.get(f"/api/drawers/{made['id']}")
    assert seen.status_code == 200, seen.text
    clock.shift(timedelta(seconds=2))
    assert client.get(f"/api/drawers/{made['id']}").status_code == 410


# --- Numbers never twice (TRANS-5, TRANS-6) -------------------------------------------------------------------------


def test_trans6_ec4_a_drawer_that_ran_out_keeps_its_number_the_next_one_gets_a_new_one_and_the_old_link_says_expired(
        client: TestClient, operator: Account) -> None:
    old = make_drawer(client, "Alt")
    entry = put_in(client, old["id"], "a.txt", b"alt")
    clock.shift(timedelta(days=8))
    _sweep()
    new = make_drawer(client, "Neu", days=10)
    fresh = put_in(client, new["id"], "b.txt", b"neu")
    # SQLite without AUTOINCREMENT would hand out the highest number again once its row is gone.
    assert new["id"] > old["id"] and fresh > entry
    answer = client.get(f"/api/drawers/{old['id']}")
    assert (answer.status_code, answer.json()["detail"]["code"]) == (410, "drawer_expired")


def test_trans5_trans6_every_table_of_the_drawers_counts_on_and_an_older_one_is_rebuilt_with_its_rows(
        client: TestClient, operator: Account) -> None:
    from app import db as database
    from app.models_drawers import NEVER_AGAIN

    with database.engine.connect() as connection:
        made = dict(connection.execute(text("SELECT name, sql FROM sqlite_master WHERE type = 'table'")).all())
    assert {"drawers", "entries", "guest_links", "mailboxes", "guest_visits", "mailbox_guests"} <= set(NEVER_AGAIN)
    assert all("AUTOINCREMENT" in made[name] for name in NEVER_AGAIN)
    drawer = make_drawer(client, "Bleibt")
    entry = put_in(client, drawer["id"], "a.txt", b"da")
    gone = make_drawer(client, "Weg")
    # A database of an older version: the drawers without AUTOINCREMENT, as create_all made them before.
    # It knew no clock of changes either (SRV-7): an old database has no triggers that name the tables rebuilt.
    database._drop_change_triggers()
    raw = database.engine.raw_connection()
    try:
        cursor = raw.cursor()
        cursor.execute("PRAGMA foreign_keys=OFF")
        # A table rebuilt once (by an earlier test in the same worker) is stored as CREATE TABLE "drawers", quoted.
        old_drawers = re.sub(r'^CREATE TABLE\s+("?)drawers\1', 'CREATE TABLE "_old"', made["drawers"].replace("AUTOINCREMENT", ""))
        assert old_drawers.startswith('CREATE TABLE "_old"')
        cursor.execute(old_drawers)
        cursor.execute('INSERT INTO "_old" SELECT * FROM drawers')
        cursor.execute("DROP TABLE drawers")
        cursor.execute('ALTER TABLE "_old" RENAME TO drawers')
        cursor.execute("DELETE FROM sqlite_sequence WHERE name = 'drawers'")
        raw.commit()
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        raw.close()
    with database.engine.connect() as connection:
        assert "AUTOINCREMENT" not in connection.scalar(text("SELECT sql FROM sqlite_master WHERE name = 'drawers'"))
    database._count_on()
    with database.engine.connect() as connection:
        assert "AUTOINCREMENT" in connection.scalar(text("SELECT sql FROM sqlite_master WHERE name = 'drawers'"))
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
    assert client.get(f"/api/drawers/{drawer['id']}").json()["entries"][0]["id"] == entry
    assert client.delete(f"/api/drawers/{gone['id']}").status_code == 204
    assert make_drawer(client, "Später")["id"] > gone["id"]


def test_trans6_ec12_after_a_restore_a_drawer_that_ran_out_goes_as_in_the_round_and_leaves_nothing_behind(
        client: TestClient, operator: Account, tmp_path: Path) -> None:
    import io

    from PIL import Image

    from app.services import guests, previews, uploads

    with SessionLocal() as db:
        settings_service.save(db, {"guest_url": "https://abholen.example.com"})
    short = make_drawer(client, "Kurz", days=1)["id"]
    picture = io.BytesIO()
    Image.new("RGB", (640, 480), (40, 120, 200)).save(picture, "PNG")
    photo = put_in(client, short, "foto.png", picture.getvalue())
    assert client.get(f"/api/previews/entries/{photo}/thumb").status_code == 200
    share(short, make_account("anna"), "read")
    link = client.post(f"/api/drawers/{short}/guest-link").json()["link"]["url"].rsplit("/", 1)[1]
    box = client.post(f"/api/drawers/{short}/mailbox").json()["box"]["url"].rsplit("/", 1)[1]
    running = start_upload(client, short, "halb.bin", 100).headers["Location"].rsplit("/", 1)[1]
    with SessionLocal() as db:
        blob = db.get(Entry, photo).blob
    thumb = previews.cached(blob, previews.THUMB)
    assert thumb.exists() and uploads.part_of(running).exists()
    copy = tmp_path / "restored.db"
    tools.copy_database(get_settings().database_path, copy)
    clock.shift(timedelta(days=2))
    backup_hooks.after_restore(copy)
    connection = sqlite3.connect(copy)
    try:
        # Nothing hangs on in a table without the drawer's column (pickups, visits, unseen files, guest uploads).
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("SELECT count(*) FROM drawers").fetchone()[0] == 0
        for table in ("entries", "drawer_shares", "uploads", "guest_links", "mailboxes", "unseen_files", "pickups"):
            assert connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table  # noqa: S608
        # The page "abgelaufen" knows it, its link and its mailbox say "abgelaufen".
        name, people, had_link = connection.execute(
            "SELECT name, people, guest_link FROM expired_drawers WHERE id = ?", (short,)).fetchone()
        assert (name, [person["name"] for person in json.loads(people)], had_link) == ("Kurz", ["Anna"], 1)
        hashes = {row[0] for row in connection.execute("SELECT token_hash FROM expired_guest_tokens")}
        assert hashes == {guests.token_hash(link), guests.token_hash(box)}
    finally:
        connection.close()
    # Its file, the file's picture and the part of the unfinished upload are gone from the disk.
    assert not blobs.path_of(blob).exists() and not thumb.exists() and not uploads.part_of(running).exists()
    shutil.rmtree(tmp_path, ignore_errors=True)


def test_trans6_ec12_should_the_round_fail_after_a_restore_the_plain_deletion_still_leaves_no_rows_behind(
        client: TestClient, operator: Account, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.main import app

    with SessionLocal() as db:
        settings_service.save(db, {"guest_url": "https://abholen.example.com"})
    short = make_drawer(client, "Kurz", days=1)["id"]
    put_in(client, short, "a.bin", b"x" * 10)
    share(short, make_account("anna"), "read")
    start_upload(client, short, "halb.bin", 100)
    # A guest of the mailbox: a row that hangs on the mailbox only, not on the drawer.
    box = client.post(f"/api/drawers/{short}/mailbox").json()["box"]["url"].rsplit("/", 1)[1]
    with TestClient(app, base_url="https://abholen.example.com", headers={
            "X-Nextrans-Client": "tab-tests000", "user-agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/140.0"}) as guest:
        assert guest.post(f"/api/b/{box}/visit", json={"key": ""}).status_code == 200
    copy = tmp_path / "restored.db"
    tools.copy_database(get_settings().database_path, copy)
    clock.shift(timedelta(days=2))

    def broken(*_args: object, **_kwargs: object) -> int:
        raise RuntimeError("an older backup")

    monkeypatch.setattr(expiry, "sweep_expired", broken)
    backup_hooks.after_restore(copy)
    connection = sqlite3.connect(copy)
    try:
        assert connection.execute("SELECT count(*) FROM drawers").fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
    shutil.rmtree(tmp_path, ignore_errors=True)


def test_trans6_ac1_without_a_public_address_the_mail_says_where_to_extend_instead_of_a_button(
        client: TestClient, operator: Account) -> None:
    # The address of the mails is the server's public one, as in every other mail of nextrans (news, pickups,
    # mailbox); a round in the background knows no other.
    with SessionLocal() as db:
        settings_service.save(db, {"smtp_host": "smtp.example.com", "smtp_from": "trans@example.com",
                                   "public_url": ""})
    drawer = make_drawer(client, "Urlaub", days=7)
    clock.shift(timedelta(days=6, minutes=1))
    assert _notices() == 1
    letter = _letters()[0]
    text, page = str(letter["text"]), str(letter["html"])
    assert "If you need it longer, extend it in nextrans." in text
    assert f"/d/{drawer['id']}" not in text and f"/d/{drawer['id']}" not in page
    assert "Extend:" not in text and "href" not in page.split("If you need it longer")[1].split("You get this mail")[0]


# --- Summer time and the exact moment (TRANS-6 EC-17, AC-8) -----------------------------------------------------------


@pytest.mark.parametrize(("now", "zone_offset"), [
    (datetime(2027, 10, 30, 8, 15, tzinfo=UTC), 1),  # October: the browser's "30 Tage" lasts an hour longer
    (datetime(2027, 3, 27, 9, 15, tzinfo=UTC), -1),  # March: an hour shorter
])
def test_trans6_ec17_the_longest_duration_over_a_change_of_summer_time_is_taken_a_minute_more_is_not(
        client: TestClient, operator: Account, now: datetime, zone_offset: int) -> None:
    from app.services import drawers

    with SessionLocal() as db:
        settings_service.save(db, {"longest_days": 30})
    clock.shift(now - utcnow())
    # The session of the sign-in is dated by the real time: moved along with the server's clock.
    with SessionLocal() as db:
        db.execute(update(AuthSession).values(expires_at=utcnow() + timedelta(days=1)))
        db.commit()
    wall = now + timedelta(days=30, hours=zone_offset)
    made = client.post("/api/drawers", json={"name": "Lang", "expires_at": _at(wall)})
    assert made.status_code == 201, made.text
    assert datetime.fromisoformat(made.json()["expires_at"]) == wall
    # The slack is an hour for the change and ten minutes for a dialog left open, never more.
    edge = now + timedelta(days=30) + drawers.EXPIRY_SLACK
    assert client.post("/api/drawers", json={"name": "Rand", "expires_at": _at(edge - timedelta(minutes=1))}
                       ).status_code == 201
    beyond = client.post("/api/drawers", json={"name": "Zu weit", "expires_at": _at(edge + timedelta(minutes=1))})
    assert beyond.status_code == 422 and beyond.json()["detail"]["code"] == "expiry_too_far"


def test_trans6_ac8_a_drawer_is_gone_at_the_very_moment_it_was_given_not_a_moment_before(
        client: TestClient, operator: Account) -> None:
    from app.services import drawers

    made = make_drawer(client, "Genau", days=3)
    with SessionLocal() as db:
        drawer = db.get(Drawer, made["id"])
        assert drawer is not None
        moment = drawer.expires_at
        assert not drawers.is_expired(drawer, moment - timedelta(microseconds=1))
        assert drawers.is_expired(drawer, moment)
        assert expiry.sweep_expired(db, moment - timedelta(microseconds=1)) == 0
        assert expiry.sweep_expired(db, moment) == 1
    # A moment of now is already the past.
    with SessionLocal() as db:
        refused = None
        try:
            drawers.check_expiry(db, utcnow().replace(second=59, microsecond=999999) - timedelta(minutes=1))
        except Exception as exc:  # noqa: BLE001
            refused = exc
        assert refused is not None and refused.detail["code"] == "expiry_past"  # type: ignore[attr-defined]
