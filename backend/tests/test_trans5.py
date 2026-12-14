"""TRANS-5, the preview on the server's side: what kind of preview a file gets and its bytes with a policy that runs
nothing (AC-1 to AC-5, EC-7), the small pictures and the picture of a HEIC photo (AC-6, EC-2), the beginning of a large
text (EC-3), a broken picture (EC-4), a preview that is no pickup but sees the file (AC-7, TRANS-8 AC-2), who may look
(AC-8) and a file that goes while it is shown (EC-6). The page's side is ``frontend/src/trans5.test.tsx``."""

from __future__ import annotations

import hashlib
import io
import struct
import zlib
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import clock
from app.db import SessionLocal
from app.models import Account
from app.models_drawers import Entry, Pickup
from app.routers import downloads
from app.services import blobs, drawers, previews

from .conftest import make_account, new_client
from .drawer_helpers import make_drawer, new_folder, put_in, share


def _picture(kind: str = "JPEG", size: tuple[int, int] = (1600, 1200)) -> bytes:
    image = Image.new("RGB", size, (40, 120, 200))
    data = io.BytesIO()
    if kind == "HEIF":
        import pillow_heif

        pillow_heif.register_heif_opener()
    image.save(data, kind)
    return data.getvalue()


def _claims(kind: str, size: tuple[int, int]) -> bytes:
    """A small file whose header claims a picture of ``size``: the bytes behind it are those of 64 by 64 pixels."""
    data = bytearray(_picture(kind, (64, 64)))
    width, height = size
    if kind == "PNG":
        body = b"IHDR" + struct.pack(">II", width, height) + bytes(data[24:29])
        data[8:33] = struct.pack(">I", 13) + body + struct.pack(">I", zlib.crc32(body))
    elif kind == "HEIF":
        at = data.find(b"ispe")
        data[at + 8:at + 16] = struct.pack(">II", width, height)
    else:
        at = data.find(b"\xff\xc0")
        data[at + 5:at + 9] = struct.pack(">HH", height, width)
    return bytes(data)


def _kind(client: TestClient, entry_id: int) -> dict[str, Any]:
    answer = client.get(f"/api/previews/entries/{entry_id}")
    assert answer.status_code == 200, answer.text
    return answer.json()


@pytest.fixture
def drawer(client: TestClient, operator: Account) -> int:
    return int(make_drawer(client)["id"])


# --- Kinds and bytes --------------------------------------------------------------------------------------------------


def test_trans5_ac1_to_ac5_each_file_gets_its_kind_of_preview(client: TestClient, drawer: int) -> None:
    files = {
        "Hafen.jpg": (_picture(), "image", "image/jpeg"),
        "Plan.png": (_picture("PNG", (40, 30)), "image", "image/png"),
        "Strand.mov": (b"\x00\x00\x00\x14ftypqt  " + b"m" * 100, "video", "video/mp4"),
        "Lied.mp3": (b"ID3" + b"a" * 100, "audio", "audio/mpeg"),
        "Reiseplan.pdf": (b"%PDF-1.4\n%...", "pdf", "application/pdf"),
        "Notiz.txt": ("Grüße aus Split".encode(), "text", "text/plain"),
        "Steuerbescheid.docx": (b"PK\x03\x04" + b"d" * 100, "none", ""),
        "Fotos.zip": (b"PK\x03\x04" + b"z" * 100, "none", ""),
        # A page that calls itself a picture is none (EC-7).
        "falsch.jpg": (b"<html><script>alert(1)</script></html>", "none", ""),
        "Logo.svg": (b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "image",
                     "image/svg+xml"),
    }
    for name, (data, kind, media) in files.items():
        entry = put_in(client, drawer, name, data)
        found = _kind(client, entry)
        assert (found["kind"], found["type"]) == (kind, media), name
        if kind in ("image", "video", "audio", "pdf"):
            assert found["content"] == f"/api/previews/entries/{entry}/content"
            shown = client.get(found["content"])
            assert shown.status_code == 200 and shown.content == data
            assert shown.headers["content-type"].startswith(media)
        else:
            assert found["content"] == ""
            assert client.get(f"/api/previews/entries/{entry}/content").json()["detail"]["code"] == "no_preview"


def test_trans5_ec7_the_bytes_of_a_preview_run_nothing(client: TestClient, drawer: int) -> None:
    svg = put_in(client, drawer, "<img src=x onerror=alert(1)>.svg",
                 b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><script>alert(2)</script></svg>')
    answer = client.get(f"/api/previews/entries/{svg}/content")
    assert answer.headers["content-type"] == "image/svg+xml"
    policy = answer.headers["content-security-policy"]
    assert "default-src 'none'" in policy and "sandbox" in policy and "script-src" not in policy
    assert answer.headers["x-content-type-options"] == "nosniff"
    assert answer.headers["content-disposition"].startswith("inline;")
    # A text with markup is text, as JSON for the page, never a page of its own.
    page = put_in(client, drawer, "seite.html", b"<script>alert(1)</script>")
    assert _kind(client, page)["kind"] == "text"
    assert client.get(f"/api/previews/entries/{page}/text").json() == {"text": "<script>alert(1)</script>",
                                                                        "cut": False}
    assert client.get(f"/api/previews/entries/{page}/content").status_code == 404


def test_trans5_ac2_video_and_music_come_in_ranges_without_loading_all(client: TestClient, drawer: int) -> None:
    film = put_in(client, drawer, "Strand.mp4", b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 400)
    answer = client.get(f"/api/previews/entries/{film}/content", headers={"Range": "bytes=100-199"})
    assert answer.status_code == 206
    assert answer.headers["content-range"] == f"bytes 100-199/{12 + 256 * 400}"
    assert answer.headers["accept-ranges"] == "bytes"
    assert len(answer.content) == 100


def test_trans5_ec3_a_large_text_shows_only_its_beginning(client: TestClient, drawer: int) -> None:
    line = "Zeile mit Umlauten äöü 😀\n".encode()
    data = line * (previews.TEXT_BYTES // len(line) + 50)
    entry = put_in(client, drawer, "gross.log", data)
    found = client.get(f"/api/previews/entries/{entry}/text").json()
    assert found["cut"] is True
    assert len(found["text"].encode()) <= previews.TEXT_BYTES
    assert found["text"].startswith("Zeile mit Umlauten äöü 😀") and "�" not in found["text"]
    small = put_in(client, drawer, "klein.csv", "a;b\n1;2\n".encode("cp1252"))
    assert client.get(f"/api/previews/entries/{small}/text").json() == {"text": "a;b\n1;2\n", "cut": False}
    windows = put_in(client, drawer, "alt.txt", "Grüße".encode("cp1252"))
    assert client.get(f"/api/previews/entries/{windows}/text").json()["text"] == "Grüße"


# --- Pictures ---------------------------------------------------------------------------------------------------------


def test_trans5_ac6_ec2_a_heic_photo_gets_pictures_and_the_original_stays(client: TestClient, drawer: int) -> None:
    data = _picture("HEIF", (1200, 900))
    entry = put_in(client, drawer, "IMG_0412.HEIC", data)
    found = _kind(client, entry)
    with SessionLocal() as db:
        blob = db.get(Entry, entry).blob
    assert found["kind"] == "image" and found["content"] == f"/api/previews/entries/{entry}/view?s={blobs.stamp(blob)}"
    view = client.get(found["content"])
    assert view.status_code == 200 and view.headers["content-type"] == "image/webp"
    with Image.open(io.BytesIO(view.content)) as shown:
        assert shown.size == (1200, 900)
    thumb = client.get(f"/api/previews/entries/{entry}/thumb")
    assert thumb.status_code == 200
    with Image.open(io.BytesIO(thumb.content)) as small:
        assert max(small.size) == previews.THUMB
    # The original, downloaded, is the very file that came.
    original = client.get(f"/api/downloads/entries/{entry}").content
    assert hashlib.sha256(original).hexdigest() == hashlib.sha256(data).hexdigest()


def test_trans5_ac6_small_pictures_are_cached_out_of_the_room_and_go_with_the_file(
        client: TestClient, drawer: int, operator: Account) -> None:
    data = _picture()
    entry = put_in(client, drawer, "Hafen.jpg", data)
    with SessionLocal() as db:
        before = drawers.room_used(db, operator.id)
        blob = db.get(Entry, entry).blob  # type: ignore[union-attr]
    assert client.get(f"/api/previews/entries/{entry}/thumb").status_code == 200
    cache = previews.cached(blob, previews.THUMB)
    assert cache.is_file() and cache.is_relative_to(blobs.root() / "previews")
    with SessionLocal() as db:
        assert drawers.room_used(db, operator.id) == before == len(data)
    # The second time it comes from the cache, not from the decoder.
    stamp = cache.stat().st_mtime_ns
    assert client.get(f"/api/previews/entries/{entry}/thumb").status_code == 200
    assert cache.stat().st_mtime_ns == stamp
    assert client.post(f"/api/drawers/{drawer}/entries/delete", json={"ids": [entry]}).status_code == 200
    assert not cache.exists()


def test_trans5_ec4_a_broken_picture_gets_no_small_picture_and_no_error(client: TestClient, drawer: int) -> None:
    broken = put_in(client, drawer, "kaputt.jpg", _picture()[:300])
    assert _kind(client, broken)["kind"] == "image"
    for _ in range(2):
        answer = client.get(f"/api/previews/entries/{broken}/thumb")
        assert answer.status_code == 404 and answer.json()["detail"]["code"] == "no_preview"
    huge = put_in(client, drawer, "riesig.png", _claims("PNG", (12000, 6000)))
    assert client.get(f"/api/previews/entries/{huge}/thumb").status_code == 404
    text = put_in(client, drawer, "Notiz.txt", b"hallo")
    assert client.get(f"/api/previews/entries/{text}/thumb").status_code == 404


# --- Who, and what it is not ------------------------------------------------------------------------------------------


def test_trans5_ac7_ac8_everybody_who_sees_the_drawer_may_look_it_is_seen_and_never_picked_up(
        client: TestClient, drawer: int) -> None:
    reader, editor, stranger = make_account("ben"), make_account("nora"), make_account("carla")
    share(drawer, reader, "read")
    share(drawer, editor, "edit")
    film = put_in(client, drawer, "Strand.mp4", b"\x00\x00\x00\x18ftypmp42" + b"v" * 4000)
    photo = put_in(client, drawer, "Hafen.jpg", _picture())
    for account in (reader, editor):
        with new_client(account) as browser:
            assert photo in {row["id"] for row in browser.get(f"/api/drawers/{drawer}").json()["entries"]
                             if row["new"]}
            assert _kind(browser, photo)["kind"] == "image"
            assert browser.get(f"/api/previews/entries/{photo}/content").status_code == 200
            assert browser.get(f"/api/previews/entries/{photo}/thumb").status_code == 200
            # Opened in the preview: no longer new (TRANS-8 AC-2); the thumbnail alone does not see it.
            fresh = {row["id"] for row in browser.get(f"/api/drawers/{drawer}").json()["entries"] if row["new"]}
            assert photo not in fresh and film in fresh
            _kind(browser, film)
            assert len(browser.get(f"/api/previews/entries/{film}/content").content) == 4012
    with new_client(stranger) as browser:
        for path in ("", "/content", "/thumb", "/text"):
            assert browser.get(f"/api/previews/entries/{photo}{path}").status_code == 404
    with SessionLocal() as db:
        assert db.scalars(select(Pickup)).all() == []


def test_trans5_ec5_a_missing_file_opens_no_preview(client: TestClient, drawer: int) -> None:
    entry = put_in(client, drawer, "Hafen.jpg", _picture())
    with SessionLocal() as db:
        db.get(Entry, entry).missing = True  # type: ignore[union-attr]
        db.commit()
    assert client.get(f"/api/previews/entries/{entry}").json()["detail"]["code"] == "file_missing"


def test_trans5_ec6_a_preview_under_way_runs_to_its_end_a_new_one_is_refused(client: TestClient, drawer: int) -> None:
    data = b"\x00\x00\x00\x18ftypmp42" + b"f" * (3 * downloads.PIECE)
    film = put_in(client, drawer, "Strand.mp4", data)
    answer = client.get(f"/api/previews/entries/{film}/content", headers={"Range": "bytes=0-"})
    assert answer.status_code == 206
    # The stream is open (the test client read it whole; the file is opened before the answer starts): deleting the
    # file now leaves an open handle that reads to its end, as a browser's video would.
    with SessionLocal() as db:
        blob = db.get(Entry, film).blob  # type: ignore[union-attr]
    handle = open(blobs.path_of(blob), "rb")  # noqa: SIM115 - read below
    stream = downloads.read(handle, 0, len(data))
    first = next(stream)
    assert client.post(f"/api/drawers/{drawer}/entries/delete", json={"ids": [film]}).status_code == 200
    assert len(first) + sum(len(piece) for piece in stream) == len(data)
    assert client.get(f"/api/previews/entries/{film}").status_code == 404
    assert client.get(f"/api/previews/entries/{film}/content").status_code == 404
    # The drawer runs out: a new preview is refused at once.
    photo = put_in(client, drawer, "Hafen.jpg", _picture())
    assert client.get(f"/api/previews/entries/{photo}").status_code == 200
    clock.shift(timedelta(days=8))
    assert client.get(f"/api/previews/entries/{photo}").status_code == 404
    assert client.get(f"/api/previews/entries/{photo}/thumb").status_code == 404


def test_trans5_the_addresses_of_pictures_carry_a_mark_of_the_bytes_so_a_kept_picture_never_shows_for_another(
        client: TestClient, drawer: int) -> None:
    first = put_in(client, drawer, "a.jpg", _picture())
    second = put_in(client, drawer, "b.jpg", _picture())
    rows = {row["id"]: row for row in client.get(f"/api/drawers/{drawer}").json()["entries"]}
    with SessionLocal() as db:
        blob = db.get(Entry, first).blob
    assert rows[first]["stamp"] == blobs.stamp(blob) and len(rows[first]["stamp"]) == 16
    assert rows[first]["stamp"] != rows[second]["stamp"]
    # The blob's own name never leaves the server.
    assert blob not in client.get(f"/api/drawers/{drawer}").text
    folder = new_folder(client, drawer, "Ordner")
    rows = {row["id"]: row for row in client.get(f"/api/drawers/{drawer}").json()["entries"]}
    assert rows[folder["id"]]["stamp"] == ""


@pytest.mark.parametrize(("kind", "size", "unpacked"), [
    # 72 MP in colour: 288 MB unpacked, over the budget; the same as a JPEG is decoded at an eighth, 1.1 MP.
    ("PNG", (12000, 6000), False),
    ("JPEG", (12000, 6000), True),
    # 49 MP: as a PNG 196 MB, under the budget; as a HEIC with libheif's buffer beside it 392 MB, over it.
    ("PNG", (7000, 7000), True),
    ("HEIF", (7000, 7000), False),
    # A JPEG of 160 MP still fits at an eighth.
    ("JPEG", (16000, 10000), True),
])
def test_trans5_ec4_a_small_file_claiming_a_huge_picture_is_refused_by_its_header_before_a_pixel_is_unpacked(
        client: TestClient, drawer: int, monkeypatch: pytest.MonkeyPatch, kind: str, size: tuple[int, int],
        unpacked: bool) -> None:
    from PIL import ImageFile
    from pillow_heif.as_plugin import HeifImageFile

    loads: list[int] = []
    for decoder in (ImageFile.ImageFile, HeifImageFile):

        def counted(image: Any, load: Any = decoder.load) -> Any:
            loads.append(previews._cost(image))
            return load(image)

        monkeypatch.setattr(decoder, "load", counted)
    data = _claims(kind, size)
    assert len(data) < 2000
    entry = put_in(client, drawer, f"bombe.{kind.lower()}", data)
    with SessionLocal() as db:
        blob = db.get(Entry, entry).blob
    made = previews.make(blob, previews.THUMB)
    assert bool(loads) is unpacked
    # Unpacked only within the budget, counted at the scale it is decoded at (a JPEG at an eighth).
    assert all(cost <= previews.DECODE_BUDGET for cost in loads)
    if not unpacked:
        # Refused by what the header claims: no small picture, marked, the page shows the tile with the ending.
        assert made is None and previews._failed(blob, previews.THUMB).exists()
        answer = client.get(f"/api/previews/entries/{entry}/thumb")
        assert (answer.status_code, answer.json()["detail"]["code"]) == (404, "no_preview")


def test_trans5_ac6_a_photo_turned_by_its_exif_comes_out_upright_and_small(client: TestClient, drawer: int) -> None:
    image = Image.new("RGB", (800, 400), (200, 40, 40))
    exif = Image.Exif()
    exif[0x0112] = 6  # turned by 90 degrees: shown 400 wide and 800 high
    data = io.BytesIO()
    image.save(data, "JPEG", exif=exif)
    entry = put_in(client, drawer, "hoch.jpg", data.getvalue())
    thumb = client.get(f"/api/previews/entries/{entry}/thumb")
    assert thumb.status_code == 200
    with Image.open(io.BytesIO(thumb.content)) as small:
        assert small.size == (160, 320)


def test_trans5_ac6_a_heic_sequence_lets_go_of_the_decoded_frames_before_the_picture_is_made_small(
        client: TestClient, drawer: int, monkeypatch: pytest.MonkeyPatch) -> None:
    import pillow_heif

    pillow_heif.register_heif_opener()
    frames = [Image.new("RGB", (640, 480), colour) for colour in ((200, 40, 40), (40, 200, 40))]
    data = io.BytesIO()
    frames[0].save(data, "HEIF", save_all=True, append_images=frames[1:])
    entry = put_in(client, drawer, "serie.heic", data.getvalue())
    held: list[object] = []
    shrink = Image.Image.thumbnail

    def watched(image: Image.Image, *args: Any, **kwargs: Any) -> Any:
        held.append(getattr(image, "_heif_file", None))
        return shrink(image, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "thumbnail", watched)
    assert client.get(f"/api/previews/entries/{entry}/thumb").status_code == 200
    assert held == [None]


def test_trans5_ec4_a_picture_that_fails_is_marked_and_never_decoded_again(
        client: TestClient, operator: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    drawer = make_drawer(client)["id"]
    broken = _picture("PNG")[:200]
    entry = put_in(client, drawer, "kaputt.png", broken)
    first = client.get(f"/api/previews/entries/{entry}/thumb")
    assert first.status_code == 404 and first.json()["detail"]["code"] == "no_preview"
    with SessionLocal() as db:
        blob = db.get(Entry, entry).blob
    assert (previews.cache_dir() / blob[:2] / f"{blob}-{previews.THUMB}.none").exists()
    tries: list[str] = []
    monkeypatch.setattr(previews, "make", lambda found, longest: tries.append(found))
    assert client.get(f"/api/previews/entries/{entry}/thumb").status_code == 404
    assert tries == []


def test_trans5_ec5_beyond_the_pictures_that_may_wait_the_server_says_busy_and_counts_nobody_too_many(
        client: TestClient, operator: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    drawer = make_drawer(client)["id"]
    entry = put_in(client, drawer, "foto.jpg", _picture())
    monkeypatch.setattr(previews, "_waiting", previews.MAX_WAITING)
    busy = client.get(f"/api/previews/entries/{entry}/thumb")
    assert busy.status_code == 503 and busy.json()["detail"]["code"] == "busy"
    assert previews._waiting == previews.MAX_WAITING
    monkeypatch.setattr(previews, "_waiting", previews.MAX_WAITING - 1)
    assert client.get(f"/api/previews/entries/{entry}/thumb").status_code == 200
    # Its turn given back: the line is as long as before.
    assert previews._waiting == previews.MAX_WAITING - 1
