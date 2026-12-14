"""TRANS-4, what lies in a drawer on the server's side: downloading a file unchanged (AC-3) and as ZIP (AC-4, AC-10,
EC-3, EC-4, EC-10), deleting (AC-5, EC-2, EC-13), moving (AC-11, EC-5, EC-9), renaming (EC-8, EC-11, EC-15), what
"Lesen" may not do (AC-6), and who put a file in (AC-1, EC-7, EC-14). The page's side is
``frontend/src/trans4.test.tsx``."""

from __future__ import annotations

import asyncio
import hashlib
import io
import sqlite3
import time
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Account
from app.models_drawers import FILE, Entry
from app.routers import downloads
from app.services import backup_hooks, blobs
from app.vendor.nexsicherung import tools

from .conftest import make_account, new_client
from .drawer_helpers import contents, later, make_drawer, names, new_folder, put_in, share, start_upload


def _zip(client: TestClient, url: str) -> zipfile.ZipFile:
    answer = client.get(url)
    assert answer.status_code == 200, answer.text
    assert answer.headers["content-type"] == "application/zip"
    return zipfile.ZipFile(io.BytesIO(answer.content))


def _trip(client: TestClient) -> tuple[int, dict[str, int]]:
    """A drawer "Urlaub Kroatien" with Fotos/Tag 1/Abend, an empty folder and a plan on top."""
    drawer = make_drawer(client)
    photos = new_folder(client, drawer["id"], "Fotos")
    day = new_folder(client, drawer["id"], "Tag 1", photos["id"])
    evening = new_folder(client, drawer["id"], "Abend", day["id"])
    empty = new_folder(client, drawer["id"], "leer")
    ids = {
        "photos": photos["id"], "day": day["id"], "evening": evening["id"], "empty": empty["id"],
        "plan": put_in(client, drawer["id"], "Reiseplan.pdf", b"%PDF plan"),
        "harbour": put_in(client, drawer["id"], "Hafen.jpg", b"jpeg harbour", folder=photos["id"]),
        "sunset": put_in(client, drawer["id"], "Sonnenuntergang.jpg", b"jpeg sunset", folder=evening["id"]),
    }
    return drawer["id"], ids


def test_trans4_ac1_ec7_the_list_says_who_put_each_file_in_and_when(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    anna = make_account("anna")
    share(drawer["id"], anna, "edit")
    put_in(client, drawer["id"], "a.txt", b"a")
    with new_client(anna) as hers:
        put_in(hers, drawer["id"], "b.txt", b"bb")
    rows = {row["name"]: row for row in contents(client, drawer["id"])}
    assert rows["a.txt"]["added_by"]["name"] == "Tester"
    assert rows["b.txt"]["added_by"]["name"] == "Anna"
    assert rows["b.txt"]["created_at"]
    from app.services.konten_store import KontenStore

    with SessionLocal() as db:
        KontenStore(db).purge_account(anna.id)
        db.commit()
    rows = {row["name"]: row for row in contents(client, drawer["id"])}
    # Still there, "von gelöschtem Konto" (EC-7).
    assert rows["b.txt"]["added_by"] is None
    assert client.get(f"/api/downloads/entries/{rows['b.txt']['id']}").content == b"bb"


def test_trans4_ac3_a_file_comes_back_unchanged_with_ranges(client: TestClient, operator: Account) -> None:
    data = bytes(range(256)) * 9000
    drawer = make_drawer(client)
    entry = put_in(client, drawer["id"], "Strand.mov", data)
    answer = client.get(f"/api/downloads/entries/{entry}")
    assert hashlib.sha256(answer.content).hexdigest() == hashlib.sha256(data).hexdigest()
    assert answer.headers["content-length"] == str(len(data))
    assert answer.headers["content-disposition"].startswith("attachment;")
    part = client.get(f"/api/downloads/entries/{entry}", headers={"Range": "bytes=1000-1999"})
    assert (part.status_code, part.content) == (206, data[1000:2000])
    assert part.headers["content-range"] == f"bytes 1000-1999/{len(data)}"
    tail = client.get(f"/api/downloads/entries/{entry}", headers={"Range": "bytes=-10"})
    assert tail.content == data[-10:]
    assert client.get(f"/api/downloads/entries/{entry}", headers={"Range": f"bytes={len(data)}-"}).status_code == 416


def test_trans4_ac4_a_folder_and_the_whole_drawer_as_zip_keep_the_structure(client: TestClient,
                                                                           operator: Account) -> None:
    drawer, ids = _trip(client)
    whole = _zip(client, f"/api/downloads/drawers/{drawer}/zip")
    assert sorted(whole.namelist()) == ["Fotos/", "Fotos/Hafen.jpg", "Fotos/Tag 1/", "Fotos/Tag 1/Abend/",
                                        "Fotos/Tag 1/Abend/Sonnenuntergang.jpg", "Reiseplan.pdf", "leer/"]
    assert whole.read("Fotos/Tag 1/Abend/Sonnenuntergang.jpg") == b"jpeg sunset"
    answer = client.get(f"/api/downloads/drawers/{drawer}/zip")
    assert "Urlaub%20Kroatien.zip" in answer.headers["content-disposition"]
    folder = _zip(client, f"/api/downloads/drawers/{drawer}/zip?folder={ids['photos']}")
    assert sorted(folder.namelist()) == ["Hafen.jpg", "Tag 1/", "Tag 1/Abend/", "Tag 1/Abend/Sonnenuntergang.jpg"]


def test_trans4_ec3_a_zip_of_several_gigabytes_starts_at_once(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    blob = blobs.new_id()
    size = 5 * 1024**3
    with open(blobs.place(blob), "wb") as handle:
        handle.truncate(size)  # sparse: 5 GB without writing them
    with SessionLocal() as db:
        from app.services import entries

        entries.insert(db, Entry(drawer_id=drawer["id"], parent_id=None, kind=FILE, name="Film.mkv", size=size,
                                 blob=blob, added_by=operator.id))
    started = time.monotonic()
    stream = downloads.download_zip(drawer["id"], operator).body_iterator
    first = asyncio.run(_first(stream))
    assert time.monotonic() - started < 1
    assert first.startswith(b"PK\x03\x04")


async def _first(stream: AsyncIterator[bytes | str]) -> bytes:
    piece = await anext(stream)
    await stream.aclose()  # type: ignore[attr-defined]
    return piece if isinstance(piece, bytes) else piece.encode()


def test_trans4_ec4_names_with_umlauts_emoji_and_200_characters_stay_right(client: TestClient,
                                                                          operator: Account) -> None:
    drawer = make_drawer(client)
    long = "Ä" * 190 + "🙂.jpg"
    names_in = ["Grüße aus Split 🌊.txt", long, "a\\b.txt"]
    for name in names_in:
        put_in(client, drawer["id"], name, name.encode())
    assert names(client, drawer["id"]) == sorted(names_in)
    entry = next(row["id"] for row in contents(client, drawer["id"]) if row["name"] == names_in[0])
    disposition = client.get(f"/api/downloads/entries/{entry}").headers["content-disposition"]
    assert "filename*=UTF-8''Gr%C3%BC%C3%9Fe%20aus%20Split%20%F0%9F%8C%8A.txt" in disposition
    archive = _zip(client, f"/api/downloads/drawers/{drawer['id']}/zip")
    assert sorted(archive.namelist()) == sorted(["Grüße aus Split 🌊.txt", long, "a_b.txt"])
    assert archive.read(long) == long.encode()


def test_trans4_ec10_a_zip_leaves_out_missing_files(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    put_in(client, drawer["id"], "da.txt", b"da")
    lost = put_in(client, drawer["id"], "weg.txt", b"weg")
    with SessionLocal() as db:
        db.get(Entry, lost).missing = True
        db.commit()
    assert _zip(client, f"/api/downloads/drawers/{drawer['id']}/zip").namelist() == ["da.txt"]
    # EC-6: no download; it can be deleted.
    refused = client.get(f"/api/downloads/entries/{lost}")
    assert (refused.status_code, refused.json()["detail"]["code"]) == (404, "file_missing")
    assert client.post(f"/api/drawers/{drawer['id']}/entries/delete", json={"ids": [lost]}).json() == {"deleted": 1}


def test_trans4_ac5_ac10_a_choice_as_zip_moved_and_deleted(client: TestClient, operator: Account) -> None:
    drawer, ids = _trip(client)
    chosen = [ids["plan"], ids["harbour"], ids["day"]]
    ticket = client.post(f"/api/drawers/{drawer}/zip", json={"ids": chosen})
    assert ticket.status_code == 200
    archive = _zip(client, ticket.json()["url"])
    assert sorted(archive.namelist()) == ["Hafen.jpg", "Reiseplan.pdf", "Tag 1/", "Tag 1/Abend/",
                                          "Tag 1/Abend/Sonnenuntergang.jpg"]
    # Twice is fine (EC-13): the same choice again.
    assert _zip(client, ticket.json()["url"]).namelist() == archive.namelist()
    moved = client.post(f"/api/drawers/{drawer}/entries/move", json={"ids": [ids["plan"], ids["harbour"]],
                                                                      "target_id": ids["empty"]})
    assert moved.json() == {"moved": 2}
    assert names(client, drawer, ids["empty"]) == ["Hafen.jpg", "Reiseplan.pdf"]
    with SessionLocal() as db:
        sunset_blob = db.get(Entry, ids["sunset"]).blob
    deleted = client.post(f"/api/drawers/{drawer}/entries/delete", json={"ids": [ids["photos"], ids["plan"]]})
    assert deleted.json() == {"deleted": 5}
    assert names(client, drawer) == ["leer"]
    assert not blobs.path_of(sunset_blob).exists()
    with new_client(operator) as other_window:
        assert other_window.get(f"/api/downloads/entries/{ids['sunset']}").status_code == 404
    # A second click finds nothing left (EC-13).
    again = client.post(f"/api/drawers/{drawer}/entries/delete", json={"ids": [ids["photos"], ids["plan"]]})
    assert again.json() == {"deleted": 0}


def test_trans4_a_zip_ticket_belongs_to_its_account(client: TestClient, operator: Account) -> None:
    drawer, ids = _trip(client)
    url = client.post(f"/api/drawers/{drawer}/zip", json={"ids": [ids["plan"]]}).json()["url"]
    anna = make_account("anna")
    share(drawer, anna, "read")
    with new_client(anna) as hers:
        assert hers.get(url).status_code == 404
    other = make_drawer(client, "Andere")
    assert client.post(f"/api/drawers/{other['id']}/zip", json={"ids": [ids["plan"]]}).status_code == 404


def test_trans4_ac11_ec5_moving_stays_in_the_drawer_and_never_into_itself(client: TestClient,
                                                                          operator: Account) -> None:
    drawer, ids = _trip(client)
    for target in (ids["photos"], ids["day"], ids["evening"]):
        refused = client.post(f"/api/drawers/{drawer}/entries/move", json={"ids": [ids["photos"]],
                                                                            "target_id": target})
        assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "move_into_itself")
    other = make_drawer(client, "Andere")
    elsewhere = new_folder(client, other["id"], "Ziel")
    refused = client.post(f"/api/drawers/{drawer}/entries/move", json={"ids": [ids["plan"]],
                                                                        "target_id": elsewhere["id"]})
    assert refused.status_code == 404
    refused = client.post(f"/api/drawers/{other['id']}/entries/move", json={"ids": [ids["plan"]],
                                                                             "target_id": elsewhere["id"]})
    assert refused.status_code == 404
    # Up to the top is fine.
    assert client.post(f"/api/drawers/{drawer}/entries/move", json={"ids": [ids["evening"]],
                                                                     "target_id": None}).json() == {"moved": 1}
    assert names(client, drawer) == ["Abend", "Fotos", "Reiseplan.pdf", "leer"]


def test_trans4_ec9_moving_onto_a_taken_name_numbers_the_moved_one(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    target = new_folder(client, drawer["id"], "Ziel")
    put_in(client, drawer["id"], "Reiseplan.pdf", b"old", folder=target["id"])
    moved = put_in(client, drawer["id"], "reiseplan.pdf", b"new")
    client.post(f"/api/drawers/{drawer['id']}/entries/move", json={"ids": [moved], "target_id": target["id"]})
    assert names(client, drawer["id"], target["id"]) == ["Reiseplan.pdf", "reiseplan (2).pdf"]


def test_trans4_ec8_ec11_renaming(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    put_in(client, drawer["id"], "Reiseplan.pdf", b"x")
    other = put_in(client, drawer["id"], "Notizen.txt", b"y")
    url = f"/api/drawers/{drawer['id']}/entries/{other}"
    for name in ("Reiseplan.pdf", "reiseplan.pdf"):
        refused = client.patch(url, json={"name": name})
        assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "name_taken_entry")
    for name, code in (("   ", "name_empty"), ("a/b", "name_slash")):
        assert client.patch(url, json={"name": name}).json()["detail"]["code"] == code
    assert client.patch(url, json={"name": "  a  "}).json()["name"] == "a"
    # Only the case of its own name: allowed.
    assert client.patch(url, json={"name": "A"}).json()["name"] == "A"


def test_trans4_ec15_two_accounts_rename_one_after_the_other_the_second_wins(client: TestClient,
                                                                            operator: Account) -> None:
    drawer = make_drawer(client)
    entry = put_in(client, drawer["id"], "a.txt", b"x")
    anna = make_account("anna")
    share(drawer["id"], anna, "edit")
    client.patch(f"/api/drawers/{drawer['id']}/entries/{entry}", json={"name": "erst.txt"})
    with new_client(anna) as hers:
        hers.patch(f"/api/drawers/{drawer['id']}/entries/{entry}", json={"name": "zweit.txt"})
    assert names(client, drawer["id"]) == ["zweit.txt"]


def test_trans4_ac6_with_read_only_nothing_changes(client: TestClient, operator: Account) -> None:
    drawer, ids = _trip(client)
    ben = make_account("ben")
    share(drawer, ben, "read")
    with new_client(ben) as his:
        assert his.get(f"/api/drawers/{drawer}").json()["level"] == "read"
        assert his.get(f"/api/downloads/entries/{ids['plan']}").content == b"%PDF plan"
        assert his.get(f"/api/downloads/drawers/{drawer}/zip").status_code == 200
        for answer in (his.patch(f"/api/drawers/{drawer}/entries/{ids['plan']}", json={"name": "x"}),
                       his.post(f"/api/drawers/{drawer}/entries/move", json={"ids": [ids["plan"]],
                                                                             "target_id": ids["empty"]}),
                       his.post(f"/api/drawers/{drawer}/entries/delete", json={"ids": [ids["plan"]]})):
            assert (answer.status_code, answer.json()["detail"]["code"]) == (403, "read_only")
    stranger = make_account("fremd")
    with new_client(stranger) as theirs:
        assert theirs.get(f"/api/downloads/entries/{ids['plan']}").status_code == 404
        assert theirs.get(f"/api/downloads/drawers/{drawer}/zip").status_code == 404
        assert theirs.get(f"/api/drawers/{drawer}").status_code == 404


def test_trans4_ec2_a_file_deleted_while_downloading_runs_to_its_end(client: TestClient, operator: Account) -> None:
    data = bytes(range(256)) * 16384
    drawer = make_drawer(client)
    entry = put_in(client, drawer["id"], "Strand.mov", data)

    async def run() -> bytes:
        stream = downloads.download_file(entry, _plain_request(), operator).body_iterator
        pieces = [await anext(stream)]
        answer = await asyncio.to_thread(client.post, f"/api/drawers/{drawer['id']}/entries/delete",
                                         json={"ids": [entry]})
        assert answer.json() == {"deleted": 1}
        pieces.extend([piece async for piece in stream])
        return b"".join(piece if isinstance(piece, bytes) else piece.encode() for piece in pieces)

    assert asyncio.run(run()) == data
    assert client.get(f"/api/downloads/entries/{entry}").status_code == 404
    with SessionLocal() as db:
        assert db.scalars(select(Entry)).all() == []


def _plain_request():
    from fastapi import Request

    return Request({"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b""})


def test_trans4_ec14_a_session_that_ended_changes_nothing(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    entry = put_in(client, drawer["id"], "a.txt", b"x")
    with new_client() as signed_out:
        for answer in (signed_out.patch(f"/api/drawers/{drawer['id']}/entries/{entry}", json={"name": "b"}),
                       signed_out.post(f"/api/drawers/{drawer['id']}/entries/delete", json={"ids": [entry]}),
                       signed_out.get(f"/api/downloads/entries/{entry}")):
            assert (answer.status_code, answer.json()["detail"]["code"]) == (401, "sign_in_required")
    assert names(client, drawer["id"]) == ["a.txt"]


# --- Empty files ------------------------------------------------------------------------------------------------------


def test_trans4_ac4_ac10_an_empty_file_comes_along_in_every_zip_and_is_not_missing_after_a_restore(
        client: TestClient, operator: Account, tmp_path: Path) -> None:
    drawer = make_drawer(client)
    folder = new_folder(client, drawer["id"], "Ordner")
    empty = put_in(client, drawer["id"], "leer.txt", b"", folder=folder["id"])
    full = put_in(client, drawer["id"], "voll.txt", b"voll")
    whole = _zip(client, f"/api/downloads/drawers/{drawer['id']}/zip")
    assert sorted(whole.namelist()) == ["Ordner/", "Ordner/leer.txt", "voll.txt"]
    assert whole.read("Ordner/leer.txt") == b"" and whole.testzip() is None
    ticket = client.post(f"/api/drawers/{drawer['id']}/zip", json={"ids": [empty, full]}).json()
    assert sorted(_zip(client, ticket["url"]).namelist()) == ["leer.txt", "voll.txt"]
    # A restore marks what is not on this server; an empty file has no bytes to miss (TRANS-1 EC-1).
    copy = tmp_path / "restored.db"
    tools.copy_database(get_settings().database_path, copy)
    backup_hooks.after_restore(copy)
    connection = sqlite3.connect(copy)
    try:
        marked = dict(connection.execute("SELECT name, missing FROM entries WHERE kind = 'file'").fetchall())
    finally:
        connection.close()
    assert marked == {"leer.txt": 0, "voll.txt": 0}


def test_trans4_ec6_the_size_of_a_drawer_in_the_list_leaves_out_missing_files(client: TestClient,
                                                                             operator: Account) -> None:
    drawer = make_drawer(client)
    put_in(client, drawer["id"], "da.txt", b"da")
    lost = put_in(client, drawer["id"], "weg.txt", b"x" * 1000)
    with SessionLocal() as db:
        db.get(Entry, lost).missing = True
        db.commit()
    listed = next(row for row in client.get("/api/drawers").json()["own"] if row["id"] == drawer["id"])
    assert (listed["files"], listed["bytes"]) == (2, 2)


@pytest.mark.parametrize("mark", [*range(0x200E, 0x2010), *range(0x202A, 0x202F), *range(0x2066, 0x206A)])
def test_trans2_ec10_trans3_ec12_trans4_ec11_marks_of_direction_are_in_no_name(client: TestClient,
                                                                              operator: Account, mark: int) -> None:
    """"rechnung<U+202E>gpj.exe" would show as "rechnungexe.jpg": refused for drawers, folders, files, renaming."""
    name = f"rechnung{chr(mark)}gpj.exe"
    made = client.post("/api/drawers", json={"name": name, "expires_at": later(7)})
    assert (made.status_code, made.json()["detail"]["code"]) == (422, "name_invalid")
    drawer = make_drawer(client)["id"]
    folder = client.post(f"/api/drawers/{drawer}/folders", json={"name": name, "parent_id": None})
    assert (folder.status_code, folder.json()["detail"]["code"]) == (422, "name_invalid")
    file = start_upload(client, drawer, name, 3)
    assert (file.status_code, file.json()["detail"]["code"]) == (422, "name_invalid")
    entry = put_in(client, drawer, "plan.pdf", b"x")
    renamed = client.patch(f"/api/drawers/{drawer}/entries/{entry}", json={"name": name})
    assert renamed.json()["detail"]["code"] == "name_invalid"
    assert client.patch(f"/api/drawers/{drawer}", json={"name": name}).json()["detail"]["code"] == "name_invalid"
