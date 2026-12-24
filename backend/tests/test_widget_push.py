"""The push to the app's widgets, nextrans's part (``services/widget_push.py``): what "Zuletzt abgelegt" and "Läuft bald
ab" draw, that every way a drawer changes is heard of, and who is told. When and how often one goes, and what happens
when the relay refuses, is the shared module's (``tests/nexgeraete``, and its own tests)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app import clock
from app.db import SessionLocal
from app.main import app
from app.models import Account, ApiToken, WidgetPush, utcnow
from app.models_drawers import Drawer, Entry
from app.services import content, device_push, expiry, geraete
from app.services.widget_push import WIDGETS, picture

from .conftest import make_account, new_client, pair_device
from .drawer_helpers import later, make_drawer, new_folder, put_in, send, start_upload
from .test_trans11 import Guest, open_box
from .test_transios_etappe3 import DEVICE_HEADERS, GUEST_URL, _share

API = "/api/app/1"
#: Long enough for the next push to the same account.
NEXT = WIDGETS.gap + WIDGETS.quiet


class Relay:
    """What went out to widgets."""

    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []
        self.now = 1000.0

    def send(self, url: str, body: dict[str, Any]) -> int:
        if body.get("widget"):
            assert url.endswith("/v1/send")
            self.posts.append(body)
        return 200

    def after(self, seconds: float = NEXT) -> list[str]:
        """The tickets told once ``seconds`` have passed."""
        self.now += seconds
        self.posts.clear()
        WIDGETS.flush()
        return sorted(post["ticket"] for post in self.posts)


@pytest.fixture
def relay(monkeypatch: pytest.MonkeyPatch) -> Iterator[Relay]:
    found = Relay()
    monkeypatch.setattr(geraete.Hooks, "send", found.send)
    monkeypatch.setattr(WIDGETS, "clock", lambda: found.now)
    WIDGETS.forget()
    yield found
    WIDGETS.forget()


def person(name: str) -> tuple[Account, TestClient]:
    account = make_account(name)
    return account, new_client(account)


def phone(account: Account, ticket: str, name: str = "iPhone") -> TestClient:
    """A paired device with a widget."""
    device = TestClient(app, base_url="http://testserver",
                        headers={"Authorization": f"Bearer {pair_device(account.id, name)}", **DEVICE_HEADERS})
    assert device.put(f"{API}/widgets/push", json={"ticket": ticket}).is_success
    return device


def shown(account_id: int) -> dict[str, Any]:
    with SessionLocal() as db:
        return picture(geraete.GeraeteStore(db), account_id)


def rename_person(client: TestClient, name: str) -> None:
    answer = client.put("/api/me/profile", json={"display_name": name})
    assert answer.status_code == 200, answer.text


def test_the_way_is_named_only_while_there_is_a_relay(monkeypatch: pytest.MonkeyPatch) -> None:
    kim, _browser = person("kim")
    device = phone(kim, "w-kim")
    for address, named in (("https://relay.example", True), ("", False)):
        monkeypatch.setattr(geraete.get_settings(), "push_relay", address)
        assert ("widget_push" in device.get(f"{API}/hello").json()["features"]) is named
        assert ("widget_push" in device.get(f"{API}/me").json()["features"]) is named


def test_whoever_sees_the_drawer_is_told_and_nobody_else(relay: Relay) -> None:
    kim, kims = person("kim")
    anna, _annas = person("anna")
    olli, _ollis = person("olli")
    for account, ticket in ((kim, "w-kim"), (anna, "w-anna"), (olli, "w-olli")):
        phone(account, ticket)
    drawer = make_drawer(kims)["id"]
    _share(kims, drawer, anna, "read")
    relay.after()
    put_in(kims, drawer, "eins.txt", b"1")
    assert relay.after() == ["w-anna", "w-kim"]
    # Nothing about it travels, not even whose it is.
    assert all(set(post) == {"ticket", "widget", "collapse"} for post in relay.posts)


def test_every_way_a_drawer_changes_is_told(relay: Relay) -> None:
    kim, kims = person("kim")
    anna, annas = person("anna")
    phone(kim, "w-kim")
    phone(anna, "w-anna")
    # A new ticket hears once, whatever there is to show.
    WIDGETS.catch_up()
    assert relay.after() == ["w-anna", "w-kim"]

    def told(*tickets: str) -> None:
        assert relay.after() == sorted(tickets)

    drawer = make_drawer(kims)["id"]
    told("w-kim")
    _share(kims, drawer, anna, "edit")
    told("w-anna")
    first = put_in(annas, drawer, "eins.txt", b"1")
    told("w-anna", "w-kim")
    # "Neu" goes for the one who saw it, only there.
    assert kims.post(f"/api/drawers/{drawer}/seen").status_code == 204
    told("w-kim")
    assert annas.patch(f"/api/drawers/{drawer}/entries/{first}", json={"name": "zwei.txt"}).status_code == 200
    told("w-anna", "w-kim")
    assert kims.patch(f"/api/drawers/{drawer}", json={"name": "Dänemark"}).status_code == 200
    told("w-anna", "w-kim")
    assert kims.patch(f"/api/drawers/{drawer}", json={"color": "sky", "icon": "camera"}).status_code == 200
    told("w-anna", "w-kim")
    assert kims.post(f"/api/drawers/{drawer}/extend", json={"expires_at": later(9)}).status_code == 200
    told("w-anna", "w-kim")
    # Whose it is stands on a shared drawer, not on the own.
    rename_person(kims, "Kim Example")
    told("w-anna")
    assert annas.post(f"/api/drawers/{drawer}/entries/delete", json={"ids": [first]}).is_success
    told("w-anna", "w-kim")
    assert kims.delete(f"/api/sharing/drawer/{drawer}/people/{anna.id}").is_success
    told("w-anna")
    assert kims.delete(f"/api/drawers/{drawer}").status_code == 204
    told("w-kim")


def test_what_a_guest_drops_into_the_mailbox_is_told(relay: Relay, client: TestClient, operator: Account) -> None:
    assert client.put("/api/server/limits", json={"guest_url": GUEST_URL}).status_code == 200
    phone(operator, "w-olli")
    drawer = make_drawer(client)["id"]
    token = open_box(client, drawer)
    relay.after()
    with Guest(token) as guest:
        guest.opened()
        guest.drop("Von draußen.txt", b"hallo")
    assert relay.after() == ["w-olli"]


def test_what_no_widget_draws_costs_no_push(relay: Relay) -> None:
    kim, kims = person("kim")
    anna, _annas = person("anna")
    device = phone(kim, "w-kim")
    drawer = make_drawer(kims)["id"]
    newest = [put_in(kims, drawer, f"{number}.txt", b"1") for number in range(4)]
    relay.after()
    before = shown(kim.id)
    folder = new_folder(kims, drawer, "Belege")["id"]
    assert kims.post(f"/api/drawers/{drawer}/entries/move", json={"ids": [newest[-1]], "folder": folder}).is_success
    # The fourth file is under the lines, a share is Anna's business, and a visit writes the account's row.
    assert kims.patch(f"/api/drawers/{drawer}/entries/{newest[0]}", json={"name": "unten.txt"}).status_code == 200
    _share(kims, drawer, anna, "read")
    rename_person(kims, "Kim Example")
    assert device.get("/api/changes").status_code == 200
    # Half a file on its way in.
    started = start_upload(kims, drawer, "halb.bin", 10)
    assert send(kims, started.headers["Location"], b"12345").status_code == 204
    assert shown(kim.id) == before
    assert relay.after() == []


def test_a_visit_is_not_even_looked_at(relay: Relay) -> None:
    kim, kims = person("kim")
    phone(kim, "w-kim")
    relay.after()
    kims.get("/api/drawers")
    with SessionLocal() as db:
        row = db.get(Account, kim.id)
        assert row is not None
        row.last_seen_at = utcnow() + timedelta(minutes=5)
        db.commit()
    assert WIDGETS._waiting == {}


def test_an_end_coming_closer_is_no_change_but_the_end_is(relay: Relay) -> None:
    kim, kims = person("kim")
    phone(kim, "w-kim")
    drawer = make_drawer(kims, days=2)["id"]
    put_in(kims, drawer, "eins.txt", b"1")
    assert relay.after() == ["w-kim"]
    before = shown(kim.id)
    # Past midnight, into the last day ("läuft morgen ab" goes out) and into the last hour.
    for step in (timedelta(hours=26), timedelta(hours=21, minutes=30)):
        clock.shift(step)
        expiry.run()
        device_push.send_quiet()
        assert shown(kim.id) == before
        WIDGETS.catch_up()
        assert relay.after() == []
    clock.shift(timedelta(hours=1))
    expiry.run()
    assert relay.after() == ["w-kim"]
    assert shown(kim.id) == {"recent": {"files": [], "count": 0, "day": []}, "expiring": {"drawers": [], "count": 0}}


def test_what_runs_out_of_a_drawer_that_stays_is_told(relay: Relay) -> None:
    kim, kims = person("kim")
    phone(kim, "w-kim")
    drawer = make_drawer(kims)["id"]
    put_in(kims, drawer, "eins.txt", b"1")
    assert kims.post(f"/api/drawers/{drawer}/expiry", json={"content_days": 3}).status_code == 200
    relay.after()
    assert shown(kim.id)["expiring"]["drawers"] == []
    clock.shift(timedelta(days=4))
    with SessionLocal() as db:
        for row in db.scalars(select(Drawer)).all():
            assert content.sweep_drawer(db, row) == 1
    assert relay.after() == ["w-kim"]


def test_many_files_at_once_are_a_few_pushes(relay: Relay) -> None:
    """An upload of 60 files over ten minutes, one every ten seconds, told as the server's beat tells."""
    kim, kims = person("kim")
    phone(kim, "w-kim")
    drawer = make_drawer(kims)["id"]
    relay.after()
    relay.posts.clear()
    relay.now += NEXT
    for number in range(60):
        put_in(kims, drawer, f"IMG_{number}.txt", b"1")
        for _second in range(10):
            relay.now += 1
            WIDGETS.flush()
    assert len(relay.posts) == 2
    # And one more for how it ended.
    relay.now += WIDGETS.gap
    WIDGETS.flush()
    assert len(relay.posts) == 3


def test_the_device_that_put_it_in_is_not_told_but_the_others_are(relay: Relay) -> None:
    kim, kims = person("kim")
    mine = phone(kim, "w-iphone")
    phone(kim, "w-ipad", "iPad")
    drawer = make_drawer(kims)["id"]
    assert relay.after() == ["w-ipad", "w-iphone"]
    # The bytes end in a thread of their own (``uploads.stream_in``): who sent them is known there too.
    put_in(mine, drawer, "eins.txt", b"1")
    assert relay.after() == ["w-ipad"]
    assert mine.patch(f"/api/drawers/{drawer}", json={"name": "Dänemark"}).status_code == 200
    assert relay.after() == ["w-ipad"]
    # The next request of a browser is nobody's device.
    put_in(kims, drawer, "zwei.txt", b"2")
    assert relay.after() == ["w-ipad", "w-iphone"]


def test_a_change_taken_back_tells_nobody(relay: Relay) -> None:
    kim, kims = person("kim")
    phone(kim, "w-kim")
    make_drawer(kims)
    relay.after()
    with SessionLocal() as db:
        db.execute(update(Drawer).values(name="Nie"))
        db.rollback()
        db.commit()
    assert WIDGETS._waiting == {}
    with SessionLocal() as db:
        db.execute(update(Drawer).values(name="Doch"))
        db.commit()
    assert relay.after() == ["w-kim"]


def test_the_ticket_goes_with_its_device() -> None:
    kim, _kims = person("kim")
    device = phone(kim, "w-kim")
    with SessionLocal() as db:
        [row] = db.scalars(select(WidgetPush)).all()
        assert db.scalar(select(ApiToken.id)) == row.device_id
    assert device.delete(f"{API}/device").is_success
    with SessionLocal() as db:
        assert db.scalars(select(WidgetPush)).all() == []


def test_the_picture_holds_what_the_widgets_draw(relay: Relay) -> None:
    kim, kims = person("kim")
    _anna, annas = person("anna")
    rename_person(annas, "Anna Example")
    ids = [make_drawer(kims, f"Schublade {number}", days=10 - number)["id"] for number in range(5)]
    hers = make_drawer(annas, "Ihre", days=1)["id"]
    _share(annas, hers, kim, "read")
    old = put_in(kims, ids[0], "alt.txt", b"1")
    with SessionLocal() as db:
        db.execute(update(Entry).where(Entry.id == old).values(created_at=utcnow() - timedelta(days=3)))
        db.commit()
    files = [put_in(annas, hers, f"{number}.txt", b"1") for number in range(3)]
    found = shown(kim.id)
    assert [row[0] for row in found["recent"]["files"]] == files[::-1]
    assert all(row[3] is True and row[4:6] == [hers, "Ihre"] for row in found["recent"]["files"])
    assert (found["recent"]["count"], found["recent"]["day"][1]) == (4, 3)
    assert [row[0] for row in found["expiring"]["drawers"]] == [hers, *ids[:1:-1]]
    assert [row[5] for row in found["expiring"]["drawers"]] == ["Anna Example", "", "", ""]
    assert found["expiring"]["count"] == 6


def test_a_server_that_was_away_tells_what_happened_before(relay: Relay) -> None:
    kim, kims = person("kim")
    phone(kim, "w-kim")
    drawer = make_drawer(kims)["id"]
    relay.after()
    put_in(kims, drawer, "eins.txt", b"1")
    WIDGETS.forget()
    assert relay.after() == []
    WIDGETS.catch_up()
    assert relay.after() == ["w-kim"]


def test_the_clock_of_the_beat_is_the_real_one() -> None:
    assert WIDGETS.clock is time.monotonic
