"""TRANS-12, the server's own settings on the server's side: the limits from the start and their checks (AC-1, AC-2,
AC-11, AC-12, EC-1, EC-6, EC-11, EC-14), links for guests on and off (AC-9), the address for guests and "Prüfen" (AC-3,
AC-4, EC-2, EC-8, EC-9, EC-12, EC-13), the own room (AC-5, AC-8, EC-4, EC-10), the disk nearly full or full (AC-7,
AC-10, EC-3, EC-5) and who may (EC-7). The page's side is ``frontend/src/trans12.test.tsx``."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import clock
from app.db import SessionLocal
from app.main import app
from app.models import OPERATOR, Account
from app.models_accounts import MailOutbox
from app.models_drawers import Drawer
from app.services import drawers, server_limits, settings_service, storage

from .conftest import TAB, make_account, new_client
from .drawer_helpers import TUS, make_drawer, metadata, put_in, share, start_upload

GIB = 1024**3


def _limits(client: TestClient, **values: object) -> httpx.Response:
    return client.put("/api/server/limits", json=values)


def _mail_on() -> None:
    with SessionLocal() as db:
        settings_service.save(db, {"smtp_host": "smtp.example.com", "smtp_from": "trans@example.com",
                                   "public_url": "https://trans.example.com"})


def _letters() -> list[dict[str, object]]:
    with SessionLocal() as db:
        return [json.loads(row.letter) for row in db.scalars(select(MailOutbox).order_by(MailOutbox.id))]


def _disk(monkeypatch: pytest.MonkeyPatch, share_used: float, total: int = 1000 * GIB) -> None:
    used = int(total * share_used)
    monkeypatch.setattr(storage, "usage", lambda _path: storage.Usage(total=total, used=used, free=total - used))


# --- The limits -------------------------------------------------------------------------------------------------------


def test_trans12_ac1_the_limits_start_as_drawn(client: TestClient, operator: Account) -> None:
    found = client.get("/api/server/limits").json()
    assert (found["largest_file_gb"], found["room_per_account_gb"], found["mailbox_suggest_gb"],
            found["longest_days"]) == (20, None, 5, 90)
    assert (found["guest_links"], found["guest_url"], found["guest_check"]) == (True, "", None)
    assert set(found["disk"]) == {"total", "used", "free", "nextrans", "percent", "nearly_full"}


def test_trans12_ac1_ac2_limits_are_saved_and_count_for_every_upload_from_now_on(client: TestClient,
                                                                                  operator: Account) -> None:
    drawer = make_drawer(client)
    put_in(client, drawer["id"], "alt.bin", b"x" * 5000)
    saved = _limits(client, largest_file_gb="1", room_per_account_gb="2", mailbox_suggest_gb=3, longest_days="30")
    assert saved.status_code == 200
    assert (saved.json()["largest_file_gb"], saved.json()["room_per_account_gb"], saved.json()["mailbox_suggest_gb"],
            saved.json()["longest_days"]) == (1, 2, 3, 30)
    limits = client.get("/api/drawers").json()["limits"]
    assert (limits["largest_file"], limits["room"], limits["longest_days"]) == (GIB, 2 * GIB, 30)
    # What lay in the drawer stays.
    assert [row["name"] for row in client.get(f"/api/drawers/{drawer['id']}").json()["entries"]] == ["alt.bin"]


@pytest.mark.parametrize(("field", "value", "code"), [
    ("largest_file_gb", "zwanzig", "limit_invalid"),
    ("largest_file_gb", "0", "limit_invalid"),
    ("largest_file_gb", -5, "limit_invalid"),
    ("largest_file_gb", "2,5", "limit_invalid"),
    ("largest_file_gb", 2.5, "limit_invalid"),
    ("largest_file_gb", True, "limit_invalid"),
    ("largest_file_gb", "", "limit_empty"),
    ("mailbox_suggest_gb", "", "limit_empty"),
    ("longest_days", " ", "limit_empty"),
    ("longest_days", None, "limit_empty"),
    ("room_per_account_gb", "1.5", "limit_invalid"),
])
def test_trans12_ec6_only_whole_numbers_above_zero_and_nothing_is_saved_on_a_wrong_one(
        client: TestClient, operator: Account, field: str, value: object, code: str) -> None:
    refused = _limits(client, **{"longest_days": "14", field: value})
    assert refused.status_code == 422
    assert (refused.json()["detail"]["code"], refused.json()["detail"]["field"]) == (code, field)
    assert client.get("/api/server/limits").json()["longest_days"] == 90


def test_trans12_ec6_an_empty_room_per_account_means_no_limit(client: TestClient, operator: Account) -> None:
    assert _limits(client, room_per_account_gb="10").json()["room_per_account_gb"] == 10
    assert _limits(client, room_per_account_gb="").json()["room_per_account_gb"] is None
    assert client.get("/api/drawers").json()["limits"]["room"] is None


def test_trans12_ec1_ec4_ac8_an_account_over_a_lowered_room_puts_nothing_in_and_nothing_is_deleted(
        client: TestClient, operator: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    # A "GB" of 1000 bytes: the room fills without real gigabytes.
    monkeypatch.setattr(drawers, "GIB", 1000)
    drawer = make_drawer(client)
    put_in(client, drawer["id"], "a.bin", b"x" * 1500)
    _limits(client, room_per_account_gb="1")
    refused = start_upload(client, drawer["id"], "b.bin", 10)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (413, "room_full")
    assert len(client.get(f"/api/drawers/{drawer['id']}").json()["entries"]) == 1
    # An editor's file counts at the owner (AC-8), and is refused when the owner's room is full (EC-4).
    dilan = make_account("dilan")
    share(drawer["id"], dilan, "edit")
    with new_client(dilan) as editor:
        refused = start_upload(editor, drawer["id"], "c.bin", 10)
        assert refused.json()["detail"]["own"] is False
    _limits(client, room_per_account_gb="5")
    with new_client(dilan) as editor:
        put_in(editor, drawer["id"], "c.bin", b"y" * 700)
    assert client.get("/api/me/room").json()["used"] == 2200
    with new_client(dilan) as editor:
        assert editor.get("/api/me/room").json()["used"] == 0


def test_trans12_ec11_a_lowered_largest_file_refuses_before_the_upload_and_keeps_what_is_there(
        client: TestClient, operator: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(drawers, "GIB", 1000)
    drawer = make_drawer(client)
    put_in(client, drawer["id"], "big.bin", b"x" * 3000)
    _limits(client, largest_file_gb="2")
    refused = start_upload(client, drawer["id"], "bigger.bin", 2001)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (413, "file_too_large")
    assert start_upload(client, drawer["id"], "fits.bin", 2000).status_code == 201
    assert "big.bin" in [row["name"] for row in client.get(f"/api/drawers/{drawer['id']}").json()["entries"]]


def test_trans12_ac12_ec14_the_longest_duration_bounds_making_and_extending_and_keeps_existing_drawers(
        client: TestClient, operator: Account) -> None:
    kept = make_drawer(client, "Lang", days=30)
    _limits(client, longest_days="14")
    now = datetime.now(UTC)
    far = client.post("/api/drawers", json={"name": "Zu lang", "expires_at": (now + timedelta(days=15)).isoformat()})
    assert far.json()["detail"] == {"code": "expiry_too_far", "message": "A drawer lasts at most 14 days.", "days": 14}
    assert client.post("/api/drawers", json={"name": "Passt",
                                             "expires_at": (now + timedelta(days=14)).isoformat()}).status_code == 201
    extended = client.post(f"/api/drawers/{kept['id']}/extend",
                           json={"expires_at": (now + timedelta(days=20)).isoformat()})
    assert extended.json()["detail"]["code"] == "expiry_too_far"
    assert client.get(f"/api/drawers/{kept['id']}").json()["expires_at"] == kept["expires_at"]


def test_trans12_ac11_the_mailbox_suggestion_is_what_a_new_mailbox_starts_with(client: TestClient,
                                                                               operator: Account) -> None:
    assert client.get("/api/drawers").json()["limits"]["mailbox_suggest"] == 5 * GIB
    _limits(client, mailbox_suggest_gb="2")
    assert client.get("/api/drawers").json()["limits"]["mailbox_suggest"] == 2 * GIB


# --- Links for guests -------------------------------------------------------------------------------------------------


def test_trans12_ac9_links_for_guests_are_on_from_the_start_and_off_and_on_again(client: TestClient,
                                                                                 operator: Account) -> None:
    assert client.get("/api/drawers").json()["limits"]["guest_links"] is True
    assert _limits(client, guest_links=False).json()["guest_links"] is False
    with new_client(make_account("mia")) as member:
        assert member.get("/api/drawers").json()["limits"]["guest_links"] is False
    assert _limits(client, guest_links=True).json()["guest_links"] is True
    with SessionLocal() as db:
        assert server_limits.guests_allowed(db) is True


@pytest.mark.parametrize(("typed", "code"), [
    ("http://abholen.example.com", "guest_url_https"),
    ("abholen.example.com", "guest_url_https"),
    ("htps://abholen.example.com", "guest_url_https"),
    ("https://example.com/nextrans", "guest_url_path"),
    ("https://example.com/?x=1", "guest_url_path"),
    ("https://exa mple.com", "guest_url_invalid"),
    ("https://example.com,", "guest_url_invalid"),
    ("https://", "guest_url_invalid"),
])
def test_trans12_ec2_ec13_a_wrong_address_for_guests_is_not_saved(client: TestClient, operator: Account,
                                                                  typed: str, code: str) -> None:
    refused = _limits(client, guest_url=typed)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (422, code)
    assert client.get("/api/server/limits").json()["guest_url"] == ""


def test_trans12_ac3_ec8_links_for_guests_start_with_the_address_for_guests_else_the_normal_one(
        client: TestClient, operator: Account) -> None:
    assert _limits(client, guest_url=" https://Abholen.example.com/ ").json()["guest_url"] == \
        "https://abholen.example.com"
    with SessionLocal() as db:
        assert server_limits.guest_base(db) == "https://abholen.example.com"
        settings_service.save(db, {"public_url": "https://trans.example.com"})
    _limits(client, guest_url="")
    with SessionLocal() as db:
        assert server_limits.guest_base(db) == "https://trans.example.com"
        settings_service.save(db, {"public_url": ""})

        class Asked:
            base_url = "https://behind.proxy.example/"

        assert server_limits.guest_base(db, Asked()) == "https://behind.proxy.example"  # type: ignore[arg-type]


def _network(monkeypatch: pytest.MonkeyPatch, answer: Callable[[httpx.Request], httpx.Response]) -> None:
    """The network as "Prüfen" sees it: every request goes to ``answer``."""
    monkeypatch.setattr(server_limits, "transport", httpx.MockTransport(answer))


def test_trans12_ac4_pruefen_finds_this_very_server_behind_the_address(client: TestClient, operator: Account,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def through_this_server(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        answer = client.get(str(request.url).removeprefix("https://abholen.example.com"))
        return httpx.Response(answer.status_code, content=answer.content)

    _network(monkeypatch, through_this_server)
    found = client.post("/api/server/limits/check", json={"url": "https://abholen.example.com"}).json()
    assert (found["url"], found["ok"]) == ("https://abholen.example.com", True)
    assert datetime.fromisoformat(found["at"]) > datetime.now(UTC) - timedelta(minutes=1)
    assert asked[0].startswith("https://abholen.example.com/api/guest-check/")
    # The word was good once, for that moment only.
    assert client.get(asked[0].removeprefix("https://abholen.example.com")).status_code == 404


def test_trans12_ec9_ec12_an_address_that_does_not_answer_says_so_and_may_still_be_saved(
        client: TestClient, operator: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    def nobody(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    _network(monkeypatch, nobody)
    found = client.post("/api/server/limits/check", json={"url": "https://abholen.example.com"}).json()
    assert found["ok"] is False
    assert _limits(client, guest_url="https://abholen.example.com").status_code == 200
    again = client.get("/api/server/limits").json()
    assert again["guest_url"] == "https://abholen.example.com"
    assert again["guest_check"] == found

    # Another server behind the address (another app, a parked domain): not reachable either.
    _network(monkeypatch, lambda _request: httpx.Response(200, text="welcome"))
    assert client.post("/api/server/limits/check", json={}).json()["ok"] is False


def _check(client: TestClient) -> bool:
    return bool(client.post("/api/server/limits/check", json={"url": "https://abholen.example.com"}).json()["ok"])


def test_trans12_ac4_pruefen_follows_no_redirect_reads_4_kb_at_most_and_waits_5_seconds_in_all(
        client: TestClient, operator: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def moved(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        # Another place that would answer the word: a redirect may lead anywhere, so it is no answer.
        return httpx.Response(302, headers={"location": "https://elsewhere.example.com/api/guest-check/x"})

    _network(monkeypatch, moved)
    assert _check(client) is False
    assert len(asked) == 1
    # The word, then more than 4 KB: read no further than that.
    _network(monkeypatch, lambda _request: httpx.Response(200, content=b"nextrans" + b" " * 5000))
    assert _check(client) is False
    _network(monkeypatch, lambda _request: httpx.Response(200, content=b"nextrans\n"))
    assert _check(client) is True

    # An answer that drips in: given up after CHECK_SECONDS in all, not after a wait per piece.
    def dripping() -> Iterator[bytes]:
        for letter in b"nextrans":
            time.sleep(0.25)
            yield bytes([letter])

    monkeypatch.setattr(server_limits, "CHECK_SECONDS", 0.5)
    _network(monkeypatch, lambda _request: httpx.Response(200, content=dripping()))
    began = time.monotonic()
    assert _check(client) is False
    assert time.monotonic() - began < 1.5
    assert server_limits.CHECK_BYTES == 4096


def test_trans12_ec2_pruefen_without_an_address_or_with_a_wrong_one(client: TestClient, operator: Account) -> None:
    assert client.post("/api/server/limits/check", json={}).json()["detail"]["code"] == "guest_url_empty"
    assert client.post("/api/server/limits/check",
                       json={"url": "http://x.example.com"}).json()["detail"]["code"] == "guest_url_https"


# --- Who may ----------------------------------------------------------------------------------------------------------


def test_trans12_ec7_a_member_neither_sees_nor_changes_the_limits(client: TestClient, operator: Account) -> None:
    with new_client(make_account("mia")) as member:
        assert member.get("/api/server/limits").status_code == 403
        assert member.put("/api/server/limits", json={"largest_file_gb": "1"}).status_code == 403
        assert member.post("/api/server/limits/check", json={}).status_code == 403
        # Its own room it sees.
        assert member.get("/api/me/room").json() == {"used": 0, "room": None, "drawers": []}
    assert client.get("/api/server/limits").json()["largest_file_gb"] == 20


# --- The own room -----------------------------------------------------------------------------------------------------


def test_trans12_ac5_ac8_ec10_the_own_room_with_a_line_per_drawer_and_free_again_when_one_runs_out(
        client: TestClient, operator: Account) -> None:
    first = make_drawer(client, "Urlaub Kroatien", days=2)
    second = make_drawer(client, "Steuer 2026", days=6)
    third = make_drawer(client, "Fotos für Oma", days=27)
    put_in(client, first["id"], "a.bin", b"x" * 300)
    put_in(client, second["id"], "b.bin", b"x" * 200)
    ben = make_account("ben")
    share(third["id"], ben, "edit")
    with new_client(ben) as editor:
        put_in(editor, third["id"], "c.bin", b"x" * 100)
    room = client.get("/api/me/room").json()
    assert room["used"] == 600
    assert room["room"] is None
    assert [(row["name"], row["bytes"]) for row in room["drawers"]] == [
        ("Urlaub Kroatien", 300), ("Steuer 2026", 200), ("Fotos für Oma", 100)]
    assert room["drawers"][0]["expires_at"] == first["expires_at"]
    _limits(client, room_per_account_gb="10")
    assert client.get("/api/me/room").json()["room"] == 10 * GIB
    # The first runs out: its room is free at once, before any round deleted it (EC-10).
    clock.shift(timedelta(days=2, minutes=1))
    room = client.get("/api/me/room").json()
    assert (room["used"], [row["name"] for row in room["drawers"]]) == (300, ["Steuer 2026", "Fotos für Oma"])


# --- The disk of the server -------------------------------------------------------------------------------------------


def test_trans12_ac7_the_disk_with_nextrans_the_rest_and_free(client: TestClient, operator: Account,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    _disk(monkeypatch, 0.5)
    disk = client.get("/api/server/limits").json()["disk"]
    assert (disk["total"], disk["used"], disk["free"], disk["percent"], disk["nearly_full"]) == (
        1000 * GIB, 500 * GIB, 500 * GIB, 50, False)
    assert disk["nextrans"] >= 0


def test_trans12_ac10_nearly_full_mails_the_operators_once_a_day_and_shows_the_band(
        client: TestClient, operator: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    _mail_on()
    second = make_account("chefin", OPERATOR)
    make_account("mia")
    _disk(monkeypatch, 0.89)
    with SessionLocal() as db:
        assert server_limits.notify_full_disk(db) == 0
    _disk(monkeypatch, 0.9)
    assert client.get("/api/server/limits").json()["disk"]["nearly_full"] is True
    with SessionLocal() as db:
        assert server_limits.notify_full_disk(db) == 2
        assert server_limits.notify_full_disk(db) == 0
    letters = _letters()
    assert sorted(letter["to"] for letter in letters) == sorted(["tester@example.com", second.email])
    assert letters[0]["kind"] == "storage"
    assert "90 %" in str(letters[0]["text"])
    # The next day, again.
    clock.shift(timedelta(days=1))
    with SessionLocal() as db:
        assert server_limits.notify_full_disk(db) == 2


def test_trans12_ec3_without_mail_only_the_band(client: TestClient, operator: Account,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    _disk(monkeypatch, 0.97)
    with SessionLocal() as db:
        assert server_limits.notify_full_disk(db) == 0
    assert _letters() == []
    assert client.get("/api/server/limits").json()["disk"]["nearly_full"] is True
    # Mail set up later that day: the mail comes then.
    _mail_on()
    with SessionLocal() as db:
        assert server_limits.notify_full_disk(db) == 1


def test_trans12_ec5_a_full_disk_refuses_putting_in_and_keeps_what_is_there(
        client: TestClient, operator: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    drawer = make_drawer(client)
    put_in(client, drawer["id"], "da.txt", b"bleibt")
    monkeypatch.setattr(storage, "usage", lambda _path: storage.Usage(total=10 * GIB, used=10 * GIB, free=1024))
    refused = start_upload(client, drawer["id"], "neu.txt", 10)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (507, "server_full")
    assert [row["name"] for row in client.get(f"/api/drawers/{drawer['id']}").json()["entries"]] == ["da.txt"]
    with SessionLocal() as db:
        assert db.scalar(select(Drawer.id).where(Drawer.id == drawer["id"])) == drawer["id"]


# --- Room under one lock (TRANS-3 AC-5, EC-7; TRANS-12 AC-2, EC-4) ---------------------------------------------------


def _at_once(starts: list[Callable[[], httpx.Response]]) -> list[int]:
    """Every start in a thread of its own, let go at the same moment."""
    gate = threading.Barrier(len(starts))
    codes: list[int] = []

    def run(start: Callable[[], httpx.Response]) -> None:
        gate.wait()
        codes.append(start().status_code)

    threads = [threading.Thread(target=run, args=(start,)) for start in starts]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    return codes


def test_trans3_ac5_ec7_trans12_ac2_twenty_starts_at_once_never_pass_the_owners_room(
        client: TestClient, operator: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    """Owner and editor, each in their own browser, and a guest through the mailbox: twenty starts at once reserve
    at most the room that is left (a "GB" of 1000 bytes)."""
    monkeypatch.setattr(drawers, "GIB", 1000)
    drawer = make_drawer(client)["id"]
    put_in(client, drawer, "a.bin", b"x" * 50)
    _limits(client, room_per_account_gb="1")
    anna = make_account("anna")
    share(drawer, anna, "edit")
    with SessionLocal() as db:
        settings_service.save(db, {"guest_url": "https://abholen.example.com"})
    box = client.post(f"/api/drawers/{drawer}/mailbox")
    assert box.status_code == 200, box.text
    token = box.json()["box"]["url"].rsplit("/", 1)[1]
    client.patch(f"/api/drawers/{drawer}/mailbox", json={"limit": 100 * GIB})
    browsers = [new_client(operator) for _ in range(7)] + [new_client(anna) for _ in range(7)]
    guests = [TestClient(app, base_url="http://testserver", headers=TAB) for _ in range(6)]
    keys = [guest.post(f"/api/b/{token}/visit", json={"key": ""}).json()["key"] for guest in guests]
    starts: list[Callable[[], httpx.Response]] = [
        lambda browser=browser, number=number: start_upload(browser, drawer, f"k{number}.bin", 100)  # type: ignore[misc]
        for number, browser in enumerate(browsers)]
    starts += [lambda guest=guest, key=key, number=number: guest.post(  # type: ignore[misc]
        f"/api/b/{token}/uploads", headers={**TUS, "X-Nextrans-Guest": key, "Upload-Length": "100",
                                            "Upload-Metadata": metadata(name=f"g{number}.bin")})
        for number, (guest, key) in enumerate(zip(guests, keys, strict=True))]
    codes = _at_once(starts)
    for browser in [*browsers, *guests]:
        browser.close()
    assert len(codes) == 20 and set(codes) <= {201, 413}
    assert codes.count(201) == 9
    assert client.get("/api/me/room").json()["used"] == 950
    # Reserved stays reserved: the next start finds the room taken by what is still on its way (TRANS-12).
    refused = start_upload(client, drawer, "noch.bin", 100)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (413, "room_full")


def test_trans3_ec4_trans12_ac2_twenty_starts_at_once_never_fill_the_server(
        client: TestClient, operator: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(storage, "usage", lambda _path: storage.Usage(
        total=100 * GIB, used=100 * GIB - storage.FULL_BYTES - 1000, free=storage.FULL_BYTES + 1000))
    drawer = make_drawer(client)["id"]
    browsers = [new_client(operator) for _ in range(20)]
    codes = _at_once([lambda browser=browser, number=number: start_upload(  # type: ignore[misc]
        browser, drawer, f"s{number}.bin", 100) for number, browser in enumerate(browsers)])
    for browser in browsers:
        browser.close()
    assert codes.count(201) == 10 and codes.count(507) == 10
