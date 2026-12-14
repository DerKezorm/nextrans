"""TRANS-9, who picked up what, on the server's side: only a complete download counts, alone or in a ZIP (AC-4, EC-1),
never the owner, whoever put the file in, or a preview (EC-3, EC-4, EC-12); the column and the list for the owner and
"Bearbeiten", nothing for "Lesen" (AC-1, AC-5 to AC-7); one row per account with the last time, one per guest visit
(AC-2, EC-13); rows outlive the share and the account (EC-14) and go with the file (EC-10); the bundled mail at the
first pickup (AC-3, EC-5, EC-6, EC-17). The page's side is ``frontend/src/trans9.test.tsx``."""

from __future__ import annotations

import json
import threading
import time
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import clock
from app.db import SessionLocal
from app.models import Account, utcnow
from app.models_accounts import MailOutbox
from app.models_drawers import Delivery, GuestVisit, Pickup
from app.routers import downloads
from app.security import SESSION_COOKIE, start_session
from app.services import blobs, pickups, settings_service
from app.services.konten_store import KontenStore

from .conftest import make_account, new_client
from .drawer_helpers import make_drawer, new_folder, put_in

SHARING = "/api/sharing/drawer"


def _mail_on() -> None:
    with SessionLocal() as db:
        settings_service.save(db, {"smtp_host": "smtp.example.com", "smtp_from": "trans@example.com",
                                   "public_url": "https://trans.example.com"})
        for account in db.scalars(select(Account)):
            account.language = "de"
        db.commit()


def _letters() -> list[dict[str, Any]]:
    with SessionLocal() as db:
        rows = [json.loads(row.letter) for row in db.scalars(select(MailOutbox).order_by(MailOutbox.id))]
    return [row for row in rows if row["kind"] == "pickups"]


def _share(owner: TestClient, drawer_id: int, account: Account, level: str) -> None:
    answer = owner.put(f"{SHARING}/{drawer_id}/people/{account.id}", json={"level": level},
                       headers={"X-Nextrans-Share-Mail": "off"})
    assert answer.status_code == 200, answer.text


def _switch(client: TestClient, on: bool) -> None:
    assert client.put("/api/me/notices", json={"picked_up": on}).status_code == 200


def _rows(entry_id: int) -> list[tuple[int | None, bool, bool]]:
    with SessionLocal() as db:
        return [(row.account_id, row.guest, row.as_zip)
                for row in db.scalars(select(Pickup).where(Pickup.entry_id == entry_id).order_by(Pickup.id))]


def _column(client: TestClient, drawer_id: int) -> dict[str, Any]:
    body = client.get(f"/api/drawers/{drawer_id}").json()
    return {row["name"]: row.get("picked") for row in body["entries"]}


def _names(picked: dict[str, Any] | None) -> list[str | None]:
    assert picked is not None
    return [person and person["name"] for person in picked["people"]]


def _later(minutes: float) -> None:
    clock.shift(timedelta(minutes=minutes))
    with SessionLocal() as db:
        pickups.send_due(db)


@pytest.fixture
def team(client: TestClient, operator: Account) -> dict[str, Any]:
    """The owner (tester) with "Urlaub Kroatien", Nora editing, Ben reading."""
    drawer = make_drawer(client)
    nora, ben = make_account("nora"), make_account("ben")
    _share(client, drawer["id"], nora, "edit")
    _share(client, drawer["id"], ben, "read")
    return {"drawer": drawer["id"], "nora": nora, "ben": ben}


# --- What counts ------------------------------------------------------------------------------------------------------


def test_trans9_ac4_ec3_ec12_a_complete_download_counts_but_not_by_the_owner_nor_by_whoever_put_it_in(
        client: TestClient, team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    plan = put_in(client, drawer, "Reiseplan.pdf", b"%PDF-1.4 plan")
    with new_client(team["nora"]) as nora, new_client(team["ben"]) as ben:
        mine = put_in(nora, drawer, "Strand.mov", b"film" * 100)
        assert client.get(f"/api/downloads/entries/{plan}").status_code == 200
        assert _rows(plan) == []
        assert nora.get(f"/api/downloads/entries/{mine}").status_code == 200
        assert _rows(mine) == []
        assert ben.get(f"/api/downloads/entries/{plan}").content == b"%PDF-1.4 plan"
        assert _rows(plan) == [(team["ben"].id, False, False)]
        assert nora.get(f"/api/downloads/entries/{mine}").status_code == 200
        assert client.get(f"/api/downloads/entries/{mine}").status_code == 200
        # The owner downloading what Nora put in: still not a pickup (EC-3).
        assert _rows(mine) == []


def test_trans9_ac4_ac6_a_zip_counts_for_every_file_in_it_and_its_folders(client: TestClient,
                                                                          team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    fotos = new_folder(client, drawer, "Fotos")["id"]
    inner = new_folder(client, drawer, "Abend", fotos)["id"]
    first = put_in(client, drawer, "Hafen.jpg", b"1", fotos)
    second = put_in(client, drawer, "Boot.jpg", b"22", inner)
    alone = put_in(client, drawer, "Fähre.pdf", b"333")
    with new_client(team["ben"]) as ben:
        answer = ben.get(f"/api/downloads/drawers/{drawer}/zip?folder={fotos}")
        assert answer.status_code == 200 and answer.content[:2] == b"PK"
        assert _rows(first) == _rows(second) == [(team["ben"].id, False, False)]
        assert _rows(fotos) == _rows(inner) == [(team["ben"].id, False, True)]
        assert _rows(alone) == []
        column = _column(client, drawer)
        assert _names(column["Fotos"]) == ["Ben"] and column["Fotos"]["zip"] is True
        assert column["Fähre.pdf"] == {"people": [], "guests": 0, "zip": False}
        # A choice as a ZIP counts the same.
        ticket = ben.post(f"/api/drawers/{drawer}/zip", json={"ids": [alone]}).json()["url"]
        assert ben.get(ticket).status_code == 200
        assert _rows(alone) == [(team["ben"].id, False, False)]


def test_trans9_ec1_a_download_that_breaks_off_is_no_pickup(client: TestClient, team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    big = put_in(client, drawer, "gross.bin", b"x" * (3 * downloads.PIECE + 10))
    noted: list[object] = []
    # A single file: the generator closed after its first piece, as the server does when the browser goes away. The
    # piece handed out last is not known to have left: nothing went out for sure.
    parts = downloads.read(open(blobs.path_of(_blob(big)), "rb"), 0, 3 * downloads.PIECE + 10,  # noqa: SIM115
                           noted.append)
    next(parts)
    parts.close()
    # A ZIP: the same.
    whole = downloads.counted(iter([b"a", b"b"]), lambda: noted.append("zip"))
    next(whole)
    whole.close()
    assert noted == [0]
    rest = downloads.read(open(blobs.path_of(_blob(big)), "rb"), 0, 10, noted.append)  # noqa: SIM115
    assert list(rest) != []
    assert noted == [0, 10]
    # A range that ends before the end of the file is a part, not the file.
    with new_client(team["ben"]) as ben:
        assert ben.get(f"/api/downloads/entries/{big}", headers={"Range": "bytes=0-99"}).status_code == 206
        assert _rows(big) == []
        # A resumed download reaches the end: now it is complete.
        assert ben.get(f"/api/downloads/entries/{big}", headers={"Range": "bytes=100-"}).status_code == 206
        assert _rows(big) == [(team["ben"].id, False, False)]


def test_trans9_ec1_one_byte_at_the_end_is_no_pickup_the_whole_file_in_pieces_is(client: TestClient,
                                                                                  team: dict[str, Any]) -> None:
    """Only the whole file counts: ``bytes=-1`` or the last byte alone never, pieces from the first byte on once they
    reach the end (also when they come in a different cut, or overlap)."""
    drawer = team["drawer"]
    size = 5000
    data = bytes(range(256)) * 19 + b"z" * (size - 256 * 19)
    entry = put_in(client, drawer, "teile.bin", data)
    with new_client(team["ben"]) as ben:
        for asked in ("bytes=-1", f"bytes={size - 1}-", f"bytes={size - 1}-{size - 1}", "bytes=-4999"):
            answer = ben.get(f"/api/downloads/entries/{entry}", headers={"Range": asked})
            assert answer.status_code == 206, asked
        assert _rows(entry) == []
        # Pieces with a gap: the gap is missing, nothing counts.
        ben.get(f"/api/downloads/entries/{entry}", headers={"Range": "bytes=0-999"})
        ben.get(f"/api/downloads/entries/{entry}", headers={"Range": "bytes=2000-"})
        assert _rows(entry) == []
        # The gap filled, overlapping both sides: now the whole file went out.
        ben.get(f"/api/downloads/entries/{entry}", headers={"Range": "bytes=500-2499"})
        assert _rows(entry) == []
        ben.get(f"/api/downloads/entries/{entry}", headers={"Range": "bytes=2500-"})
        assert _rows(entry) == [(team["ben"].id, False, False)]
        # Done: what went out is forgotten, a lone last byte later does not count once more.
        with SessionLocal() as db:
            assert list(db.scalars(select(Delivery))) == []
            first = db.scalar(select(pickups.Pickup.at).where(pickups.Pickup.entry_id == entry))
        clock.shift(timedelta(minutes=5))
        ben.get(f"/api/downloads/entries/{entry}", headers={"Range": "bytes=-1"})
        with SessionLocal() as db:
            assert db.scalar(select(pickups.Pickup.at).where(pickups.Pickup.entry_id == entry)) == first


def _blob(entry_id: int) -> str:
    with SessionLocal() as db:
        row = db.get(pickups.Entry, entry_id)
        assert row is not None
        return row.blob


def _token(account: Account) -> str:
    with SessionLocal() as db:
        row = db.get(Account, account.id)
        assert row is not None
        return start_session(db, row, "127.0.0.1", "tests")


def test_trans9_ec1_ec10_a_real_download_broken_off_or_of_a_file_deleted_meanwhile_leaves_no_pickup(
        http_server: str, client: TestClient, team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    size = 24 * 1024 * 1024
    big = put_in(client, drawer, "gross.bin", b"y" * size)
    other = put_in(client, drawer, "weg.bin", b"z" * size)
    with httpx.Client(base_url=http_server, cookies={SESSION_COOKIE: _token(team["ben"])}, timeout=20) as ben:
        with ben.stream("GET", f"/api/downloads/entries/{big}") as stream:
            next(stream.iter_bytes())
        time.sleep(0.5)
        assert _rows(big) == []
        # EC-10: deleted while it is downloaded; the download runs to its end, no pickup stays behind.
        got = 0
        with ben.stream("GET", f"/api/downloads/entries/{other}") as stream:
            pieces = stream.iter_bytes()
            got += len(next(pieces))
            assert client.post(f"/api/drawers/{drawer}/entries/delete", json={"ids": [other]}).status_code == 200
            got += sum(len(piece) for piece in pieces)
        assert got == size
        assert _rows(other) == []
        assert client.get(f"/api/downloads/entries/{other}").status_code == 404


def test_trans9_ec1_a_real_download_broken_off_and_resumed_from_where_it_stopped_counts(
        http_server: str, client: TestClient, team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    size = 24 * 1024 * 1024
    entry = put_in(client, drawer, "film.mov", b"f" * size)
    with httpx.Client(base_url=http_server, cookies={SESSION_COOKIE: _token(team["ben"])}, timeout=20) as ben:
        got = 0
        with ben.stream("GET", f"/api/downloads/entries/{entry}") as stream:
            pieces = stream.iter_raw()
            while got < 3 * downloads.PIECE:
                got += len(next(pieces))
        upto = None
        for _ in range(100):
            with SessionLocal() as db:
                upto = db.scalar(select(Delivery.upto).where(Delivery.entry_id == entry))
            if upto:
                break
            time.sleep(0.05)
        assert _rows(entry) == []
        assert upto is not None and 0 < upto < size
        # The browser goes on from what it has; it never has more than what went out.
        start = min(got, upto)
        rest = ben.get(f"/api/downloads/entries/{entry}", headers={"Range": f"bytes={start}-"})
        assert rest.status_code == 206 and len(rest.content) == size - start
    # The real server counts once its generator ends, which can be a moment after the last byte reached the client
    # (seen on a slower CI runner): wait for it as for the delivery above, never longer than five seconds.
    for _ in range(100):
        if _rows(entry):
            break
        time.sleep(0.05)
    assert _rows(entry) == [(team["ben"].id, False, False)]


def test_trans9_ec4_ac7_of_trans5_a_preview_or_playing_a_video_is_no_pickup(client: TestClient,
                                                                            team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    film = put_in(client, drawer, "Strand.mp4", b"\x00\x00\x00\x18ftypmp42" + b"v" * 5000)
    with new_client(team["ben"]) as ben:
        assert ben.get(f"/api/previews/entries/{film}").json()["kind"] == "video"
        assert ben.get(f"/api/previews/entries/{film}/content", headers={"Range": "bytes=0-"}).status_code == 206
        assert len(ben.get(f"/api/previews/entries/{film}/content").content) == 5012
    assert _rows(film) == []


def test_trans9_ec8_two_downloads_at_the_same_moment_both_count(client: TestClient, team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    plan = put_in(client, drawer, "Reiseplan.pdf", b"p" * 2_000_000)
    clients = [new_client(team["ben"]), new_client(team["nora"])]
    results: list[int] = []

    def fetch(browser: TestClient) -> None:
        results.append(browser.get(f"/api/downloads/entries/{plan}").status_code)

    threads = [threading.Thread(target=fetch, args=(browser,)) for browser in clients]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    for browser in clients:
        browser.close()
    assert results == [200, 200]
    assert sorted(account for account, _guest, _zip in _rows(plan)) == sorted([team["ben"].id, team["nora"].id])


# --- Who sees it ------------------------------------------------------------------------------------------------------


def test_trans9_ac1_ac5_ac7_the_column_and_the_list_for_owner_and_editor_never_for_reading(
        client: TestClient, team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    plan = put_in(client, drawer, "Reiseplan.pdf", b"plan")
    ferry = put_in(client, drawer, "Fähre.pdf", b"ferry")
    with new_client(team["nora"]) as nora, new_client(team["ben"]) as ben:
        assert nora.get(f"/api/downloads/entries/{plan}").status_code == 200
        for viewer in (client, nora):
            column = _column(viewer, drawer)
            assert _names(column["Reiseplan.pdf"]) == ["Nora"]
            assert column["Fähre.pdf"]["people"] == []
            listed = viewer.get(f"/api/drawers/{drawer}/entries/{plan}/pickups").json()["pickups"]
            assert [(row["who"]["name"], row["guest"]) for row in listed] == [("Nora", False)]
            assert viewer.get(f"/api/drawers/{drawer}/entries/{ferry}/pickups").json() == {"pickups": []}
        # "Lesen" learns nothing of it: no column in the answer, the list refused.
        assert all("picked" not in row for row in ben.get(f"/api/drawers/{drawer}").json()["entries"])
        assert ben.get(f"/api/drawers/{drawer}/entries/{plan}/pickups").status_code == 403


def test_trans9_ac2_ec13_one_row_per_account_with_the_last_time_one_per_guest_visit(client: TestClient,
                                                                                    team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    plan = put_in(client, drawer, "Reiseplan.pdf", b"plan")
    with new_client(team["ben"]) as ben:
        for minutes in (0, 5, 5):
            clock.shift(timedelta(minutes=minutes))
            assert ben.get(f"/api/downloads/entries/{plan}").status_code == 200
    last = utcnow()
    with SessionLocal() as db:
        visits = [GuestVisit(drawer_id=drawer, key=f"visit-{number}") for number in range(2)]
        db.add_all(visits)
        db.commit()
        for visit in visits:
            assert pickups.by_guest(db, visit, [plan]) == 1
            assert pickups.by_guest(db, visit, [plan]) == 1
            assert visit.counted_at is not None
    listed = client.get(f"/api/drawers/{drawer}/entries/{plan}/pickups").json()["pickups"]
    assert [("Gast" if row["guest"] else row["who"]["name"]) for row in listed] == ["Gast", "Gast", "Ben"]
    assert listed[2]["at"].startswith(last.isoformat()[:16])
    column = _column(client, drawer)["Reiseplan.pdf"]
    assert _names(column) == ["Ben"] and column["guests"] == 2


def test_trans9_ec14_pickups_outlive_the_share_and_the_account(client: TestClient, team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    plan = put_in(client, drawer, "Reiseplan.pdf", b"plan")
    with new_client(team["nora"]) as nora, new_client(team["ben"]) as ben:
        nora.get(f"/api/downloads/entries/{plan}")
        ben.get(f"/api/downloads/entries/{plan}")
    assert client.delete(f"{SHARING}/{drawer}/people/{team['nora'].id}").status_code == 200
    with SessionLocal() as db:
        store = KontenStore(db)
        store.purge_account(team["ben"].id)
        db.commit()
    listed = client.get(f"/api/drawers/{drawer}/entries/{plan}/pickups").json()["pickups"]
    assert sorted((row["who"] or {"name": "gelöscht"})["name"] for row in listed) == ["Nora", "gelöscht"]
    assert sorted(str(name) for name in _names(_column(client, drawer)["Reiseplan.pdf"])) == ["None", "Nora"]


def test_trans9_ec10_pickups_go_with_their_file(client: TestClient, team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    plan = put_in(client, drawer, "Reiseplan.pdf", b"plan")
    with new_client(team["ben"]) as ben:
        ben.get(f"/api/downloads/entries/{plan}")
    assert _rows(plan) != []
    assert client.post(f"/api/drawers/{drawer}/entries/delete", json={"ids": [plan]}).status_code == 200
    with SessionLocal() as db:
        assert db.scalars(select(Pickup)).all() == []


# --- The mail ---------------------------------------------------------------------------------------------------------


def test_trans9_ac3_ec5_one_mail_for_the_first_pickups_of_a_window_switch_on(client: TestClient,
                                                                             team: dict[str, Any]) -> None:
    _mail_on()
    _switch(client, True)
    drawer = team["drawer"]
    files = [put_in(client, drawer, f"Foto {number:02}.jpg", b"f") for number in range(12)]
    with new_client(team["ben"]) as ben, new_client(team["nora"]) as nora:
        # Twelve pickups in five minutes: one mail.
        for number, entry in enumerate(files):
            if number % 3 == 0:
                clock.shift(timedelta(seconds=25))
            ben.get(f"/api/downloads/entries/{entry}")
        _later(9)
        assert _letters() == []
        _later(5)
        letters = _letters()
        assert len(letters) == 1
        mail = letters[0]
        assert mail["subject"] == "Ben hat 12 Dateien aus „Urlaub Kroatien“ abgeholt"
        assert "Ben hat in den letzten 15 Minuten 12 Dateien zum ersten Mal abgeholt:" in mail["text"]
        assert "- Foto 00.jpg · Ben" in mail["text"]
        assert "Du bekommst diese Mail, weil dir die Schublade gehört." in mail["text"]
        assert "https://trans.example.com/d/" in mail["text"]
        # EC-5: picked up again, by Ben and by Nora: no new mail.
        for entry in files:
            ben.get(f"/api/downloads/entries/{entry}")
            nora.get(f"/api/downloads/entries/{entry}")
        _later(16)
        assert len(_letters()) == 1


def test_trans9_ac3_twenty_lines_then_and_n_more_two_people_and_a_folder(client: TestClient,
                                                                        team: dict[str, Any]) -> None:
    _mail_on()
    _switch(client, True)
    drawer = team["drawer"]
    fotos = new_folder(client, drawer, "Fotos")["id"]
    for number in range(3):
        put_in(client, drawer, f"{number}.jpg", b"f", fotos)
    alone = [put_in(client, drawer, f"Datei {number:02}.txt", b"t") for number in range(22)]
    with new_client(team["ben"]) as ben, new_client(team["nora"]) as nora:
        assert ben.get(f"/api/downloads/drawers/{drawer}/zip?folder={fotos}").status_code == 200
        for entry in alone:
            nora.get(f"/api/downloads/entries/{entry}")
    _later(15)
    mail = _letters()[0]
    assert mail["subject"] == "Ben und Nora haben 25 Dateien aus „Urlaub Kroatien“ abgeholt"
    assert "- Fotos (Ordner, 3 Dateien) · Ben" in mail["text"]
    assert "- und 3 weitere" in mail["text"]
    assert mail["text"].count("\n- ") == 21


def test_trans9_ec6_no_mail_with_the_switch_off_from_the_start_or_without_a_mail_server(
        client: TestClient, team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    plan = put_in(client, drawer, "Reiseplan.pdf", b"plan")
    second = put_in(client, drawer, "Fähre.pdf", b"ferry")
    with new_client(team["ben"]) as ben:
        # No mail server: nothing, but the column shows it.
        _switch(client, True)
        ben.get(f"/api/downloads/entries/{plan}")
        _later(15)
        assert _letters() == []
        assert _names(_column(client, drawer)["Reiseplan.pdf"]) == ["Ben"]
        # A mail server, the switch as it starts (off).
        _mail_on()
        _switch(client, False)
        ben.get(f"/api/downloads/entries/{second}")
        _later(15)
        assert _letters() == []
        assert _names(_column(client, drawer)["Fähre.pdf"]) == ["Ben"]


def test_trans9_ec17_a_window_missed_while_off_mails_later_unless_the_drawer_ran_out(
        client: TestClient, team: dict[str, Any]) -> None:
    _mail_on()
    _switch(client, True)
    stays = team["drawer"]
    runs_out = make_drawer(client, "Kurz", days=0.02)["id"]
    _share(client, runs_out, team["ben"], "read")
    first = put_in(client, stays, "a.pdf", b"a")
    second = put_in(client, runs_out, "b.pdf", b"b")
    with new_client(team["ben"]) as ben:
        ben.get(f"/api/downloads/entries/{first}")
        ben.get(f"/api/downloads/entries/{second}")
    # The server was off past both windows and past the end of "Kurz": one mail, for the drawer that is still there.
    _later(60)
    letters = _letters()
    assert [mail["subject"] for mail in letters] == ["Ben hat 1 Datei aus „Urlaub Kroatien“ abgeholt"]


def test_trans9_ec11_names_with_markup_are_text_in_the_mail(client: TestClient, team: dict[str, Any]) -> None:
    _mail_on()
    _switch(client, True)
    with SessionLocal() as db:
        db.get(Account, team["ben"].id).display_name = "<img src=x onerror=alert(1)>"
        db.commit()
    plan = put_in(client, team["drawer"], "<b>plan.pdf", b"p")
    with new_client(team["ben"]) as ben:
        ben.get(f"/api/downloads/entries/{plan}")
    _later(15)
    mail = _letters()[0]
    assert "<img src=x" not in mail["html"] and "&lt;img src=x onerror=alert(1)&gt;" in mail["html"]
    assert "&lt;b&gt;plan.pdf" in mail["html"]


def test_trans4_ac4_trans9_a_range_that_names_the_last_byte_itself_is_the_whole_file(client: TestClient,
                                                                                       team: dict[str, Any]) -> None:
    """``bytes=0-<size - 1>`` (a download manager asking for everything in one explicit range) is the file."""
    drawer = team["drawer"]
    data = b"%PDF-1.4 " + b"x" * 991
    entry = put_in(client, drawer, "ganz.pdf", data)
    with new_client(team["ben"]) as ben:
        answer = ben.get(f"/api/downloads/entries/{entry}", headers={"Range": f"bytes=0-{len(data) - 1}"})
        assert answer.status_code == 206 and answer.content == data
        assert answer.headers["Content-Range"] == f"bytes 0-{len(data) - 1}/{len(data)}"
    assert _rows(entry) == [(team["ben"].id, False, False)]
    # One byte short of it is not.
    other = put_in(client, drawer, "fast.pdf", data)
    with new_client(team["ben"]) as ben:
        ben.get(f"/api/downloads/entries/{other}", headers={"Range": f"bytes=0-{len(data) - 2}"})
    assert _rows(other) == []
