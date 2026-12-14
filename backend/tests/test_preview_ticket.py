"""A short-lived address that plays a preview without headers (nextrans-ios: AVPlayer fetches a video by itself and
cannot carry the device's key): ``POST /api/previews/entries/{id}/ticket`` gives the preview's address with ``?t=``.
It works in ranges, is bound to the account, the file and the way it was asked for, runs out after 6 hours, ends
when the share is taken back, the file is deleted, the device disconnected, the key revoked or the session signed out,
and is never a pickup nor "seen"."""

from __future__ import annotations

import io
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import clock
from app.db import SessionLocal
from app.main import app
from app.models import Account
from app.models_drawers import Delivery, Pickup
from app.routers import geraete as geraete_router
from app.services import geraete, preview_tickets
from app.services.konten_store import KontenStore
from app.vendor.nexkonten import manage

from .conftest import make_account, new_client, pair_device
from .drawer_helpers import make_drawer, put_in, share

FILM = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 16
DEVICE_HEADERS = {"X-Nex-App": "nextrans-ios/1.0.0 (iPhone; iOS 26.1)"}


def _device(token: str) -> TestClient:
    return TestClient(app, base_url="http://testserver", headers={"Authorization": f"Bearer {token}", **DEVICE_HEADERS})


def _player() -> TestClient:
    """What AVPlayer is: no cookie, no key, no tab header."""
    return TestClient(app, base_url="http://testserver")


def _ticket(caller: TestClient, entry_id: int) -> dict:
    answer = caller.post(f"/api/previews/entries/{entry_id}/ticket")
    assert answer.status_code == 200, answer.text
    return answer.json()


def _code(answer) -> str:  # type: ignore[no-untyped-def]
    return answer.json()["detail"]["code"]


@pytest.fixture
def kim() -> Account:
    return make_account("kim")


@pytest.fixture
def drawer(client: TestClient, operator: Account, kim: Account) -> int:
    made = int(make_drawer(client)["id"])
    share(made, kim, "read")
    return made


@pytest.fixture
def film(client: TestClient, drawer: int) -> int:
    return put_in(client, drawer, "Strand.mov", FILM)


@pytest.fixture
def phone(kim: Account) -> TestClient:
    return _device(pair_device(kim.id, "Kims iPhone"))


def test_a_device_gets_an_address_that_plays_without_headers(phone: TestClient, film: int) -> None:
    before = clock.now()
    made = _ticket(phone, film)
    url = urlsplit(made["url"])
    assert url.path == f"/api/previews/entries/{film}/content" and set(parse_qs(url.query)) == {"t"}
    until = datetime.fromisoformat(made["expires_at"])
    assert until.tzinfo is not None
    assert before + timedelta(hours=6, minutes=-1) < until <= before + timedelta(hours=6, seconds=1)
    played = _player().get(made["url"])
    assert played.status_code == 200, played.text
    assert played.content == FILM
    assert played.headers["content-type"] == "video/mp4"
    assert played.headers["accept-ranges"] == "bytes"
    assert played.headers["cache-control"] == "private, no-store"
    # Without the ticket the same address asks for a sign-in, as before.
    assert _player().get(url.path).status_code == 401


def test_the_address_plays_in_ranges(phone: TestClient, film: int) -> None:
    url = _ticket(phone, film)["url"]
    player = _player()
    first = player.get(url, headers={"Range": "bytes=0-1"})
    assert first.status_code == 206 and first.content == FILM[:2]
    assert first.headers["content-range"] == f"bytes 0-1/{len(FILM)}"
    middle = player.get(url, headers={"Range": "bytes=1000-1999"})
    assert middle.status_code == 206 and middle.content == FILM[1000:2000]
    rest = player.get(url, headers={"Range": f"bytes={len(FILM) - 10}-"})
    assert rest.status_code == 206 and rest.content == FILM[-10:]


def test_it_runs_out_after_six_hours(phone: TestClient, film: int) -> None:
    url = _ticket(phone, film)["url"]
    clock.shift(timedelta(hours=6, minutes=-1))
    assert _player().get(url, headers={"Range": "bytes=0-1"}).status_code == 206
    clock.shift(timedelta(minutes=2))
    late = _player().get(url, headers={"Range": "bytes=0-1"})
    assert late.status_code == 403 and _code(late) == "ticket_invalid"
    # A new ticket plays again.
    assert _player().get(_ticket(phone, film)["url"], headers={"Range": "bytes=0-1"}).status_code == 206


def test_it_is_bound_to_the_account_and_the_file(client: TestClient, drawer: int, film: int,
                                                  phone: TestClient) -> None:
    other = put_in(client, drawer, "Hafen.mp4", FILM)
    ticket = parse_qs(urlsplit(_ticket(phone, film)["url"]).query)["t"][0]
    player = _player()
    # The same ticket on another file of the same drawer.
    moved = player.get(f"/api/previews/entries/{other}/content", params={"t": ticket})
    assert moved.status_code == 403 and _code(moved) == "ticket_invalid"
    # Another account or another file written into the ticket breaks its signature.
    account, entry, source, until, signature = ticket.split(".")
    forgeries = {
        film: (f"1.{entry}.{source}.{until}.{signature}", f"{account}.{entry}.{source}.{int(until) + 3600}.{signature}",
               f"{account}.{entry}.d999.{until}.{signature}", "nothing"),
        other: (f"{account}.{other}.{source}.{until}.{signature}",),
    }
    for entry_id, forged in forgeries.items():
        for raw in forged:
            answer = player.get(f"/api/previews/entries/{entry_id}/content", params={"t": raw})
            assert answer.status_code == 403 and _code(answer) == "ticket_invalid", raw
    # A guest's ticket is no preview ticket, even with the same numbers.
    from app.services import tickets

    guest, _ = tickets.make("guest-ticket", [account, entry, source], timedelta(minutes=30))
    assert _code(player.get(f"/api/previews/entries/{film}/content", params={"t": guest})) == "ticket_invalid"
    # An account that does not reach the drawer gets no ticket at all.
    stranger = _device(pair_device(make_account("carla").id))
    assert stranger.post(f"/api/previews/entries/{film}/ticket").status_code == 404


def test_taking_the_share_back_ends_it(client: TestClient, drawer: int, film: int, kim: Account,
                                       phone: TestClient) -> None:
    url = _ticket(phone, film)["url"]
    assert client.delete(f"/api/sharing/drawer/{drawer}/people/{kim.id}").status_code == 200
    gone = _player().get(url)
    assert gone.status_code == 404 and _code(gone) == "not_found"


def test_deleting_the_file_ends_it(client: TestClient, drawer: int, film: int, phone: TestClient) -> None:
    url = _ticket(phone, film)["url"]
    assert client.post(f"/api/drawers/{drawer}/entries/delete", json={"ids": [film]}).json() == {"deleted": 1}
    assert _player().get(url).status_code == 404


def test_the_way_in_ending_ends_it(client: TestClient, operator: Account, film: int, kim: Account) -> None:
    """A disconnected device, a blocked account, a revoked key, a signed-out browser: the tickets they took go."""
    phone = _device(pair_device(kim.id))
    url = _ticket(phone, film)["url"]
    with SessionLocal() as db:
        manage.block(KontenStore(db), kim.id, actor_id=operator.id, actor_confirmed=True)
    assert _code(_player().get(url)) == "ticket_invalid"
    with SessionLocal() as db:
        manage.unblock(KontenStore(db), kim.id, actor_id=operator.id, actor_confirmed=True)
    assert _player().get(url).status_code == 200
    with SessionLocal() as db:
        geraete.disconnect_all(db, kim.id)
        db.commit()
    assert _code(_player().get(url)) == "ticket_invalid"

    with new_client(kim) as browser:
        made = browser.post("/api/connections/keys", json={"kind": "api", "name": "Widget", "right": "read",
                                                           "days": 90})
        assert made.status_code == 201, made.text
        program = TestClient(app, base_url="http://testserver",
                             headers={"Authorization": f"Bearer {made.json()['secret']}"})
        by_key = _ticket(program, film)["url"]
        assert _player().get(by_key).status_code == 200
        key_id = browser.get("/api/connections/keys").json()["keys"][0]["id"]
        assert browser.delete(f"/api/connections/keys/{key_id}").status_code == 204
        assert _code(_player().get(by_key)) == "ticket_invalid"

        in_browser = _ticket(browser, film)["url"]
        assert _player().get(in_browser).status_code == 200
        assert browser.post("/api/auth/logout").status_code == 204
        assert _code(_player().get(in_browser)) == "ticket_invalid"


def test_playing_is_no_pickup_and_does_not_see_the_file(client: TestClient, drawer: int, film: int,
                                                        phone: TestClient) -> None:
    url = _ticket(phone, film)["url"]
    player = _player()
    assert player.get(url).content == FILM
    assert player.get(url, headers={"Range": f"bytes=0-{len(FILM) - 1}"}).status_code == 206
    with SessionLocal() as db:
        assert db.scalars(select(Pickup)).all() == []
        assert db.scalars(select(Delivery)).all() == []
    fresh = {row["id"] for row in phone.get(f"/api/drawers/{drawer}").json()["entries"] if row["new"]}
    assert film in fresh


def test_a_heic_photo_gets_the_address_of_its_picture_and_a_text_none(client: TestClient, drawer: int,
                                                                      phone: TestClient) -> None:
    import pillow_heif

    pillow_heif.register_heif_opener()
    data = io.BytesIO()
    Image.new("RGB", (320, 240), (40, 120, 200)).save(data, "HEIF")
    photo = put_in(client, drawer, "IMG_0412.heic", data.getvalue())
    url = _ticket(phone, photo)["url"]
    parts = urlsplit(url)
    assert parts.path == f"/api/previews/entries/{photo}/view" and set(parse_qs(parts.query)) == {"s", "t"}
    shown = _player().get(url)
    assert shown.status_code == 200 and shown.headers["content-type"] == "image/webp"
    note = put_in(client, drawer, "Notiz.txt", "Grüße aus Split".encode())
    refused = phone.post(f"/api/previews/entries/{note}/ticket")
    assert refused.status_code == 404 and _code(refused) == "no_preview"


def test_a_read_key_may_take_a_ticket_and_the_features_name_it(kim: Account, film: int) -> None:
    from app.deps import key_reaches

    assert key_reaches("read", "POST", f"/api/previews/entries/{film}/ticket") is None
    assert "preview_ticket" in geraete_router.features()
    assert preview_tickets.LASTS == timedelta(hours=6)
