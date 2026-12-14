"""TRANS-10, the link for guests, on the server's side: making, password, limit and revoking only by the owner (AC-1,
AC-5, AC-13, EC-6, EC-12, EC-15, EC-16); what a guest sees and may not (AC-2 to AC-4, AC-7, EC-3, EC-5, EC-11); a
visit as one pickup (AC-9, EC-7, EC-8, EC-18, EC-19); robots (EC-4); guessing (EC-1); running out, deleting and the
operator's switch (EC-2, EC-9, EC-20, EC-21); the address for guests answers only the guest pages (AC-7, EC-10); a
big drawer (EC-17). The page's side is ``frontend/src/trans10.test.tsx``."""

from __future__ import annotations

import io
import os
import threading
import time
import zipfile
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import clock, guest_host
from app.db import SessionLocal
from app.main import app
from app.models import Account, utcnow
from app.models_drawers import DrawerLink, GuestVisit, Pickup
from app.services import blobs, expiry, guest_links, guests, settings_service
from app.vendor.nexkonten.brake import BRAKE

from .conftest import PASSWORD, TAB, make_account, new_client
from .drawer_helpers import make_drawer, new_folder, put_in

GUEST_URL = "https://abholen.example.com"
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


def guest(agent: dict[str, str] | None = None) -> TestClient:
    """A browser without an account."""
    return TestClient(app, base_url="http://testserver", headers={**TAB, **(agent or BROWSER)})


def make_link(client: TestClient, drawer_id: int) -> str:
    answer = client.post(f"/api/drawers/{drawer_id}/guest-link")
    assert answer.status_code == 200, answer.text
    url = answer.json()["link"]["url"]
    assert url.startswith(f"{GUEST_URL}/g/")
    return url.rsplit("/", 1)[1]


def visit(browser: TestClient, token: str, key: str = "", password: str | None = None) -> Any:
    body: dict[str, Any] = {"key": key}
    if password is not None:
        body["password"] = password
    return browser.post(f"/api/g/{token}/visit", json=body)


def opened(browser: TestClient, token: str, key: str = "", password: str | None = None) -> dict[str, Any]:
    answer = visit(browser, token, key, password)
    assert answer.status_code == 200, answer.text
    return answer.json()


def kh(key: str) -> dict[str, str]:
    """The header the page names its visit in."""
    return {"X-Nextrans-Guest": key}


def at(key: str) -> str:
    """The ticket of the visit with ``key`` for an address, as the page gets it (``t=``)."""
    with SessionLocal() as db:
        visit = db.scalar(select(GuestVisit).where(GuestVisit.key == guests.key_hash(key)))
        assert visit is not None
        return f"t={guests.ticket(visit.id)}"


def options(client: TestClient, drawer_id: int, **values: Any) -> Any:
    return client.patch(f"/api/drawers/{drawer_id}/guest-link", json=values)


def _visits() -> list[GuestVisit]:
    with SessionLocal() as db:
        rows = list(db.scalars(select(GuestVisit).order_by(GuestVisit.id)))
        for row in rows:
            db.expunge(row)
    return rows


@pytest.fixture
def shelf(client: TestClient, operator: Account) -> dict[str, Any]:
    drawer = make_drawer(client)
    fotos = new_folder(client, drawer["id"], "Fotos")["id"]
    first = put_in(client, drawer["id"], "Hafen.jpg", b"\xff\xd8\xff" + b"1" * 50, fotos)
    plan = put_in(client, drawer["id"], "Reiseplan.pdf", b"%PDF-1.4 plan")
    return {"drawer": drawer["id"], "fotos": fotos, "first": first, "plan": plan}


# --- The owner --------------------------------------------------------------------------------------------------------


def test_trans10_ac1_ac8_ec15_one_link_per_drawer_however_often_it_is_made(client: TestClient,
                                                                          shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    assert client.get(f"/api/drawers/{drawer}/guest-link").json() == {"allowed": True, "https": True, "link": None}
    token = make_link(client, drawer)
    # A second click, a second window: the same link, the same address.
    assert make_link(client, drawer) == token
    with SessionLocal() as db:
        assert len(list(db.scalars(select(DrawerLink)))) == 1
    link = client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]
    assert link == {"url": f"{GUEST_URL}/g/{token}", "readable": True, "password": False, "limit": None, "picked": 0,
                    "used_up": False, "until": None}
    # 192 random bits: 32 characters of base64url.
    assert len(token) == 32
    head = client.get(f"/api/drawers/{drawer}").json()
    assert head["guest_link"] is True
    assert head["guest_link_state"] == {"limit": None, "picked": 0, "used_up": False, "allowed": True}


def test_trans10_ac8_the_module_dialog_never_offers_the_link(client: TestClient, shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    dialog = client.get(f"/api/sharing/drawer/{drawer}").json()
    assert dialog["guest"]["offered"] is False
    refused = client.put(f"/api/sharing/drawer/{drawer}/guest-link", json={"expires_on": None})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "share_guest_not_offered"


def test_trans10_ac5_ec6_revoked_the_address_stops_at_once_and_a_new_link_gets_a_new_one(
        client: TestClient, shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    token = make_link(client, drawer)
    with guest() as browser:
        key = opened(browser, token)["key"]
        assert client.delete(f"/api/drawers/{drawer}/guest-link").status_code == 204
        gone = visit(browser, token, key)
        assert gone.status_code == 404 and gone.json()["detail"]["code"] == "guest_gone"
        assert "name" not in gone.json()["detail"]
        assert browser.get(f"/api/g/{token}/files/{shelf['plan']}?{at(key)}").status_code == 404
        again = make_link(client, drawer)
        assert again != token
        assert visit(browser, token).status_code == 404
        # The old tab's key belongs to the old link: a new visit of the new one.
        fresh = opened(browser, again, key)
        assert fresh["key"] != key


def test_trans10_ec12_ac13_password_and_limit_hold_at_once_and_wrong_values_are_refused(
        client: TestClient, shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    token = make_link(client, drawer)
    for wrong in ({"password": ""}, {"password": "   "}, {"limit": 0}, {"limit": -1}, {"limit": 1.5},
                  {"limit": "3"}, {"limit": True}):
        answer = options(client, drawer, **wrong)
        assert answer.status_code == 422, wrong
    with guest() as browser:
        key = opened(browser, token)["key"]
        assert options(client, drawer, password="Sommer 2026").json()["link"]["password"] is True
        # Set after the guest opened the page: asked at once (AC-13).
        asked = visit(browser, token, key)
        assert asked.status_code == 401 and asked.json()["detail"]["code"] == "guest_password"
        assert browser.get(f"/api/g/{token}", headers=kh(key)).status_code == 403
        back = opened(browser, token, key, "Sommer 2026")
        assert back["key"] == key
        # Taken away: open for everybody again.
        assert options(client, drawer, password=None).json()["link"]["password"] is False
        assert opened(browser, token)["name"] == "Urlaub Kroatien"
        assert options(client, drawer, limit=3).json()["link"]["limit"] == 3
        assert options(client, drawer, limit=None).json()["link"]["limit"] is None


def test_trans10_ec16_ac14_only_the_owner_makes_changes_or_revokes_and_only_with_https(
        client: TestClient, shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    nora, ben = make_account("nora"), make_account("ben")
    for person, level in ((nora, "edit"), (ben, "read")):
        assert client.put(f"/api/sharing/drawer/{drawer}/people/{person.id}", json={"level": level},
                          headers={"X-Nextrans-Share-Mail": "off"}).status_code == 200
    token = make_link(client, drawer)
    for person in (nora, ben):
        with new_client(person) as other:
            assert other.get(f"/api/drawers/{drawer}").json()["guest_link_state"] is None
            for answer in (other.get(f"/api/drawers/{drawer}/guest-link"),
                           other.post(f"/api/drawers/{drawer}/guest-link"),
                           other.patch(f"/api/drawers/{drawer}/guest-link", json={"limit": 1}),
                           other.delete(f"/api/drawers/{drawer}/guest-link")):
                assert answer.status_code == 403 and answer.json()["detail"]["code"] == "owner_only"
    with guest() as browser:
        assert opened(browser, token)["limit"] is None
    # No address for guests, the normal one only http: nothing is made (AC-14).
    with SessionLocal() as db:
        settings_service.save(db, {"guest_url": ""})
    assert client.delete(f"/api/drawers/{drawer}/guest-link").status_code == 204
    assert client.get(f"/api/drawers/{drawer}/guest-link").json()["https"] is False
    refused = client.post(f"/api/drawers/{drawer}/guest-link")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "guest_needs_https"
    with SessionLocal() as db:
        settings_service.save(db, {"public_url": "https://trans.example.com"})
    answer = client.post(f"/api/drawers/{drawer}/guest-link")
    assert answer.json()["link"]["url"].startswith("https://trans.example.com/g/")


# --- The guest --------------------------------------------------------------------------------------------------------


def test_trans10_ac2_ec3_ec11_the_page_shows_the_drawer_without_who_put_what_in(client: TestClient,
                                                                               shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    token = make_link(client, drawer)
    with guest() as browser:
        page = opened(browser, token)
        assert page["name"] == "Urlaub Kroatien" and page["owner"]["name"] == "Tester"
        assert page["limit"] is None and page["picked"] == 0 and page["counted"] is False
        assert sorted(row["name"] for row in page["entries"]) == ["Fotos", "Hafen.jpg", "Reiseplan.pdf"]
        for row in page["entries"]:
            assert set(row) == {"id", "parent_id", "kind", "name", "size", "created_at", "missing", "stamp"}
        # Put in after the link was made, and deleted: the guest sees both (EC-3).
        odd = put_in(client, drawer, "<img src=x onerror=alert(1)>\n🎉.txt".replace("\n", " "), b"x")
        assert client.post(f"/api/drawers/{drawer}/entries/delete",
                           json={"ids": [shelf["plan"]]}).status_code in (200, 204)
        again = browser.get(f"/api/g/{token}", headers=kh(page['key'])).json()
        names = sorted(row["name"] for row in again["entries"])
        assert names == ["<img src=x onerror=alert(1)> 🎉.txt", "Fotos", "Hafen.jpg"]
        assert browser.get(f"/api/g/{token}/files/{odd}?{at(page['key'])}").content == b"x"


def test_trans10_ac3_ec1_a_password_first_and_guessing_is_braked(client: TestClient, shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    token = make_link(client, drawer)
    options(client, drawer, password="Sommer 2026")
    with guest() as browser:
        asked = visit(browser, token)
        assert asked.status_code == 401
        assert asked.json()["detail"]["code"] == "guest_password"
        assert asked.json()["detail"]["owner"]["name"] == "Tester"
        assert "name" not in asked.json()["detail"] and "entries" not in asked.json()
        wrong = visit(browser, token, password="Winter")
        assert wrong.status_code == 401 and wrong.json()["detail"]["code"] == "guest_password_wrong"
        # 100 wrong ones in a row: braked long before the end, and the right one waits too.
        codes = [visit(browser, token, password=f"falsch {number}").status_code for number in range(100)]
        assert codes.count(429) >= 90
        braked = visit(browser, token, password="Sommer 2026")
        assert braked.status_code == 429 and int(braked.headers["Retry-After"]) >= 1
        assert braked.json()["detail"]["code"] == "too_many_attempts"
    BRAKE.forget()
    with guest() as browser:
        assert opened(browser, token, password="Sommer 2026")["name"] == "Urlaub Kroatien"


def test_trans10_ec1_the_brake_holds_per_link_for_every_sender(client: TestClient, shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    token = make_link(client, drawer)
    options(client, drawer, password="Sommer 2026")
    answers = []
    for number in range(8):
        # Another sender every time (a botnet): the link's own count brakes.
        with guest() as browser:
            answers.append(browser.post(f"/api/g/{token}/visit", json={"password": f"falsch {number}"},
                                        headers={"X-Forwarded-For": f"203.0.113.{number}"}).status_code)
    assert 429 in answers


def test_trans10_ac4_ac9_ec7_ec18_a_visit_is_one_pickup_and_the_limit_uses_the_link_up(
        client: TestClient, shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    token = make_link(client, drawer)
    options(client, drawer, limit=2)
    with guest() as first, guest() as second, guest() as third:
        one = opened(first, token)
        assert one["limit"] == 2 and one["picked"] == 0
        assert first.get(f"/api/g/{token}/files/{shelf['plan']}?{at(one['key'])}").content == b"%PDF-1.4 plan"
        # Several files in one visit, and reloading in the same tab: still one pickup (EC-7, EC-18).
        assert first.get(f"/api/g/{token}/files/{shelf['first']}?{at(one['key'])}").status_code == 200
        again = opened(first, token, one["key"])
        assert again["key"] == one["key"] and again["picked"] == 1 and again["counted"] is True
        two = opened(second, token)
        assert second.get(f"/api/g/{token}/zip?{at(two['key'])}").content[:2] == b"PK"
        state = client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]
        assert state["picked"] == 2 and state["used_up"] is True
        assert client.get(f"/api/drawers/{drawer}").json()["guest_link_state"]["picked"] == 2
        # A new visit: used up (AC-4), with the drawer's name, the owner and the limit.
        used = visit(third, token)
        assert used.status_code == 410
        assert used.json()["detail"]["code"] == "guest_used_up"
        assert used.json()["detail"]["name"] == "Urlaub Kroatien" and used.json()["detail"]["limit"] == 2
        # The visits that counted go on downloading (EC-7).
        assert first.get(f"/api/g/{token}/files/{shelf['plan']}?{at(one['key'])}").status_code == 200
        assert opened(second, token, two["key"])["counted"] is True
        # A tab that came without a key cannot ride on another's visit.
        assert third.get(f"/api/g/{token}/files/{shelf['plan']}").status_code == 403
    with SessionLocal() as db:
        guests_rows = [row for row in db.scalars(select(Pickup).where(Pickup.guest.is_(True)))]
        assert {row.visit_id for row in guests_rows} == {visit.id for visit in _visits()[:2]}


def test_trans10_ac13_a_limit_at_or_below_the_count_uses_the_link_up_and_raising_it_opens_it(
        client: TestClient, shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    token = make_link(client, drawer)
    options(client, drawer, limit=3)
    for _ in range(2):
        with guest() as browser:
            page = opened(browser, token)
            assert browser.get(f"/api/g/{token}/files/{shelf['plan']}?{at(page['key'])}").status_code == 200
    assert options(client, drawer, limit=2).json()["link"]["used_up"] is True
    with guest() as browser:
        assert visit(browser, token).status_code == 410
    assert options(client, drawer, limit=3).json()["link"]["used_up"] is False
    with guest() as browser:
        assert opened(browser, token)["picked"] == 2


def test_trans10_ec8_ec19_previews_and_a_broken_download_use_nothing_up(client: TestClient,
                                                                       shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    token = make_link(client, drawer)
    options(client, drawer, limit=1)
    with guest() as browser:
        key = opened(browser, token)["key"]
        about = browser.get(f"/api/g/{token}/previews/{shelf['plan']}", headers=kh(key)).json()
        # What the viewer fetches by itself carries a ticket, never the key (F7).
        assert about["kind"] == "pdf" and "t=" in about["content"] and key not in about["content"]
        assert browser.get(about["content"]).status_code == 200
        assert browser.get(f"/api/g/{token}/files/{shelf['plan']}?{at(key)}",
                           headers={"Range": "bytes=0-3"}).status_code == 206
        assert browser.get(f"/api/g/{token}/previews/{shelf['plan']}").status_code == 403
    assert client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]["picked"] == 0
    with SessionLocal() as db:
        assert list(db.scalars(select(Pickup))) == []
    with guest() as browser:
        assert opened(browser, token)["picked"] == 0


ROBOTS = ["WhatsApp/2.23.20.0 A", "TelegramBot (like TwitterBot)", "Slackbot-LinkExpanding 1.0",
          "facebookexternalhit/1.1", "Mozilla/5.0 (compatible; Discordbot/2.0)", "SkypeUriPreview Preview/0.5",
          "LinkedInBot/1.0", "Microsoft Office/16.0 (Windows NT 10.0; Microsoft Outlook 16.0)",
          "Mozilla/5.0 (compatible; Googlebot/2.1)", "Mozilla/5.0 (Applebot/0.1)", ""]


def test_trans10_ec4_preview_robots_open_the_page_and_that_never_counts(client: TestClient,
                                                                       shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    token = make_link(client, drawer)
    options(client, drawer, limit=1)
    for agent in ROBOTS:
        with guest({"user-agent": agent}) as robot:
            page = opened(robot, token)
            assert page["picked"] == 0
            assert robot.get(f"/api/g/{token}", headers=kh(page['key'])).status_code == 200
    assert client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]["picked"] == 0


@pytest.mark.parametrize("agent", ["", "curl/8.10", "Slackbot-LinkExpanding 1.0", "WhatsApp/2.23.20.0 A",
                                   "Mozilla/5.0 (Linux; Android 13; CUBOT KingKong 9)"])
def test_trans10_ac4_ec4_trans9_ec7_the_user_agent_never_decides_whether_a_download_counts(
        client: TestClient, shelf: dict[str, Any], agent: str) -> None:
    """Whoever downloads, a robot by its name or an empty agent: the download counts and the limit holds."""
    drawer = shelf["drawer"]
    token = make_link(client, drawer)
    options(client, drawer, limit=1)
    with guest({"user-agent": agent}) as first:
        page = opened(first, token)
        assert first.get(f"/api/g/{token}/files/{shelf['plan']}?{at(page['key'])}").status_code == 200
    # Counted once the server has let go of the last byte, a moment after the browser holds it.
    for _ in range(100):
        state = client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]
        if state["picked"]:
            break
        time.sleep(0.05)
    assert state["picked"] == 1 and state["used_up"] is True
    with guest({"user-agent": agent}) as second:
        assert visit(second, token).json()["detail"]["code"] == "guest_used_up"
    listed = client.get(f"/api/drawers/{drawer}/entries/{shelf['plan']}/pickups").json()
    assert any(row["guest"] for row in listed["pickups"])


def test_trans10_ac4_trans9_ec1_one_byte_at_the_end_uses_nothing_up(client: TestClient,
                                                                    shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    token = make_link(client, drawer)
    options(client, drawer, limit=1)
    with guest() as browser:
        key = opened(browser, token)["key"]
        url = f"/api/g/{token}/files/{shelf['plan']}?{at(key)}"
        assert browser.get(url, headers={"Range": "bytes=-1"}).status_code == 206
        assert browser.get(url, headers={"Range": "bytes=12-"}).status_code == 206
        assert client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]["picked"] == 0
        # From the first byte on, then the rest: now the whole file arrived.
        assert browser.get(url, headers={"Range": "bytes=0-11"}).status_code == 206
        assert client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]["picked"] == 0
        assert browser.get(url, headers={"Range": "bytes=12-"}).status_code == 206
    assert client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]["picked"] == 1


def test_trans10_ac4_four_visits_at_once_with_a_limit_of_one_bring_one_file_out(
        http_server: str, client: TestClient, shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    big = put_in(client, drawer, "Strand.mov", b"s" * (12 * 1024 * 1024))
    token = make_link(client, drawer)
    options(client, drawer, limit=1)
    keys = []
    for _ in range(4):
        with httpx.Client(base_url=http_server, headers={**TAB, **BROWSER}, timeout=20) as browser:
            keys.append(opened(browser, token)["key"])  # type: ignore[arg-type]
    results: list[tuple[int, int, str]] = []
    start = threading.Barrier(4)

    def fetch(key: str) -> None:
        with httpx.Client(base_url=http_server, headers=BROWSER, timeout=30) as browser:
            start.wait()
            answer = browser.get(f"/api/g/{token}/files/{big}?{at(key)}")
            code = answer.json()["detail"]["code"] if answer.status_code >= 400 else ""
            results.append((answer.status_code, len(answer.content), code))

    threads = [threading.Thread(target=fetch, args=(key,)) for key in keys]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    complete = [row for row in results if row[0] == 200]
    assert len(results) == 4 and len(complete) == 1 and complete[0][1] == 12 * 1024 * 1024
    assert {code for status, _size, code in results if status != 200} <= {"guest_busy", "guest_used_up"}
    # Counted once the server has let go of the last byte, a moment after the browser holds it.
    for _ in range(100):
        state = client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]
        if state["picked"]:
            break
        time.sleep(0.05)
    assert state["picked"] == 1 and state["used_up"] is True


def test_trans10_ac4_a_running_download_holds_its_place_a_broken_one_or_a_still_one_gives_it_back(
        http_server: str, client: TestClient, shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    big = put_in(client, drawer, "Strand.mov", b"s" * (24 * 1024 * 1024))
    token = make_link(client, drawer)
    options(client, drawer, limit=1)
    with httpx.Client(base_url=http_server, headers={**TAB, **BROWSER}, timeout=20) as one, \
            httpx.Client(base_url=http_server, headers={**TAB, **BROWSER}, timeout=20) as two:
        first = opened(one, token)["key"]  # type: ignore[arg-type]
        second = opened(two, token)["key"]  # type: ignore[arg-type]
        assert two.get(f"/api/g/{token}/ready", headers=kh(second)).status_code == 200
        with one.stream("GET", f"/api/g/{token}/files/{big}?{at(first)}") as running:
            pieces = running.iter_raw()
            next(pieces)
            # The one place is taken: the other visit hears "gerade belegt", for the page and for the download.
            busy = two.get(f"/api/g/{token}/ready", headers=kh(second))
            assert busy.status_code == 409 and busy.json()["detail"]["code"] == "guest_busy"
            assert two.get(f"/api/g/{token}/files/{shelf['plan']}?{at(second)}").status_code == 409
            # The same visit may go on with another file meanwhile.
            assert one.get(f"/api/g/{token}/ready", headers=kh(first)).status_code == 200
        # Broken off: the place is free again, nothing counted.
        for _ in range(100):
            if two.get(f"/api/g/{token}/ready", headers=kh(second)).status_code == 200:
                break
            time.sleep(0.05)
        assert two.get(f"/api/g/{token}/ready", headers=kh(second)).status_code == 200
        assert client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]["picked"] == 0
        # A download that stops moving keeps its place only for a while.
        with one.stream("GET", f"/api/g/{token}/files/{big}?{at(first)}") as still:
            stopped = still.iter_raw()
            next(stopped)
            assert two.get(f"/api/g/{token}/ready", headers=kh(second)).status_code == 409
            clock.shift(guest_links.PLACE_IDLE + timedelta(seconds=1))
            assert two.get(f"/api/g/{token}/ready", headers=kh(second)).status_code == 200
            assert two.get(f"/api/g/{token}/files/{shelf['plan']}?{at(second)}").status_code == 200
        # Counted once the server has let go of the last byte, a moment after the browser holds it.
        for _ in range(100):
            if client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]["picked"] == 1:
                break
            time.sleep(0.05)
        assert client.get(f"/api/drawers/{drawer}/guest-link").json()["link"]["picked"] == 1
        used = one.get(f"/api/g/{token}/ready", headers=kh(first))
        assert used.status_code == 410 and used.json()["detail"]["code"] == "guest_used_up"


def test_trans10_ec5_ec21_unknown_deleted_and_the_owner_deleted_or_blocked(client: TestClient,
                                                                          shelf: dict[str, Any]) -> None:
    with guest() as browser:
        for made_up in ("x" * 32, "a", "A" * 200):
            answer = visit(browser, made_up)
            assert answer.status_code == 404 and answer.json()["detail"]["code"] == "guest_gone"
    owner = make_account("lea")
    with new_client(owner) as lea:
        mine = make_drawer(lea, "Leas Sachen")["id"]
        token = make_link(lea, mine)
    with SessionLocal() as db:
        row = db.get(Account, owner.id)
        assert row is not None
        row.blocked_at = utcnow()
        db.commit()
    with guest() as browser:
        # Blocked: the link holds as before (EC-21).
        assert opened(browser, token)["name"] == "Leas Sachen"
    assert client.request("DELETE", f"/api/accounts/{owner.id}",
                          json={"current_password": PASSWORD}).status_code in (200, 204)
    with guest() as browser:
        gone = visit(browser, token)
        assert gone.status_code == 404 and "Leas" not in gone.text
    other = make_link(client, shelf["drawer"])
    assert client.delete(f"/api/drawers/{shelf['drawer']}").status_code == 204
    with guest() as browser:
        assert visit(browser, other).json()["detail"]["code"] == "guest_gone"


def test_trans10_ec2_a_drawer_that_ran_out_says_expired_without_its_name(client: TestClient,
                                                                         shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    token = make_link(client, drawer)
    with guest() as browser:
        key = opened(browser, token)["key"]
        ticket = at(key)
        clock.shift(timedelta(days=8))
        # Run out, the round not yet there: already "abgelaufen".
        early = visit(browser, token, key)
        assert early.status_code == 410 and early.json()["detail"]["code"] == "guest_expired"
        with SessionLocal() as db:
            assert expiry.sweep_expired(db) == 1
        late = visit(browser, token, key)
        assert late.status_code == 410 and late.json()["detail"]["code"] == "guest_expired"
        assert "Urlaub" not in late.text
        assert browser.get(f"/api/g/{token}/files/{shelf['plan']}?{ticket}").status_code == 410
        # The drawer's note goes after 30 days, and its addresses with it.
        clock.shift(timedelta(days=31))
        with SessionLocal() as db:
            expiry.sweep_expired(db)
        assert visit(browser, token).json()["detail"]["code"] == "guest_gone"


def test_trans10_ec9_a_download_under_way_runs_to_its_end_a_new_one_finds_nothing(client: TestClient,
                                                                                 shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    big = put_in(client, drawer, "Strand.mov", os.urandom(3 * 1024 * 1024))
    token = make_link(client, drawer)
    with guest() as browser:
        key = opened(browser, token)["key"]
        with browser.stream("GET", f"/api/g/{token}/files/{big}?{at(key)}") as running:
            parts = running.iter_bytes()
            first = next(parts)
            assert client.post(f"/api/drawers/{drawer}/entries/delete",
                               json={"ids": [big]}).status_code in (200, 204)
            assert browser.get(f"/api/g/{token}/files/{big}?{at(key)}").status_code == 404
            rest = b"".join(parts)
        assert len(first) + len(rest) == 3 * 1024 * 1024
        with browser.stream("GET", f"/api/g/{token}/zip?{at(key)}") as running:
            parts = running.iter_bytes()
            first = next(parts)
            assert first[:2] == b"PK"
            clock.shift(timedelta(days=8))
            assert visit(browser, token, key).status_code == 410
            whole = first + b"".join(parts)
        # The ZIP under way ran to its end (its last record).
        assert b"PK\x05\x06" in whole[-200:]


def test_trans10_ec20_the_operators_switch_off_and_on_again(client: TestClient, shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    token = make_link(client, drawer)
    with SessionLocal() as db:
        settings_service.save(db, {"guest_links": False})
    assert client.get(f"/api/drawers/{drawer}/guest-link").json()["allowed"] is False
    assert client.get(f"/api/drawers/{drawer}").json()["guest_link_state"]["allowed"] is False
    with guest() as browser:
        assert visit(browser, token).json()["detail"]["code"] == "guest_gone"
    refused = client.post(f"/api/drawers/{drawer}/guest-link")
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "share_guest_off"
    with SessionLocal() as db:
        settings_service.save(db, {"guest_links": True})
    with guest() as browser:
        assert opened(browser, token)["name"] == "Urlaub Kroatien"


# --- Walls --------------------------------------------------------------------------------------------------------------


def test_trans10_ac7_a_guest_reaches_nothing_of_the_drawer_api_or_other_drawers(client: TestClient,
                                                                               shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    other = make_drawer(client, "Geheim")["id"]
    secret = put_in(client, other, "geheim.txt", b"geheim")
    token = make_link(client, drawer)
    with guest() as browser:
        key = opened(browser, token)["key"]
        # The link's key opens nothing of the app (no session).
        for path in (f"/api/drawers/{drawer}", "/api/drawers", f"/api/downloads/entries/{shelf['plan']}",
                     f"/api/previews/entries/{shelf['plan']}", f"/api/drawers/{drawer}/guest-link"):
            assert browser.get(path, params={"v": key}).status_code == 401, path
        # Another drawer's file over this link: not found.
        assert browser.get(f"/api/g/{token}/files/{secret}?{at(key)}").status_code == 404
        assert browser.get(f"/api/g/{token}/previews/{secret}", headers=kh(key)).status_code == 404
        assert browser.get(f"/api/g/{token}/zip?{at(key)}&folder={secret}").status_code == 404
        # The page names nobody who put something in.
        assert "added_by" not in browser.get(f"/api/g/{token}", headers=kh(key)).text


def test_trans10_ac7_ec10_the_address_for_guests_answers_the_guest_pages_only(client: TestClient,
                                                                             shelf: dict[str, Any]) -> None:
    token = make_link(client, shelf["drawer"])
    with TestClient(app, base_url=GUEST_URL, headers={**TAB, **BROWSER}) as outside:
        key = opened(outside, token)["key"]
        assert outside.get(f"/api/g/{token}/files/{shelf['plan']}?{at(key)}").content == b"%PDF-1.4 plan"
        assert outside.get(f"/api/g/{token}/previews/{shelf['plan']}", headers=kh(key)).status_code == 200
        assert outside.get("/api/locales").status_code == 200
        for path in ("/login", "/setup", "/settings", f"/d/{shelf['drawer']}", "/api/auth/state", "/api/drawers",
                     "/api/setup/state", "/api/health", "/api/live", "/api/docs", "/b", "/g/x/../../login"):
            answer = outside.get(path)
            assert answer.status_code == 404, path
        assert outside.post("/api/auth/login", json={"name": "tester", "password": "x"}).status_code == 404
    # The normal address answers everything as before.
    assert client.get("/api/drawers").status_code == 200


@pytest.mark.parametrize("host", ["abholen.example.com:443", "abholen.example.com:8443", "abholen.example.com.",
                                  "ABHOLEN.Example.COM", "Abholen.example.com.:443", " abholen.example.com "])
def test_trans10_ac7_ec10_trans11_ec16_every_form_of_the_guest_host_meets_the_same_wall(
        client: TestClient, shelf: dict[str, Any], host: str) -> None:
    """A proxy hands the host on with a port, with a dot at the end or in capitals: still only the guest pages."""
    token = make_link(client, shelf["drawer"])
    with TestClient(app, base_url=GUEST_URL, headers={**TAB, **BROWSER, "host": host}) as outside:
        key = opened(outside, token)["key"]
        assert outside.get(f"/api/g/{token}/files/{shelf['plan']}?{at(key)}").status_code == 200
        for path in ("/login", "/api/auth/methods", "/api/auth/state", "/api/drawers", "/api/setup/state",
                     "/settings", "/"):
            assert outside.get(path).status_code == 404, (host, path)
        assert outside.post("/api/auth/login", json={"name": "tester", "password": "x"}).status_code == 404


@pytest.mark.parametrize(("address", "host"), [("https://[2001:db8::7]", "[2001:db8::7]:443"),
                                               ("https://[2001:db8::7]:8443", "[2001:DB8::7]"),
                                               ("https://abholen.example.com:8443", "abholen.example.com")])
def test_trans10_ac7_ec10_an_ipv6_or_ported_guest_address_compares_by_its_name(
        client: TestClient, shelf: dict[str, Any], address: str, host: str) -> None:
    with SessionLocal() as db:
        settings_service.save(db, {"guest_url": address})
    guest_host.forget()
    with TestClient(app, base_url="http://testserver", headers={**TAB, **BROWSER, "host": host}) as outside:
        assert outside.get("/api/auth/methods").status_code == 404
        assert outside.get("/api/locales").status_code == 200
    assert client.get("/api/drawers").status_code == 200


@pytest.mark.timing
def test_trans10_ec17_two_thousand_files_and_a_big_zip_start_at_once(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)["id"]
    from app.models_drawers import FILE, Entry
    from app.services import entries

    with SessionLocal() as db:
        db.add_all(Entry(drawer_id=drawer, parent_id=None, parent_key=0, kind=FILE, name=f"IMG_{number:04}.jpg",
                         name_fold=f"img_{number:04}.jpg", size=1, blob="", added_by=operator.id)
                   for number in range(2000))
        db.commit()
        blob = blobs.new_id()
        with open(blobs.place(blob), "wb") as handle:
            handle.truncate(5 * 1024**3)
        entries.insert(db, Entry(drawer_id=drawer, parent_id=None, kind=FILE, name="Film.mov", size=5 * 1024**3,
                                 blob=blob, added_by=operator.id))
    token = make_link(client, drawer)
    with guest() as browser:
        started = time.monotonic()
        page = opened(browser, token)
        assert len(page["entries"]) == 2001
        assert time.monotonic() - started < 3
        started = time.monotonic()
        with browser.stream("GET", f"/api/g/{token}/zip?{at(page['key'])}") as running:
            assert next(running.iter_bytes())[:2] == b"PK"
        assert time.monotonic() - started < 3


def test_trans10_ac4_trans4_an_empty_file_comes_along_in_the_guests_zip(client: TestClient,
                                                                        operator: Account) -> None:
    drawer = make_drawer(client)["id"]
    put_in(client, drawer, "leer.txt", b"")
    put_in(client, drawer, "voll.txt", b"voll")
    token = make_link(client, drawer)
    with guest() as browser:
        key = opened(browser, token)["key"]
        answer = browser.get(f"/api/g/{token}/zip?{at(key)}")
    assert answer.status_code == 200
    archive = zipfile.ZipFile(io.BytesIO(answer.content))
    assert sorted(archive.namelist()) == ["leer.txt", "voll.txt"] and archive.read("leer.txt") == b""


def test_trans10_ec18_the_visits_key_never_stands_in_an_address_downloads_carry_a_ticket(
        client: TestClient, shelf: dict[str, Any]) -> None:
    token = make_link(client, shelf["drawer"])
    file = f"/api/g/{token}/files/{shelf['plan']}"
    with guest() as browser:
        page = opened(browser, token)
        key = page["key"]
        # The key in the address is no way in any more: in the header for the page, a ticket for what the browser
        # fetches by itself.
        assert browser.get(f"/api/g/{token}?v={key}").status_code == 403
        assert browser.get(f"{file}?v={key}").status_code == 403
        again = browser.get(f"/api/g/{token}", headers=kh(key))
        assert again.status_code == 200 and key not in again.json()["ticket"]
        ready = browser.get(f"/api/g/{token}/ready", headers=kh(key)).json()["ticket"]
        for ticket in (page["ticket"], again.json()["ticket"], ready):
            assert browser.get(f"{file}?t={ticket}").content == b"%PDF-1.4 plan"
        # A ticket opens the files, never the page; changed by a letter it opens nothing.
        assert browser.get(f"/api/g/{token}?t={ready}").status_code == 403
        forged = ready[:-1] + ("A" if ready[-1] != "A" else "B")
        assert browser.get(f"{file}?t={forged}").status_code == 403
        longer = ready.split(".")
        longer[1] = str(int(longer[1]) + 3600)
        assert browser.get(f"{file}?t={'.'.join(longer)}").status_code == 403
        # It holds for half a day, then the page fetches a new one.
        clock.shift(guests.TICKET_FOR + timedelta(minutes=1))
        assert browser.get(f"{file}?t={ready}").status_code == 403
        fresh = browser.get(f"/api/g/{token}/ready", headers=kh(key)).json()["ticket"]
        assert browser.get(f"{file}?t={fresh}").status_code == 200
    # Another link's visit has no way in here.
    other = make_drawer(client, "Anderes")["id"]
    put_in(client, other, "b.txt", b"b")
    with guest() as browser:
        foreign = opened(browser, make_link(client, other))["ticket"]
        assert browser.get(f"{file}?t={foreign}").status_code == 403


def test_trans10_ec1_guessing_guest_passwords_and_signing_in_are_braked_apart(client: TestClient,
                                                                                shelf: dict[str, Any]) -> None:
    drawer = shelf["drawer"]
    token = make_link(client, drawer)
    options(client, drawer, password="Sommer 2026")
    with guest() as browser:
        codes = [visit(browser, token, password=f"falsch {number}").status_code for number in range(60)]
        assert codes.count(429) >= 50
    # The same sender still signs in.
    with TestClient(app, base_url="http://testserver", headers=TAB) as other:
        answer = other.post("/api/auth/login", json={"name": "tester", "password": PASSWORD})
        assert answer.status_code == 200, answer.text
    BRAKE.forget()
    # A sender braked at the sign-in still opens a link with its password.
    for _ in range(60):
        BRAKE.failed(["sender:testclient"])
    with TestClient(app, base_url="http://testserver", headers=TAB) as other:
        assert other.post("/api/auth/login", json={"name": "tester", "password": PASSWORD}).status_code == 429
    with guest() as browser:
        assert opened(browser, token, password="Sommer 2026")["name"] == "Urlaub Kroatien"


def test_trans10_the_addresses_for_guests_and_their_tickets_never_reach_the_log() -> None:
    from app.services import logs

    token, ticket = "NGMy6CWYTPLglXSOJ4i9m_WtZm_wD1F0", "12.1765000000.Abc-def_ghijklmn"
    for line in (f"GET /g/{token} 200", f"GET /api/g/{token}/files/3?t={ticket} 200", f"GET /b/{token} 200",
                 f"POST /api/b/{token}/uploads 201", f"GET /api/g/{token}/zip?folder=2&t={ticket} 200"):
        written = logs.redact(line)
        assert token not in written and ticket not in written, written
