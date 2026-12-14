"""TRANS-3, putting files in on the server's side (tus 1.0): files and folders into the open folder (AC-1, AC-2, AC-7,
EC-5), going on after a break (AC-4, EC-11), refused before a byte (AC-5, EC-7, EC-4), only with a right to put in
(AC-6), names that meet (EC-1, EC-6, EC-8, EC-9), and an upload that loses its target (EC-2, EC-10). The page's side is
``frontend/src/trans3.test.tsx``."""

from __future__ import annotations

import os
import threading
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.models import Account
from app.models_drawers import Drawer, Upload
from app.services import blobs, settings_service, storage, uploads

from .conftest import make_account, new_client
from .drawer_helpers import TUS, contents, make_drawer, metadata, names, new_folder, put_in, send, share, start_upload


def _download(client: TestClient, entry: int) -> bytes:
    answer = client.get(f"/api/downloads/entries/{entry}")
    assert answer.status_code == 200
    return answer.content


def test_trans3_ac1_files_land_in_the_open_folder(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    photos = new_folder(client, drawer["id"], "Fotos")
    put_in(client, drawer["id"], "Reiseplan.pdf", b"plan")
    entry = put_in(client, drawer["id"], "Hafen.jpg", b"\xff\xd8 jpeg", folder=photos["id"])
    assert names(client, drawer["id"]) == ["Fotos", "Reiseplan.pdf"]
    assert names(client, drawer["id"], photos["id"]) == ["Hafen.jpg"]
    assert _download(client, entry) == b"\xff\xd8 jpeg"
    row = next(item for item in contents(client, drawer["id"]) if item["id"] == entry)
    assert (row["size"], row["added_by"]["name"]) == (len(b"\xff\xd8 jpeg"), "Tester")


def test_trans3_ac2_ec5_a_folder_keeps_its_structure_with_empty_folders_and_empty_files(client: TestClient,
                                                                                       operator: Account) -> None:
    drawer = make_drawer(client)
    top = new_folder(client, drawer["id"], "Altstadt")
    middle = new_folder(client, drawer["id"], "Tag 1", top["id"])
    deep = new_folder(client, drawer["id"], "Abend", middle["id"])
    new_folder(client, drawer["id"], "leer", top["id"])
    put_in(client, drawer["id"], "a.jpg", b"a", folder=deep["id"])
    put_in(client, drawer["id"], "leer.txt", b"", folder=middle["id"])
    assert names(client, drawer["id"], top["id"]) == ["Tag 1", "leer"]
    assert names(client, drawer["id"], middle["id"]) == ["Abend", "leer.txt"]
    assert names(client, drawer["id"], deep["id"]) == ["a.jpg"]
    empty = next(row for row in contents(client, drawer["id"]) if row["name"] == "leer.txt")
    assert empty["size"] == 0
    assert _download(client, empty["id"]) == b""


def test_trans3_ac4_ec11_after_a_break_the_upload_goes_on_where_it_was(client: TestClient, operator: Account) -> None:
    data = bytes(range(256)) * 4096
    drawer = make_drawer(client)
    started = start_upload(client, drawer["id"], "Bootstour.mov", len(data))
    location = started.headers["Location"]
    assert send(client, location, data[:300_000]).headers["Upload-Offset"] == "300000"
    # The connection broke, the server restarted: the client asks how far it came and sends the rest from there.
    with TestClient(client.app, base_url="http://testserver", headers=client.headers, cookies=client.cookies) as again:
        head = again.head(location, headers=TUS)
        assert (head.status_code, head.headers["Upload-Offset"], head.headers["Upload-Length"]) == (
            200, "300000", str(len(data)))
        wrong = send(again, location, data[100:], offset=100)
        assert (wrong.status_code, wrong.headers["Upload-Offset"]) == (409, "300000")
        done = send(again, location, data[300_000:], offset=300_000)
    assert done.status_code == 204
    assert _download(client, int(done.headers["Nextrans-Entry"])) == data


def test_trans3_ac5_a_file_over_the_largest_is_refused_before_a_byte(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    refused = start_upload(client, drawer["id"], "Film komplett.mkv", 24 * 1024**3)
    assert refused.status_code == 413
    assert refused.json()["detail"]["code"] == "file_too_large"
    assert refused.json()["detail"]["maximum"] == 20 * 1024**3
    with SessionLocal() as db:
        assert db.query(Upload).count() == 0


def test_trans3_ac5_ec7_the_room_counts_at_the_owner_also_for_an_editor(client: TestClient, operator: Account) -> None:
    with SessionLocal() as db:
        settings_service.save(db, {"room_per_account_gb": 1})
    drawer = make_drawer(client)
    anna = make_account("anna")
    share(drawer["id"], anna, "edit")
    with new_client(anna) as hers:
        put_in(hers, drawer["id"], "klein.bin", b"x" * 1000)
        refused = start_upload(hers, drawer["id"], "groß.bin", 1024**3)
    assert refused.status_code == 413
    assert refused.json()["detail"] == {"code": "room_full", "message": "The room of the drawer's owner is full.",
                                        "room": 1024**3, "own": False}
    listed = client.get(f"/api/drawers/{drawer['id']}").json()
    assert (listed["room_used"], listed["limits"]["room"]) == (1000, 1024**3)
    with SessionLocal() as db:
        assert storage is not None
        from app.services import account_cleanup

        assert account_cleanup.counts(db, operator.id).bytes == 1000
        assert account_cleanup.counts(db, anna.id).bytes == 0
    own = start_upload(client, drawer["id"], "auch.bin", 1024**3)
    assert own.json()["detail"]["own"] is True


def test_trans3_ec4_a_full_server_refuses_with_a_clear_code(client: TestClient, operator: Account,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    drawer = make_drawer(client)
    real = storage.usage

    def nearly_nothing(path):
        found = real(path)
        return type(found)(**{**found.__dict__, "free": storage.FULL_BYTES + 10})

    monkeypatch.setattr(storage, "usage", nearly_nothing)
    refused = start_upload(client, drawer["id"], "Film.mkv", 1000)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (507, "server_full")
    with SessionLocal() as db:
        assert db.query(Upload).count() == 0


def test_trans3_ec4_a_disk_that_fills_while_writing_leaves_nothing_half(client: TestClient, operator: Account,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    import errno

    from app.routers import uploads as uploads_router

    drawer = make_drawer(client)
    started = start_upload(client, drawer["id"], "Film.mkv", 3 * 1024 * 1024)
    location = started.headers["Location"]
    real_open = open

    class Full:
        def __init__(self, *args, **kwargs) -> None:
            self.inner = real_open(*args, **kwargs)

        def write(self, _data: bytes) -> int:
            raise OSError(errno.ENOSPC, "No space left on device")

        def flush(self) -> None:
            self.inner.flush()

        def close(self) -> None:
            self.inner.close()

    monkeypatch.setattr(uploads_router, "open", Full, raising=False)
    answer = send(client, location, b"x" * (3 * 1024 * 1024))
    assert (answer.status_code, answer.json()["detail"]["code"]) == (507, "server_full")
    assert not uploads.part_of(location.rsplit("/", 1)[1]).exists()
    assert contents(client, drawer["id"]) == []


def test_trans3_ac6_with_read_only_nothing_goes_in(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    ben = make_account("ben")
    share(drawer["id"], ben, "read")
    with new_client(ben) as his:
        refused = start_upload(his, drawer["id"], "a.txt", 3)
        assert (refused.status_code, refused.json()["detail"]["code"]) == (403, "read_only")
        folder = his.post(f"/api/drawers/{drawer['id']}/folders", json={"name": "Meins"})
        assert (folder.status_code, folder.json()["detail"]["code"]) == (403, "read_only")
    stranger = make_account("fremd")
    with new_client(stranger) as theirs:
        assert start_upload(theirs, drawer["id"], "a.txt", 3).json()["detail"]["code"] == "drawer_gone"


def test_trans3_ac7_ec12_a_new_folder_by_hand_for_owner_and_editor(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    anna = make_account("anna")
    share(drawer["id"], anna, "edit")
    assert new_folder(client, drawer["id"], "  Bilder  ")["name"] == "Bilder"
    with new_client(anna) as hers:
        assert new_folder(hers, drawer["id"], "Von Anna")["name"] == "Von Anna"
    for name, code in (("   ", "name_empty"), ("a/b", "name_slash"), ("..", "name_invalid")):
        refused = client.post(f"/api/drawers/{drawer['id']}/folders", json={"name": name})
        assert refused.json()["detail"]["code"] == code
    assert names(client, drawer["id"]) == ["Bilder", "Von Anna"]


def test_trans3_ec1_the_same_name_again_is_numbered(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    for _ in range(3):
        put_in(client, drawer["id"], "Reiseplan.pdf", b"x")
    put_in(client, drawer["id"], "README", b"x")
    put_in(client, drawer["id"], "README", b"x")
    assert names(client, drawer["id"]) == ["README", "README (2)", "Reiseplan (2).pdf", "Reiseplan (3).pdf",
                                           "Reiseplan.pdf"]


def test_trans3_ec6_two_accounts_finishing_the_same_name_at_once_keep_both(client: TestClient,
                                                                           operator: Account) -> None:
    drawer = make_drawer(client)
    anna = make_account("anna")
    share(drawer["id"], anna, "edit")
    with new_client(anna) as hers:
        mine = start_upload(client, drawer["id"], "Foto.jpg", 4).headers["Location"]
        theirs = start_upload(hers, drawer["id"], "Foto.jpg", 4).headers["Location"]
        answers: list[int] = []
        threads = [threading.Thread(target=lambda c=c, loc=loc: answers.append(send(c, loc, b"abcd").status_code))
                   for c, loc in ((client, mine), (hers, theirs))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert answers == [204, 204]
    assert names(client, drawer["id"]) == ["Foto (2).jpg", "Foto.jpg"]


def test_trans3_ec8_ec9_a_folder_or_file_of_the_same_name_in_another_case_is_numbered(client: TestClient,
                                                                                      operator: Account) -> None:
    drawer = make_drawer(client)
    first = new_folder(client, drawer["id"], "Fotos")
    second = new_folder(client, drawer["id"], "Fotos")
    third = new_folder(client, drawer["id"], "fotos")
    assert (first["name"], second["name"], third["name"]) == ("Fotos", "Fotos (2)", "fotos (3)")
    put_in(client, drawer["id"], "x.jpg", b"1", folder=first["id"])
    assert names(client, drawer["id"], second["id"]) == []
    put_in(client, drawer["id"], "Foto.jpg", b"1")
    put_in(client, drawer["id"], "foto.jpg", b"2")
    assert "foto (2).jpg" in names(client, drawer["id"])


def test_trans3_ec2_a_drawer_deleted_or_run_out_while_uploading_ends_it(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    location = start_upload(client, drawer["id"], "a.bin", 10).headers["Location"]
    assert send(client, location, b"12345").status_code == 204
    client.delete(f"/api/drawers/{drawer['id']}")
    gone = send(client, location, b"67890", offset=5)
    assert gone.status_code == 404
    other = make_drawer(client, "B")
    location = start_upload(client, other["id"], "a.bin", 10).headers["Location"]
    with SessionLocal() as db:
        db.get(Drawer, other["id"]).expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    ran_out = send(client, location, b"12345")
    assert (ran_out.status_code, ran_out.json()["detail"]["code"]) == (404, "drawer_gone")
    with SessionLocal() as db:
        assert db.query(Upload).count() == 0
    assert list(blobs.uploads_dir().glob("*.part")) == []


def test_trans3_ec10_target_folder_gone_right_taken_or_session_ended_stop_the_upload(client: TestClient,
                                                                                    operator: Account) -> None:
    drawer = make_drawer(client)
    folder = new_folder(client, drawer["id"], "Ziel")
    finished = put_in(client, drawer["id"], "fertig.txt", b"ok", folder=folder["id"])
    location = start_upload(client, drawer["id"], "halb.bin", 10, folder=folder["id"]).headers["Location"]
    client.post(f"/api/drawers/{drawer['id']}/entries/delete", json={"ids": [folder["id"]]})
    gone = send(client, location, b"0123456789")
    assert (gone.status_code, gone.json()["detail"]["code"]) == (404, "folder_gone")
    assert finished not in [row["id"] for row in contents(client, drawer["id"])]

    anna = make_account("anna")
    share(drawer["id"], anna, "edit")
    with new_client(anna) as hers:
        kept = put_in(hers, drawer["id"], "fertig.txt", b"ok")
        location = start_upload(hers, drawer["id"], "halb.bin", 10).headers["Location"]
        share(drawer["id"], anna, "read")
        taken = send(hers, location, b"0123456789")
        assert (taken.status_code, taken.json()["detail"]["code"]) == (403, "read_only")
    assert kept in [row["id"] for row in contents(client, drawer["id"])]

    location = start_upload(client, drawer["id"], "halb.bin", 10).headers["Location"]
    with new_client() as signed_out:
        ended = send(signed_out, location, b"0123456789")
    assert (ended.status_code, ended.json()["detail"]["code"]) == (401, "sign_in_required")


def test_trans3_an_upload_can_be_given_up_and_quiet_ones_are_swept(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    location = start_upload(client, drawer["id"], "a.bin", 10).headers["Location"]
    upload_id = location.rsplit("/", 1)[1]
    assert client.delete(location, headers=TUS).status_code == 204
    assert not uploads.part_of(upload_id).exists()
    location = start_upload(client, drawer["id"], "b.bin", 10).headers["Location"]
    upload_id = location.rsplit("/", 1)[1]
    with SessionLocal() as db:
        db.get(Upload, upload_id).touched_at = datetime.now(UTC) - timedelta(hours=25)
        db.commit()
    # Nothing written for as long either: the part file is as old.
    quiet = (datetime.now(UTC) - timedelta(hours=25)).timestamp()
    os.utime(uploads.part_of(upload_id), (quiet, quiet))
    uploads.sweep()
    assert not uploads.part_of(upload_id).exists()
    assert client.head(location, headers=TUS).status_code == 404


def test_trans3_somebody_else_cannot_touch_my_upload(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    anna = make_account("anna")
    share(drawer["id"], anna, "edit")
    location = start_upload(client, drawer["id"], "a.bin", 3).headers["Location"]
    with new_client(anna) as hers:
        assert send(hers, location, b"abc").status_code == 404
        assert hers.delete(location, headers=TUS).status_code == 404


def test_trans3_a_backup_leaves_out_uploads_and_a_restore_marks_missing_files(client: TestClient,
                                                                              operator: Account) -> None:
    import sqlite3

    from app.services import backup_hooks

    drawer = make_drawer(client)
    entry = put_in(client, drawer["id"], "da.txt", b"da")
    lost = put_in(client, drawer["id"], "weg.txt", b"weg")
    start_upload(client, drawer["id"], "halb.bin", 10)
    with SessionLocal() as db:
        from app.models_drawers import Entry

        blobs.path_of(db.get(Entry, lost).blob).unlink()
    copy = blobs.root().parent / "copy.db"
    copy.unlink(missing_ok=True)
    source = sqlite3.connect(blobs.root().parent / "nextrans.db")
    target = sqlite3.connect(copy)
    source.backup(target)
    source.close()
    for step in backup_hooks.KEEP_OUT:
        step(target)
    target.commit()
    assert target.execute("SELECT count(*) FROM uploads").fetchone()[0] == 0
    target.close()
    backup_hooks.after_restore(copy)
    marked = dict(sqlite3.connect(copy).execute("SELECT id, missing FROM entries").fetchall())
    assert marked == {entry: 0, lost: 1}
    copy.unlink()


def test_trans3_ac5_digits_beyond_0_to_9_in_tus_headers_and_metadata_are_refused_with_400(
        client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)["id"]
    for length in ("²", "٣", "1²"):
        answer = client.post("/api/uploads", headers={**TUS, "Upload-Length": length.encode(),  # type: ignore[dict-item]
                                                      "Upload-Metadata": metadata(drawer=drawer, name="a.txt")})
        assert answer.status_code == 400, length
    for field in ("drawer", "folder"):
        meta = {"drawer": drawer, "name": "a.txt", field: "²"}
        answer = client.post("/api/uploads", headers={**TUS, "Upload-Length": "3", "Upload-Metadata": metadata(**meta)})
        assert (answer.status_code, answer.json()["detail"]["fields"]) == (400, [field])
    started = start_upload(client, drawer, "b.txt", 3)
    answer = client.patch(started.headers["Location"], content=b"abc", headers={
        **TUS, "Upload-Offset": "²".encode("latin-1"), "Content-Type": "application/offset+octet-stream"})
    assert answer.status_code == 400


def test_trans3_more_bytes_than_the_upload_said_are_refused_and_what_came_before_stays(
        client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)["id"]
    location = start_upload(client, drawer, "zehn.bin", 10).headers["Location"]
    assert send(client, location, b"a" * 6).headers["Upload-Offset"] == "6"
    over = send(client, location, b"b" * 5, offset=6)
    assert over.status_code == 413 and over.json()["detail"]["code"] == "too_large"
    assert client.head(location, headers=TUS).headers["Upload-Offset"] == "6"
    assert send(client, location, b"b" * 4, offset=6).status_code == 204
    assert names(client, drawer) == ["zehn.bin"]
    assert [row["size"] for row in contents(client, drawer)] == [10]
    # In one piece, too: nothing of it is kept.
    other = start_upload(client, drawer, "drei.bin", 3).headers["Location"]
    assert send(client, other, b"abcd").status_code == 413
    assert client.head(other, headers=TUS).headers["Upload-Offset"] == "0"
