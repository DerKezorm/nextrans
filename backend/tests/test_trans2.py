"""TRANS-2, drawers on the server's side: making one with its limits (EC-1, EC-2, EC-4, EC-9, EC-10, EC-12), the list
of the sidebar (AC-2, AC-3, AC-8), renaming and the look by the owner only (AC-4, AC-7, EC-3, EC-7, EC-13), deleting
for good (AC-5) while a download runs (EC-5), and what the accounts side counts. The page's side is
``frontend/src/trans2.test.tsx``."""

from __future__ import annotations

import asyncio
import io
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Account
from app.models_drawers import Drawer, DrawerShare, Entry
from app.routers import downloads
from app.services import account_cleanup, blobs, settings_service

from .conftest import make_account, new_client
from .drawer_helpers import later, make_drawer, put_in, share


def test_trans2_ac1_a_drawer_is_made_with_name_look_and_expiry(client: TestClient, operator: Account) -> None:
    moment = (datetime.now(UTC) + timedelta(days=7)).replace(second=31)
    made = client.post("/api/drawers", json={"name": "Urlaub Kroatien", "expires_at": moment.isoformat(),
                                             "color": "teal", "icon": "plane"})
    assert made.status_code == 201
    body = made.json()
    assert (body["name"], body["color"], body["icon"], body["level"]) == ("Urlaub Kroatien", "teal", "plane", "owner")
    # To the minute, as the dialog named it (TRANS-6 AC-8).
    assert datetime.fromisoformat(body["expires_at"]) == moment.replace(second=0, microsecond=0)
    assert body["owner"]["id"] == operator.id


def test_trans2_ec2_ec10_names_are_trimmed_empty_refused_and_no_slash(client: TestClient, operator: Account) -> None:
    assert make_drawer(client, "  Urlaub  ")["name"] == "Urlaub"
    for name, code in (("   ", "name_empty"), ("", "name_empty"), ("2025/2026", "name_slash")):
        refused = client.post("/api/drawers", json={"name": name, "expires_at": later()})
        assert refused.status_code == 422
        assert refused.json()["detail"]["code"] == code


def test_trans2_ec1_ec4_an_expiry_in_the_past_or_beyond_the_longest_duration_is_refused(client: TestClient,
                                                                                        operator: Account) -> None:
    past = client.post("/api/drawers", json={"name": "A", "expires_at": later(-1)})
    assert past.json()["detail"]["code"] == "expiry_past"
    far = client.post("/api/drawers", json={"name": "A", "expires_at": later(91)})
    assert far.status_code == 422
    assert far.json()["detail"] == {"code": "expiry_too_far", "message": "A drawer lasts at most 90 days.", "days": 90}
    assert client.post("/api/drawers", json={"name": "A", "expires_at": later(90)}).status_code == 201


def test_trans2_ec9_a_lowered_longest_duration_keeps_existing_drawers(client: TestClient, operator: Account) -> None:
    kept = make_drawer(client, "Lang", days=80)
    with SessionLocal() as db:
        settings_service.save(db, {"longest_days": 30})
    assert client.get(f"/api/drawers/{kept['id']}").json()["expires_at"] == kept["expires_at"]
    assert client.post("/api/drawers", json={"name": "B", "expires_at": later(31)}).status_code == 422
    assert client.post("/api/drawers", json={"name": "B", "expires_at": later(29)}).status_code == 201
    assert client.get("/api/drawers").json()["limits"]["longest_days"] == 30


def test_trans2_ec12_the_same_key_twice_makes_one_drawer(client: TestClient, operator: Account) -> None:
    first = make_drawer(client, "Einmal", key="dialog-1")
    second = make_drawer(client, "Einmal", key="dialog-1")
    assert first["id"] == second["id"]
    assert len(client.get("/api/drawers").json()["own"]) == 1


def test_trans2_ac2_ac8_the_list_is_sorted_by_expiry_soonest_first(client: TestClient, operator: Account) -> None:
    make_drawer(client, "Fotos für Oma", days=27)
    make_drawer(client, "Urlaub Kroatien", days=2)
    make_drawer(client, "Steuer 2026", days=6)
    listed = client.get("/api/drawers").json()
    assert [row["name"] for row in listed["own"]] == ["Urlaub Kroatien", "Steuer 2026", "Fotos für Oma"]
    assert listed["shared"] == []


def test_trans2_ac3_a_shared_drawer_stands_apart_with_its_owner(client: TestClient, operator: Account) -> None:
    anna = make_account("anna")
    with new_client(anna) as hers:
        wedding = make_drawer(hers, "Hochzeit Ida")
    share(wedding["id"], operator, "read")
    listed = client.get("/api/drawers").json()
    assert listed["own"] == []
    assert [(row["name"], row["level"], row["owner"]["name"]) for row in listed["shared"]] == [
        ("Hochzeit Ida", "read", "Anna")]


def test_trans2_ac4_ac7_the_owner_renames_and_changes_the_look_everybody_sees_it(client: TestClient,
                                                                                operator: Account) -> None:
    drawer = make_drawer(client, "Alt")
    ben = make_account("ben")
    share(drawer["id"], ben, "read")
    changed = client.patch(f"/api/drawers/{drawer['id']}", json={"name": "Neu", "color": "#123abc", "icon": "camera"})
    assert changed.status_code == 200
    with new_client(ben) as his:
        seen = his.get("/api/drawers").json()["shared"][0]
    assert (seen["name"], seen["color"], seen["icon"]) == ("Neu", "#123abc", "camera")
    assert client.patch(f"/api/drawers/{drawer['id']}", json={"color": "nope"}).status_code == 422


def test_trans2_ec3_ec7_an_editor_may_neither_delete_nor_rename_nor_restyle(client: TestClient,
                                                                           operator: Account) -> None:
    drawer = make_drawer(client)
    anna = make_account("anna")
    share(drawer["id"], anna, "edit")
    with new_client(anna) as hers:
        for answer in (hers.patch(f"/api/drawers/{drawer['id']}", json={"name": "Meins"}),
                       hers.patch(f"/api/drawers/{drawer['id']}", json={"icon": "star"}),
                       hers.delete(f"/api/drawers/{drawer['id']}")):
            assert answer.status_code == 403
            assert answer.json()["detail"]["code"] == "owner_only"
    assert client.get(f"/api/drawers/{drawer['id']}").json()["name"] == "Urlaub Kroatien"


def test_trans2_ec13_whoever_saves_last_wins(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    with new_client(operator) as other_window:
        other_window.patch(f"/api/drawers/{drawer['id']}", json={"name": "Erster"})
    client.patch(f"/api/drawers/{drawer['id']}", json={"name": "Zweiter"})
    assert client.get(f"/api/drawers/{drawer['id']}").json()["name"] == "Zweiter"


def test_trans2_ac5_deleting_takes_everything_for_everybody_at_once(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    entry = put_in(client, drawer["id"], "Reiseplan.pdf", b"%PDF-1.7 plan")
    with SessionLocal() as db:
        blob = db.get(Entry, entry).blob
    anna = make_account("anna")
    share(drawer["id"], anna, "edit")
    listed = client.get("/api/drawers").json()["own"][0]
    assert (listed["files"], listed["bytes"]) == (1, len(b"%PDF-1.7 plan"))
    assert client.delete(f"/api/drawers/{drawer['id']}").status_code == 204
    assert not blobs.path_of(blob).exists()
    with SessionLocal() as db:
        assert db.scalars(select(DrawerShare)).all() == []
        assert db.scalars(select(Entry)).all() == []
    with new_client(anna) as hers:
        assert hers.get(f"/api/drawers/{drawer['id']}").status_code == 404
        assert hers.get(f"/api/downloads/entries/{entry}").status_code == 404
    # A second click on "Endgültig löschen" (EC-12) finds nothing left.
    assert client.delete(f"/api/drawers/{drawer['id']}").status_code == 404


def test_trans2_ec5_a_download_in_progress_runs_to_its_end_a_new_one_is_refused(client: TestClient,
                                                                               operator: Account) -> None:
    data = bytes(range(256)) * 16384  # 4 MB: several pieces
    drawer = make_drawer(client)
    entry = put_in(client, drawer["id"], "Strand.mov", data)
    # The answer as the server streams it, read piece by piece (the test client would read it whole first).
    running = downloads.download_file(entry, _request(), operator).body_iterator
    assert asyncio.run(_delete_while(running, client, drawer["id"])) == data
    assert client.get(f"/api/downloads/entries/{entry}").status_code == 404


def test_trans2_ec5_a_zip_in_progress_runs_to_its_end_too(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    put_in(client, drawer["id"], "a.bin", b"a" * (3 * 1024 * 1024))
    put_in(client, drawer["id"], "b.bin", b"b" * (3 * 1024 * 1024))
    running = downloads.download_zip(drawer["id"], operator).body_iterator
    received = asyncio.run(_delete_while(running, client, drawer["id"]))
    with zipfile.ZipFile(io.BytesIO(received)) as archive:
        assert sorted(archive.namelist()) == ["a.bin", "b.bin"]
        assert archive.read("b.bin") == b"b" * (3 * 1024 * 1024)
    # The file held by the ZIP went when it ended.
    assert list((blobs.root() / "blobs").glob("*/*")) == []
    assert client.get(f"/api/downloads/drawers/{drawer['id']}/zip").status_code == 404


def _request() -> Request:
    return Request({"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b""})


async def _delete_while(stream: AsyncIterator[bytes | str], client: TestClient, drawer_id: int) -> bytes:
    """The first piece, then the owner deletes the drawer, then the rest."""
    pieces = [await anext(stream)]
    deleted = await asyncio.to_thread(client.delete, f"/api/drawers/{drawer_id}")
    assert deleted.status_code == 204
    pieces.extend([piece async for piece in stream])
    return b"".join(piece if isinstance(piece, bytes) else piece.encode() for piece in pieces)


def test_trans2_an_expired_drawer_reaches_nobody(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    with SessionLocal() as db:
        db.get(Drawer, drawer["id"]).expires_at = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()
    # The owner hears that it ran out (TRANS-6 AC-7), nobody else that it was there.
    gone = client.get(f"/api/drawers/{drawer['id']}")
    assert (gone.status_code, gone.json()["detail"]["code"]) == (410, "drawer_expired")
    with new_client(make_account("stranger")) as other:
        assert other.get(f"/api/drawers/{drawer['id']}").status_code == 404
    assert client.get("/api/drawers").json()["own"] == []


def test_trans2_the_question_before_deleting_an_account_counts_its_drawers(client: TestClient,
                                                                          operator: Account) -> None:
    ben = make_account("ben")
    with new_client(ben) as his:
        drawer = make_drawer(his)
        put_in(his, drawer["id"], "a.txt", b"12345")
    share(drawer["id"], operator, "read")
    with SessionLocal() as db:
        found = account_cleanup.counts(db, ben.id)
    assert (found.drawers, found.files, found.shared, found.bytes) == (1, 1, 1, 5)
    assert client.get(f"/api/accounts/{ben.id}/impact").json()["drawers"] == 1


def test_trans2_an_account_gone_for_good_takes_its_drawers_but_not_what_it_put_elsewhere(
        client: TestClient, operator: Account) -> None:
    from app.services.konten_store import KontenStore

    drawer = make_drawer(client)
    ben = make_account("ben")
    share(drawer["id"], ben, "edit")
    with new_client(ben) as his:
        own = make_drawer(his, "Bens")
        put_in(his, drawer["id"], "von-ben.txt", b"hi")
    with SessionLocal() as db:
        KontenStore(db).purge_account(ben.id)
        db.commit()
        assert db.get(Drawer, own["id"]) is None
        kept = db.scalars(select(Entry).where(Entry.drawer_id == drawer["id"])).one()
        assert kept.added_by is None
