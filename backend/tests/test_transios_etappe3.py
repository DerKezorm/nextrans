"""nextrans-ios Etappe 3 on the server's side: the notifications on the paired devices (SRV-3) for every kind with the
triggers and bundles of the mails but independent of their ticks, per device and its kinds, never to a device that is
disconnected, resting or does not understand; the silent nudge, at most once a minute (SRV-3); the guest link in one
step (SRV-9); language and time zone per device (SRV-11). The relay is always a recorder here. The page's side
(SRV-12) is ``frontend/src/transios_etappe3.test.tsx``."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import clock
from app.db import SessionLocal
from app.main import app
from app.models import Account, ApiToken, utcnow
from app.models_drawers import Drawer
from app.services import device_push, expiry, geraete, mailboxes, news, notices, pickups, settings_service, texts
from app.vendor.nexgeraete import seal

from .conftest import make_account, new_client, pair_device
from .drawer_helpers import make_drawer, put_in, start_upload
from .test_schluessel import make_key, program
from .test_trans11 import Guest, open_box

SHARING = "/api/sharing/drawer"
DEVICE_HEADERS = {"X-Nex-App": "nextrans-ios/1.0.0 (iPhone; iOS 26.1)"}
GUEST_URL = "https://abholen.example.com"
KINDS = ["new_files", "expiring", "picked_up", "mailbox", "shared", "security", "update"]


@dataclass
class Relay:
    """The push relay: every post, and the status to answer per ticket (200 unless set)."""

    sent: list[dict[str, Any]] = field(default_factory=list)
    answers: dict[str, int] = field(default_factory=dict)

    def __call__(self, url: str, body: dict[str, Any]) -> int:
        assert url == "https://push.nexapps.dev/v1/send"
        self.sent.append(body)
        return self.answers.get(str(body.get("ticket")), 200)


class Phone:
    """A paired device that signed up for notifications; it reads what came for it."""

    def __init__(self, account: Account, name: str, understands: list[str] | None = None,
                 locale: dict[str, str | None] | None = None) -> None:
        self.account = account
        self.ticket = f"ticket-{uuid.uuid4().hex[:12]}"
        self.http = TestClient(app, base_url="http://testserver",
                               headers={"Authorization": f"Bearer {pair_device(account.id, name)}",
                                        **DEVICE_HEADERS})
        self.private, public = seal.key_pair()
        answer = self.http.put("/api/app/1/push", json={
            "ticket": self.ticket, "key": public, "understands": KINDS if understands is None else understands})
        assert answer.status_code == 204, answer.text
        if locale is not None:
            assert self.http.put("/api/app/1/device/locale", json=locale).status_code == 200

    def bodies(self, relay: Relay) -> list[dict[str, Any]]:
        return [body for body in relay.sent if body["ticket"] == self.ticket]

    def heard(self, relay: Relay, kind: str | None = None) -> list[dict[str, Any]]:
        found = [json.loads(seal.unseal(body["enc"], self.private, "nextrans-push-v1"))
                 for body in self.bodies(relay)]
        return [message for message in found if kind is None or message["type"] == kind]


@pytest.fixture
def relay() -> Relay:
    recorder = Relay()
    geraete.Hooks.send = recorder
    return recorder


def _speak(account: Account, language: str, zone: str = "Europe/Berlin") -> None:
    with SessionLocal() as db:
        row = db.get(Account, account.id)
        assert row is not None
        row.language = language
        row.preferences = {**(row.preferences or {}), "zone": zone}
        db.commit()


def _tick(account: Account, key: str, on: bool) -> None:
    with SessionLocal() as db:
        row = db.get(Account, account.id)
        assert row is not None
        notices.change(db, row, {key: on})
        db.commit()


def _share(owner: TestClient, drawer_id: int, account: Account, level: str) -> None:
    answer = owner.put(f"{SHARING}/{drawer_id}/people/{account.id}", json={"level": level},
                       headers={"X-Nextrans-Share-Mail": "off"})
    assert answer.status_code == 200, answer.text


def _later(minutes: float, *rounds: Any) -> None:
    clock.shift(timedelta(minutes=minutes))
    with SessionLocal() as db:
        for job in rounds:
            job(db)


def _tester() -> Account:
    with SessionLocal() as db:
        found = db.scalar(select(Account).where(Account.name == "tester"))
        assert found is not None
        db.expunge(found)
    return found


@pytest.fixture
def team(client: TestClient, operator: Account) -> dict[str, Any]:
    """The owner (tester, German, Berlin) with "Urlaub Kroatien", Anna reading, Ben editing."""
    drawer = make_drawer(client)["id"]
    anna, ben = make_account("anna"), make_account("ben")
    for person in (operator, anna, ben):
        _speak(person, "de")
    _share(client, drawer, anna, "read")
    _share(client, drawer, ben, "edit")
    return {"drawer": drawer, "anna": anna, "ben": ben, "owner": _tester()}


# --- SRV-3 new_files ------------------------------------------------------------------------------------------------


def test_srv3_new_files_one_bundled_message_after_the_window_whatever_the_mail_tick(
        client: TestClient, team: dict[str, Any], relay: Relay) -> None:
    drawer = team["drawer"]
    anna, owner = Phone(team["anna"], "Annas iPhone"), Phone(team["owner"], "Testers iPad")
    ben = Phone(team["ben"], "Bens iPhone")
    _tick(team["anna"], "new_files", False)
    with new_client(team["ben"]) as browser:
        put_in(browser, drawer, "Hafen.jpg", b"1")
        clock.shift(timedelta(minutes=3))
        put_in(browser, drawer, "Boot.jpg", b"22")
    _later(5, news.send_due)
    assert relay.sent == []
    _later(11, news.send_due)
    for phone in (anna, owner):
        message = phone.heard(relay, "new_files")
        assert len(message) == 1
        assert {key: message[0][key] for key in ("type", "title", "text", "drawer", "name", "count")} == {
            "type": "new_files", "title": "Neues in „Urlaub Kroatien“", "text": "Ben hat 2 Dateien abgelegt.",
            "drawer": drawer, "name": "Urlaub Kroatien", "count": 2}
        assert message[0]["account"] == phone.account.id and message[0]["server"] == geraete.server_id()
    # Whoever put them in hears nothing; the window went, so nothing comes twice.
    assert ben.heard(relay) == []
    _later(30, news.send_due)
    assert len(anna.heard(relay)) == 1


def test_srv3_new_files_two_people_in_one_window_and_english_by_the_account(
        client: TestClient, team: dict[str, Any], relay: Relay) -> None:
    drawer = team["drawer"]
    _speak(team["anna"], "en")
    anna = Phone(team["anna"], "Annas iPhone")
    put_in(client, drawer, "Plan.pdf", b"1")
    with new_client(team["ben"]) as browser:
        put_in(browser, drawer, "Boot.jpg", b"2")
    _later(16, news.send_due)
    [message] = anna.heard(relay, "new_files")
    assert (message["title"], message["text"]) == ("New in “Urlaub Kroatien”", "Tester and Ben added 2 files.")


# --- Per device, and who never hears ----------------------------------------------------------------------------------


def test_srv3_kinds_per_device_and_no_message_to_disconnected_resting_or_blocked_devices(
        client: TestClient, team: dict[str, Any], relay: Relay) -> None:
    drawer = team["drawer"]
    chosen, unticked = Phone(team["anna"], "iPhone"), Phone(team["anna"], "iPad")
    deaf = Phone(team["anna"], "Altes iPhone", understands=["shared"])
    gone, resting = Phone(team["anna"], "Weg"), Phone(team["anna"], "Ruht")
    assert unticked.http.put("/api/app/1/push/kinds", json={"new_files": False}).status_code == 200
    assert gone.http.delete("/api/app/1/device").status_code in (200, 204)
    with SessionLocal() as db:
        for row in db.scalars(select(ApiToken).where(ApiToken.push_ticket == resting.ticket)):
            row.blocked_at = utcnow()
        db.commit()
    blocked = Phone(team["ben"], "Bens iPhone")
    with SessionLocal() as db:
        row = db.get(Account, team["ben"].id)
        assert row is not None
        row.blocked_at = utcnow()
        db.commit()
    put_in(client, drawer, "Plan.pdf", b"1")
    _later(16, news.send_due)
    assert len(chosen.heard(relay, "new_files")) == 1
    for phone in (unticked, deaf, gone, resting, blocked):
        assert phone.bodies(relay) == []


def test_srv3_a_ticket_the_relay_forgot_is_dropped(client: TestClient, team: dict[str, Any], relay: Relay) -> None:
    phone = Phone(team["anna"], "iPhone")
    relay.answers[phone.ticket] = 410
    put_in(client, team["drawer"], "Plan.pdf", b"1")
    _later(16, news.send_due)
    assert len(phone.bodies(relay)) == 1
    with SessionLocal() as db:
        assert db.scalar(select(ApiToken).where(ApiToken.push_ticket == phone.ticket)) is None
    put_in(client, team["drawer"], "Noch.pdf", b"1")
    _later(16, news.send_due)
    assert len(phone.bodies(relay)) == 1


# --- SRV-3 expiring, SRV-11 language and zone -------------------------------------------------------------------------


def test_srv3_srv11_expiring_once_in_each_devices_language_and_zone(client: TestClient, operator: Account,
                                                                    relay: Relay) -> None:
    _speak(operator, "de")
    _tick(operator, "expiring", False)
    drawer = make_drawer(client, "Steuer 2026", days=2)["id"]
    berlin = Phone(operator, "iPhone", locale={"language": "de-DE", "time_zone": "Europe/Berlin"})
    tokyo = Phone(operator, "iPad", locale={"language": "en-GB", "time_zone": "Asia/Tokyo"})
    other = Phone(operator, "Mac", locale={"language": "fr-FR", "time_zone": None})
    _later(60, expiry.send_notices)
    assert relay.sent == []
    _later(24 * 60, expiry.send_notices)
    with SessionLocal() as db:
        row = db.get(Drawer, drawer)
        assert row is not None and row.expires_at is not None
        moment = row.expires_at
    [german] = berlin.heard(relay, "expiring")
    zone = ZoneInfo("Europe/Berlin")
    assert german["title"] == "„Steuer 2026“ läuft morgen ab"
    assert german["text"] == (f"Am {texts.day(moment, 'de', zone)} um {texts.time_of_day(moment, zone)}. "
                              "Danach ist alles darin endgültig weg.")
    assert german["drawer"] == drawer and german["expires_at"] == moment.isoformat()
    [english] = tokyo.heard(relay, "expiring")
    far = ZoneInfo("Asia/Tokyo")
    assert english["title"] == "“Steuer 2026” expires tomorrow"
    assert texts.time_of_day(moment, far) in english["text"] and texts.day(moment, "en", far) in english["text"]
    assert texts.time_of_day(moment, far) != texts.time_of_day(moment, zone)
    # French is not a language of nextrans: English, in the zone the browser named.
    [french] = other.heard(relay, "expiring")
    assert french["title"] == "“Steuer 2026” expires tomorrow"
    assert texts.time_of_day(moment, zone) in french["text"]
    assert all(body["collapse"] == f"expiring-{drawer}" for body in relay.sent)
    _later(60, expiry.send_notices)
    assert len(relay.sent) == 3


def test_srv3_no_expiring_for_a_drawer_of_a_day(client: TestClient, operator: Account, relay: Relay) -> None:
    make_drawer(client, "Kurz", days=1)
    phone = Phone(operator, "iPhone")
    _later(60, expiry.send_notices)
    _later(12 * 60, expiry.send_notices)
    assert phone.bodies(relay) == []


def test_srv11_the_device_names_its_language_and_zone(operator: Account) -> None:
    phone = Phone(operator, "iPhone")
    me = phone.http.get("/api/app/1/me").json()
    assert me["locale"] == {"language": None, "time_zone": None}
    assert {"guest_link_ensure", "device_locale"} <= set(me["features"])
    assert phone.http.put("/api/app/1/device/locale", json={"language": "zh_Hans_CN", "time_zone": "Asia/Tokyo"}
                          ).json() == {"language": "zh-Hans-CN", "time_zone": "Asia/Tokyo"}
    for body, wrong in (({"language": "deutsch!"}, ["language"]), ({"time_zone": "Mars/Olympus"}, ["time_zone"]),
                        ({"language": "x", "time_zone": "../etc"}, ["language", "time_zone"])):
        answer = phone.http.put("/api/app/1/device/locale", json=body)
        assert answer.status_code == 422
        assert answer.json()["detail"]["code"] == "invalid_input"
        assert answer.json()["detail"]["fields"] == wrong
    assert phone.http.get("/api/app/1/me").json()["locale"] == {"language": "zh-Hans-CN", "time_zone": "Asia/Tokyo"}
    assert phone.http.put("/api/app/1/device/locale", json={"language": None, "time_zone": None}).status_code == 200
    assert phone.http.get("/api/app/1/me").json()["locale"] == {"language": None, "time_zone": None}
    # Only a device names it: a browser session is no device key (401).
    with new_client(operator) as browser:
        assert browser.put("/api/app/1/device/locale", json={"language": "de"}).status_code == 401


# --- SRV-3 picked_up --------------------------------------------------------------------------------------------------


def test_srv3_picked_up_names_the_file_and_its_entry(client: TestClient, team: dict[str, Any],
                                                     relay: Relay) -> None:
    drawer = team["drawer"]
    plan = put_in(client, drawer, "Reiseplan.pdf", b"%PDF-1.4 plan")
    # Off where nobody chose, as the mail's tick: this device turns it on, the other keeps it off.
    owner, quiet = Phone(team["owner"], "iPhone"), Phone(team["owner"], "iPad")
    assert owner.http.put("/api/app/1/push/kinds", json={"picked_up": True}).status_code == 200
    with new_client(team["anna"]) as anna:
        assert anna.get(f"/api/downloads/entries/{plan}").status_code == 200
    _later(16, pickups.send_due)
    [message] = owner.heard(relay, "picked_up")
    assert (message["title"], message["text"]) == ("Abgeholt aus „Urlaub Kroatien“", "Anna hat „Reiseplan.pdf“ abgeholt.")
    assert (message["drawer"], message["entry"], message["count"]) == (drawer, plan, 1)
    karte, foto = put_in(client, drawer, "Karte.png", b"png"), put_in(client, drawer, "Foto.jpg", b"jpg")
    with new_client(team["anna"]) as anna, new_client(team["ben"]) as ben:
        assert anna.get(f"/api/downloads/entries/{karte}").status_code == 200
        assert ben.get(f"/api/downloads/entries/{foto}").status_code == 200
        # A second pickup of a file is no news (TRANS-9 EC-5).
        assert ben.get(f"/api/downloads/entries/{plan}").status_code == 200
    _later(16, pickups.send_due)
    second = owner.heard(relay, "picked_up")[1]
    assert second["text"] == "Anna und Ben haben 2 Dateien abgeholt."
    assert second["count"] == 2 and "entry" not in second
    assert len(owner.heard(relay)) == 2
    assert quiet.bodies(relay) == []


# --- SRV-3 mailbox ----------------------------------------------------------------------------------------------------


def test_srv3_mailbox_tells_the_owner_what_came_and_that_it_is_full(client: TestClient, operator: Account,
                                                                     relay: Relay) -> None:
    _speak(operator, "de")
    with SessionLocal() as db:
        settings_service.save(db, {"guest_url": GUEST_URL})
    drawer = make_drawer(client)["id"]
    token = open_box(client, drawer)
    assert client.patch(f"/api/drawers/{drawer}/mailbox", json={"limit": 3}).status_code == 200
    _tick(operator, "mailbox", False)
    owner = Phone(operator, "iPhone")
    with Guest(token) as guest:
        guest.opened()
        guest.drop("a.txt", b"1", who="Anna")
        guest.drop("b.txt", b"2", who="Anna")
        assert guest.start("zu-viel.txt", 5, who="Anna").status_code == 413
    _later(16, mailboxes.send_due, news.send_due)
    [message] = owner.heard(relay, "mailbox")
    assert message["title"] == "Im Briefkasten von „Urlaub Kroatien“"
    assert message["text"] == "Anna hat 2 Dateien eingeworfen. Der Briefkasten ist voll."
    assert (message["drawer"], message["count"], message["full"]) == (drawer, 2, True)
    # Not also "Neues in …" for the same files, as with the mail.
    assert owner.heard(relay, "new_files") == []


# --- SRV-3 shared -----------------------------------------------------------------------------------------------------


def test_srv3_shared_once_for_a_new_share_never_for_a_change_or_taking_it_back(client: TestClient, operator: Account,
                                                                               relay: Relay) -> None:
    _speak(operator, "de")
    drawer = make_drawer(client)["id"]
    kim, lea = make_account("kim"), make_account("lea")
    _speak(kim, "de")
    _speak(lea, "en")
    kims, leas = Phone(kim, "iPhone"), Phone(lea, "iPhone")
    _share(client, drawer, kim, "edit")
    _share(client, drawer, lea, "read")
    [message] = kims.heard(relay, "shared")
    assert (message["title"], message["text"]) == ("Tester hat „Urlaub Kroatien“ mit dir geteilt",
                                                   "Du kannst bearbeiten.")
    assert (message["drawer"], message["level"]) == (drawer, "edit")
    [english] = leas.heard(relay, "shared")
    assert (english["title"], english["text"]) == ("Tester shared “Urlaub Kroatien” with you", "You can read.")
    _share(client, drawer, kim, "read")
    assert client.delete(f"{SHARING}/{drawer}/people/{lea.id}").status_code in (200, 204)
    assert len(kims.heard(relay, "shared")) == 1 and len(leas.heard(relay, "shared")) == 1


# --- SRV-3 the silent nudge -------------------------------------------------------------------------------------------


def test_srv3_the_silent_nudge_at_most_once_a_minute_only_to_devices_that_understand_it(
        client: TestClient, team: dict[str, Any], relay: Relay) -> None:
    drawer = team["drawer"]
    widget = Phone(team["anna"], "iPhone", understands=[*KINDS, "changed"])
    plain = Phone(team["anna"], "iPad")
    device_push.forget()
    put_in(client, drawer, "eins.txt", b"1")
    assert device_push.send_quiet() >= 1
    [body] = widget.bodies(relay)
    assert body["quiet"] is True and body["collapse"] == "changed"
    assert widget.heard(relay) == [{"type": "changed", "title": "", "text": "", "account": team["anna"].id,
                                    "server": geraete.server_id()}]
    put_in(client, drawer, "zwei.txt", b"2")
    put_in(client, drawer, "drei.txt", b"3")
    clock.shift(timedelta(seconds=30))
    device_push.send_quiet()
    assert len(widget.bodies(relay)) == 1
    clock.shift(timedelta(seconds=31))
    device_push.send_quiet()
    assert len(widget.bodies(relay)) == 2
    clock.shift(timedelta(minutes=5))
    device_push.send_quiet()
    assert len(widget.bodies(relay)) == 2
    assert plain.bodies(relay) == []
    # "changed" is never a kind to pick.
    kinds = widget.http.get("/api/app/1/push/kinds").json()["kinds"]
    assert "changed" not in [kind["id"] for kind in kinds]


# --- SRV-9 the guest link in one step ---------------------------------------------------------------------------------


@pytest.fixture
def guest_address() -> None:
    with SessionLocal() as db:
        settings_service.save(db, {"guest_url": GUEST_URL})


def _ensure(http: TestClient, drawer: int, key: str | None = None) -> Any:
    return http.post(f"/api/drawers/{drawer}/guest-link/ensure",
                     headers={"Idempotency-Key": key} if key else {})


def test_srv9_ensure_makes_the_link_with_the_defaults_and_gives_the_same_one_again(
        client: TestClient, team: dict[str, Any], guest_address: None) -> None:
    drawer = team["drawer"]
    key = str(uuid.uuid4())
    first = _ensure(client, drawer, key)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["made"] is True and body["allowed"] is True
    assert body["link"]["url"].startswith(f"{GUEST_URL}/g/")
    assert {name: body["link"][name] for name in ("password", "limit", "picked", "used_up", "until")} == {
        "password": False, "limit": None, "picked": 0, "used_up": False, "until": None}
    assert _ensure(client, drawer, key).json() == body
    again = _ensure(client, drawer, str(uuid.uuid4())).json()
    assert again["made"] is False and again["link"]["url"] == body["link"]["url"]
    assert _ensure(client, drawer).json()["link"]["url"] == body["link"]["url"]
    # A password set meanwhile stays.
    assert client.patch(f"/api/drawers/{drawer}/guest-link", json={"password": "geheim-genug"}).status_code == 200
    assert _ensure(client, drawer).json()["link"]["password"] is True
    # The same key for another drawer is refused.
    other = make_drawer(client, "Anderes")["id"]
    reused = _ensure(client, other, key)
    assert reused.status_code == 409 and reused.json()["detail"]["code"] == "idempotency_key_reused"


def test_srv9_ensure_only_for_the_owner(client: TestClient, team: dict[str, Any], guest_address: None) -> None:
    with new_client(team["ben"]) as ben:
        answer = _ensure(ben, team["drawer"], str(uuid.uuid4()))
        assert answer.status_code == 403 and answer.json()["detail"]["code"] == "owner_only"
        assert _ensure(ben, 999999).status_code == 404
    assert client.get(f"/api/drawers/{team['drawer']}/guest-link").json()["link"] is None


def test_srv9_ensure_while_files_are_on_their_way_in_and_from_a_device(client: TestClient, team: dict[str, Any],
                                                                       guest_address: None) -> None:
    drawer = team["drawer"]
    assert start_upload(client, drawer, "gross.mov", 10_000).status_code == 201
    phone = Phone(team["owner"], "iPhone")
    answer = _ensure(phone.http, drawer, str(uuid.uuid4()))
    assert answer.status_code == 200, answer.text
    assert answer.json()["made"] is True and answer.json()["link"]["url"]


def test_srv9_ensure_in_a_drawer_that_stays_holds_30_days_and_refusals_of_the_server(
        client: TestClient, operator: Account, guest_address: None) -> None:
    stays = client.post("/api/drawers", json={"name": "Ablage", "content_days": 14})
    assert stays.status_code == 201, stays.text
    body = _ensure(client, stays.json()["id"], str(uuid.uuid4())).json()
    until = body["link"]["until"]
    assert until is not None
    from datetime import datetime

    days = (datetime.fromisoformat(until) - utcnow()).total_seconds() / 86400
    assert 29.9 < days <= 30.01
    with SessionLocal() as db:
        settings_service.save(db, {"guest_links": False})
    off = _ensure(client, make_drawer(client)["id"])
    assert off.status_code == 403 and off.json()["detail"]["code"] == "share_guest_off"
    with SessionLocal() as db:
        settings_service.save(db, {"guest_links": True, "guest_url": ""})
    plain = _ensure(client, make_drawer(client, "Ohne")["id"])
    assert plain.status_code == 409 and plain.json()["detail"]["code"] == "guest_needs_https"


def test_srv9_srv11_api_keys_ensure_only_with_write_and_never_reach_the_device_routes(
        client: TestClient, operator: Account, guest_address: None) -> None:
    """``deps.KEY_RIGHTS``: making a link is writing, as the link's own route; ``/api/app/1`` is for devices."""
    drawer = make_drawer(client)["id"]
    for right, status in (("read", 403), ("upload", 403), ("write", 200)):
        with program(make_key(client, right)) as widget:
            answer = _ensure(widget, drawer)
            assert answer.status_code == status, (right, answer.text)
            if status == 403:
                assert answer.json()["detail"]["code"] == "scope_missing"
            assert widget.put("/api/app/1/device/locale", json={"language": "de"}).status_code == 401
