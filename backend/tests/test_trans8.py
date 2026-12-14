"""TRANS-8, new files and the bundled mail, on the server's side: "Neu" for everybody who sees a drawer but the one who
put the file in (AC-1, AC-5, EC-4), seen by downloading, a ZIP or "Alle als gesehen markieren" (AC-2, AC-6, EC-3),
the window of 15 minutes and its mail (AC-3, AC-4, AC-7, AC-10, EC-1, EC-2, EC-5, EC-8, EC-9, EC-10) and the pages
that hear of a change (AC-9). The page's side is ``frontend/src/trans8.test.tsx``."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import clock
from app.db import SessionLocal
from app.main import app
from app.models import Account
from app.models_accounts import MailOutbox
from app.models_drawers import Drawer
from app.security import SESSION_COOKIE, start_session
from app.services import live, news, settings_service

from .conftest import make_account, new_client
from .drawer_helpers import make_drawer, new_folder, put_in, send, start_upload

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
    return [row for row in rows if row["kind"] == "news"]


def _share(owner: TestClient, drawer_id: int, account: Account, level: str) -> None:
    answer = owner.put(f"{SHARING}/{drawer_id}/people/{account.id}", json={"level": level},
                       headers={"X-Nextrans-Share-Mail": "off"})
    assert answer.status_code == 200, answer.text


def _new(client: TestClient, drawer_id: int) -> dict[str, Any]:
    body = client.get(f"/api/drawers/{drawer_id}").json()
    return {"count": body["new"], "people": [row and row["name"] for row in body["new_by"]],
            "names": sorted(row["name"] for row in body["entries"] if row["new"])}


def _counts(client: TestClient) -> dict[int, int]:
    body = client.get("/api/drawers").json()
    return {row["id"]: row["new"] for row in body["own"] + body["shared"]}


def _later(minutes: float) -> None:
    clock.shift(timedelta(minutes=minutes))
    with SessionLocal() as db:
        news.send_due(db)


@pytest.fixture
def team(client: TestClient, operator: Account) -> dict[str, Any]:
    """The owner (tester) with "Urlaub Kroatien", Anna reading, Ben editing."""
    drawer = make_drawer(client)
    anna, ben = make_account("anna"), make_account("ben")
    _share(client, drawer["id"], anna, "read")
    _share(client, drawer["id"], ben, "edit")
    return {"drawer": drawer["id"], "anna": anna, "ben": ben}


# --- "Neu" ------------------------------------------------------------------------------------------------------------


def test_trans8_ac1_ac5_new_for_everybody_who_sees_it_but_the_one_who_put_it_in(client: TestClient,
                                                                               team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    with new_client(team["anna"]) as anna, new_client(team["ben"]) as ben:
        put_in(ben, drawer, "von-ben.jpg", b"1234")
        assert _new(client, drawer) == {"count": 1, "people": ["Ben"], "names": ["von-ben.jpg"]}
        assert _new(anna, drawer) == {"count": 1, "people": ["Ben"], "names": ["von-ben.jpg"]}
        assert _new(ben, drawer)["count"] == 0
        put_in(client, drawer, "vom-besitzer.pdf", b"12")
        assert _new(client, drawer)["names"] == ["von-ben.jpg"]
        assert _new(anna, drawer)["names"] == ["vom-besitzer.pdf", "von-ben.jpg"]
        assert _new(ben, drawer) == {"count": 1, "people": ["Tester"], "names": ["vom-besitzer.pdf"]}
        # The numbers of the sidebar (the page shows them for shared drawers only).
        assert _counts(anna) == {drawer: 2}
        assert _counts(client) == {drawer: 1}
        # A folder is no file: nothing new.
        new_folder(ben, drawer, "Fotos")
        assert _new(anna, drawer)["count"] == 2


def test_trans8_ec4_a_file_on_its_way_in_is_new_only_once_it_is_in(client: TestClient, team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    with new_client(team["anna"]) as anna, new_client(team["ben"]) as ben:
        started = start_upload(ben, drawer, "gross.bin", 10)
        send(ben, started.headers["Location"], b"12345")
        assert _new(anna, drawer)["count"] == 0
        ben.delete(started.headers["Location"])
        assert _new(anna, drawer)["count"] == 0
        put_in(ben, drawer, "leer.txt", b"")
        assert _new(anna, drawer)["names"] == ["leer.txt"]


def test_trans8_ac2_ec3_downloading_a_file_or_a_zip_sees_it_for_every_page_of_the_person(
        client: TestClient, team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    with new_client(team["ben"]) as ben, new_client(team["anna"]) as first, new_client(team["anna"]) as second:
        one = put_in(ben, drawer, "a.txt", b"a")
        folder = new_folder(ben, drawer, "Fotos")
        put_in(ben, drawer, "b.jpg", b"b", folder=folder["id"])
        put_in(ben, drawer, "c.jpg", b"c", folder=folder["id"])
        put_in(ben, drawer, "d.txt", b"d")
        assert first.get(f"/api/downloads/entries/{one}").status_code == 200
        assert _new(second, drawer)["names"] == ["b.jpg", "c.jpg", "d.txt"]
        assert first.get(f"/api/downloads/drawers/{drawer}/zip", params={"folder": folder["id"]}).status_code == 200
        assert _new(second, drawer)["names"] == ["d.txt"]
        # The owner still has all four new: seeing is per person.
        assert _new(client, drawer)["count"] == 4
        ticket = client.post(f"/api/drawers/{drawer}/zip", json={"ids": [folder["id"]]}).json()["url"]
        assert client.get(ticket).status_code == 200
        assert _new(client, drawer)["names"] == ["a.txt", "d.txt"]
        assert client.get(f"/api/downloads/drawers/{drawer}/zip").status_code == 200
        assert _new(client, drawer)["count"] == 0


def test_trans8_ac6_all_seen_and_who_the_bar_names(client: TestClient, team: dict[str, Any]) -> None:
    drawer = team["drawer"]
    carla = make_account("carla")
    _share(client, drawer, carla, "edit")
    with new_client(team["ben"]) as ben, new_client(carla) as hers, new_client(team["anna"]) as anna:
        put_in(ben, drawer, "1.txt", b"1")
        put_in(hers, drawer, "2.txt", b"2")
        put_in(ben, drawer, "3.txt", b"3")
        assert _new(anna, drawer)["people"] == ["Ben", "Carla"]
        put_in(client, drawer, "4.txt", b"4")
        assert _new(anna, drawer) == {"count": 4, "people": ["Ben", "Carla", "Tester"],
                                      "names": ["1.txt", "2.txt", "3.txt", "4.txt"]}
        assert anna.post(f"/api/drawers/{drawer}/seen").status_code == 204
        assert _new(anna, drawer)["count"] == 0
        assert _counts(anna) == {drawer: 0}
        assert _new(client, drawer)["count"] == 3
    stranger = make_account("fremd")
    with new_client(stranger) as theirs:
        assert theirs.post(f"/api/drawers/{drawer}/seen").status_code == 404


# --- The bundled mail -------------------------------------------------------------------------------------------------


def test_trans8_ac3_ac7_ac10_one_mail_per_person_after_the_window_with_its_own_footer(
        client: TestClient, team: dict[str, Any]) -> None:
    _mail_on()
    drawer = team["drawer"]
    with new_client(team["ben"]) as ben:
        put_in(ben, drawer, "IMG_0412.jpg", b"x" * 2048)
        _later(10)
        put_in(ben, drawer, "Plan.pdf", b"x" * 10)
        _later(4)
        put_in(ben, drawer, "Liste.txt", b"x")
        assert _letters() == []
        _later(1.5)
        # Minute 16: a new window.
        put_in(ben, drawer, "Spaet.txt", b"x")
        _later(0.1)
    letters = {letter["to"]: letter for letter in _letters()}
    assert sorted(letters) == ["anna@example.com", "tester@example.com"]
    anna = letters["anna@example.com"]
    assert anna["subject"] == "Ben hat 3 Dateien in „Urlaub Kroatien“ gelegt"
    assert "Neues in „Urlaub Kroatien“" in anna["html"]
    assert "Ben hat in den letzten 15 Minuten 3 Dateien abgelegt:" in anna["text"]
    assert "- IMG_0412.jpg · 2 KB" in anna["text"]
    assert "Spaet.txt" not in anna["text"]
    assert "Die Schublade läuft am " in anna["text"]
    assert f"https://trans.example.com/d/{drawer}" in anna["text"]
    assert "Schublade öffnen" in anna["html"]
    assert "weil Tester die Schublade mit dir teilt. Mehrere neue Dateien kommen gebündelt" in anna["text"]
    assert "weil dir die Schublade gehört. Mehrere neue Dateien" in letters["tester@example.com"]["text"]
    _later(15)
    assert [letter["subject"] for letter in _letters()][2:] == ["Ben hat 1 Datei in „Urlaub Kroatien“ gelegt"] * 2


def test_trans8_ac7_two_and_three_people_and_a_long_list(client: TestClient, team: dict[str, Any]) -> None:
    _mail_on()
    drawer = team["drawer"]
    carla = make_account("carla")
    _share(client, drawer, carla, "edit")
    with new_client(team["ben"]) as ben, new_client(carla) as hers:
        put_in(hers, drawer, "a.txt", b"a")
        put_in(ben, drawer, "b.txt", b"b")
        _later(16)
        to_anna = next(letter for letter in _letters() if letter["to"] == "anna@example.com")
        assert to_anna["subject"] == "Carla und Ben haben 2 Dateien in „Urlaub Kroatien“ gelegt"
        assert "Carla und Ben haben in den letzten 15 Minuten 2 Dateien abgelegt:" in to_anna["text"]
        put_in(hers, drawer, "c.txt", b"c")
        put_in(ben, drawer, "d.txt", b"d")
        put_in(client, drawer, "e.txt", b"e")
        folder = new_folder(ben, drawer, "Fotos")
        for number in range(18):
            put_in(ben, drawer, f"{number}.jpg", b"j", folder=folder["id"])
        for number in range(21):
            put_in(ben, drawer, f"lose-{number:02}.txt", b"l")
        _later(16)
    to_anna = [letter for letter in _letters() if letter["to"] == "anna@example.com"][-1]
    assert to_anna["subject"] == "3 Personen haben 42 Dateien in „Urlaub Kroatien“ gelegt"
    listed = [line[2:] for line in to_anna["text"].split("\n") if line.startswith("- ")]
    assert listed[:4] == ["c.txt · 1 B", "d.txt · 1 B", "e.txt · 1 B", "Fotos (Ordner, 18 Dateien)"]
    assert len(listed) == 21
    assert listed[-1] == "und 5 weitere"


def test_trans8_ac4_the_switch_off_sends_no_mail_and_new_stays(client: TestClient, team: dict[str, Any]) -> None:
    _mail_on()
    drawer = team["drawer"]
    with new_client(team["anna"]) as anna, new_client(team["ben"]) as ben:
        assert anna.get("/api/me/notices").json()["new_files"] is True
        anna.put("/api/me/notices", json={"new_files": False})
        put_in(ben, drawer, "a.txt", b"a")
        _later(16)
        assert [letter["to"] for letter in _letters()] == ["tester@example.com"]
        assert _new(anna, drawer)["count"] == 1


def test_trans8_ec1_ec2_deleted_or_seen_before_the_mail_counts_not_and_nothing_left_no_mail(
        client: TestClient, team: dict[str, Any]) -> None:
    _mail_on()
    drawer = team["drawer"]
    with new_client(team["anna"]) as anna, new_client(team["ben"]) as ben:
        first = put_in(ben, drawer, "weg.txt", b"a")
        second = put_in(ben, drawer, "gesehen.txt", b"b")
        put_in(ben, drawer, "bleibt.txt", b"c")
        ben.post(f"/api/drawers/{drawer}/entries/delete", json={"ids": [first]})
        anna.get(f"/api/downloads/entries/{second}")
        client.post(f"/api/drawers/{drawer}/seen")
        _later(16)
    assert [(letter["to"], letter["subject"]) for letter in _letters()] == [
        ("anna@example.com", "Ben hat 1 Datei in „Urlaub Kroatien“ gelegt")]


def test_trans8_ec5_no_mail_after_taking_back_leaving_or_the_end_of_the_drawer(client: TestClient,
                                                                             team: dict[str, Any]) -> None:
    _mail_on()
    drawer = team["drawer"]
    with new_client(team["anna"]) as anna, new_client(team["ben"]) as ben:
        put_in(client, drawer, "a.txt", b"a")
        client.delete(f"{SHARING}/{drawer}/people/{team['anna'].id}")
        ben.delete(f"{SHARING}/{drawer}/people/{team['ben'].id}")
        _later(16)
        assert _letters() == []
        _share(client, drawer, team["anna"], "read")
        assert _new(anna, drawer)["count"] == 0
    soon = client.post("/api/drawers", json={"name": "Bald",
                                             "expires_at": (clock.now() + timedelta(minutes=10)).isoformat()}).json()
    _share(client, soon["id"], team["anna"], "read")
    put_in(client, soon["id"], "b.txt", b"b")
    _later(16)
    assert _letters() == []


def test_trans8_ec8_the_expiry_in_the_mail_is_on_the_recipients_clock(client: TestClient,
                                                                      team: dict[str, Any]) -> None:
    _mail_on()
    drawer = team["drawer"]
    with SessionLocal() as db:
        moment = db.get(Drawer, drawer).expires_at
    client.put("/api/me/zone", json={"zone": "Europe/Berlin"})
    with new_client(team["anna"]) as anna, new_client(team["ben"]) as ben:
        anna.put("/api/me/zone", json={"zone": "Asia/Tokyo"})
        put_in(ben, drawer, "a.txt", b"a")
        _later(16)
    from app.services import texts

    tokyo = texts.zone("Asia/Tokyo")
    to_anna = next(letter for letter in _letters() if letter["to"] == "anna@example.com")
    assert (f"Die Schublade läuft am {texts.day(moment, 'de', tokyo)} um {texts.time_of_day(moment, tokyo)} ab."
            in to_anna["text"])


def test_trans8_ec9_a_window_that_ended_while_the_server_was_off_mails_later_while_the_drawer_is_there(
        client: TestClient, team: dict[str, Any]) -> None:
    _mail_on()
    drawer = team["drawer"]
    with new_client(team["ben"]) as ben:
        put_in(ben, drawer, "a.txt", b"a")
        _later(180)
        assert len(_letters()) == 2
        put_in(ben, drawer, "b.txt", b"b")
        # Off past the drawer's end: it ran out, nothing goes.
        clock.shift(timedelta(days=8))
        with SessionLocal() as db:
            news.send_due(db)
    assert len(_letters()) == 2


def test_trans8_ec10_two_drawers_in_one_window_two_mails(client: TestClient, team: dict[str, Any]) -> None:
    _mail_on()
    other = make_drawer(client, "Steuer 2026")
    _share(client, other["id"], team["anna"], "read")
    put_in(client, team["drawer"], "a.txt", b"a")
    put_in(client, other["id"], "b.txt", b"b")
    _later(16)
    assert sorted(letter["subject"] for letter in _letters() if letter["to"] == "anna@example.com") == [
        "Tester hat 1 Datei in „Steuer 2026“ gelegt", "Tester hat 1 Datei in „Urlaub Kroatien“ gelegt"]


def test_trans8_ec7_names_with_markup_stay_text_in_the_mail(client: TestClient, team: dict[str, Any]) -> None:
    _mail_on()
    drawer = team["drawer"]
    odd = "<img src=x onerror=alert(1)> 🎉.jpg"
    put_in(client, drawer, odd, b"a")
    _later(16)
    letter = next(letter for letter in _letters() if letter["to"] == "anna@example.com")
    assert "<img src=x" not in letter["html"]
    assert "&lt;img src=x onerror=alert(1)&gt; 🎉.jpg" in letter["html"]
    assert f"- {odd} · 1 B" in letter["text"]


# --- Pages that hear of it ---------------------------------------------------------------------------------------------


def test_trans8_ac9_every_page_of_who_sees_the_drawer_hears_of_a_change(client: TestClient, team: dict[str, Any],
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    heard: list[set[int]] = []
    monkeypatch.setattr(live, "notify", lambda accounts, message="changed": heard.append(set(accounts)))
    drawer, anna, ben = team["drawer"], team["anna"], team["ben"]
    owner = client.get("/api/auth/me").json()["id"]
    everybody = {owner, anna.id, ben.id}
    with new_client(ben) as his, new_client(anna) as hers:
        heard.clear()
        put_in(his, drawer, "a.txt", b"a")
        assert everybody in heard
        heard.clear()
        hers.post(f"/api/drawers/{drawer}/seen")
        assert heard == [{anna.id}]
        heard.clear()
        client.patch(f"/api/drawers/{drawer}", json={"name": "Neu"})
        assert heard == [everybody]
        heard.clear()
        client.delete(f"{SHARING}/{drawer}/people/{anna.id}")
        assert heard and all(anna.id in accounts for accounts in heard)
        heard.clear()
        client.delete(f"/api/drawers/{drawer}")
        assert heard == [{owner, ben.id}]


@pytest.fixture(scope="module")
def http_server() -> Iterator[str]:
    """A real server in a thread: the test client cannot read a stream that never ends (as in nextime)."""
    running = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    for _ in range(500):
        if running.started:
            break
        time.sleep(0.01)
    yield f"http://127.0.0.1:{running.servers[0].sockets[0].getsockname()[1]}"
    running.should_exit = True
    thread.join(10)


def test_trans8_ac9_the_open_page_of_the_other_person_hears_changed_over_its_stream(
        http_server: str, client: TestClient, team: dict[str, Any]) -> None:
    anna = team["anna"]
    with SessionLocal() as db:
        row = db.get(Account, anna.id)
        assert row is not None
        token = start_session(db, row, "127.0.0.1", "tests")
    lines: list[str] = []
    with httpx.Client(base_url=http_server, cookies={SESSION_COOKIE: token}, timeout=10) as browser, \
            browser.stream("GET", "/api/live") as stream:
        assert stream.headers["content-type"].startswith("text/event-stream")
        reader = stream.iter_lines()
        lines.append(next(reader))
        for _ in range(200):
            if live.listening(anna.id):
                break
            time.sleep(0.01)
        put_in(client, team["drawer"], "neu.txt", b"n")
        for line in reader:
            lines.append(line)
            if line.startswith("event:"):
                break
    assert "event: changed" in lines
    with httpx.Client(base_url=http_server, timeout=10) as stranger:
        assert stranger.get("/api/live").status_code == 401
