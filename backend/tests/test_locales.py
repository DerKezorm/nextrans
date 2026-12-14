"""The operator's own language files: what is offered, what is refused, and that nothing leaves the directory."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.services import locales

GOOD = {"_meta": {"name": "Español"}, "nav": {"graph": "Grafo", "search": "Buscar"}, "save": "Guardar"}


@pytest.fixture
def folder() -> Iterator[Path]:
    directory = locales.locales_dir()
    directory.mkdir(parents=True, exist_ok=True)
    assert Path(os.environ["NEXTRANS_LOCALES_DIR"]) == directory, "never empty a directory that is not the test's own"
    for old in directory.iterdir():
        old.unlink()
    locales.forget()
    yield directory
    for old in directory.iterdir():
        old.unlink()


def listed(client: TestClient) -> list[dict[str, object]]:
    """The operator's languages in the list, in the form of before (``code``, ``name``, ``keys``). Since the shared
    module sprachen the list names the built-in languages first (``built_in``), which the page of before skipped."""
    return [{key: entry[key] for key in ("code", "name", "keys")}
            for entry in client.get("/api/locales").json() if not entry["built_in"]]


def put(folder: Path, name: str, content: object | bytes) -> Path:
    path = folder / name
    raw = content if isinstance(content, bytes) else json.dumps(content, ensure_ascii=False).encode("utf-8")
    path.write_bytes(raw)
    return path


def test_a_good_file_is_listed_and_served_without_its_meta(client: TestClient, folder: Path) -> None:
    put(folder, "es.json", GOOD)
    assert listed(client) == [{"code": "es", "name": "Español", "keys": 3}]
    texts = client.get("/api/locales/es").json()
    assert texts == {"nav": {"graph": "Grafo", "search": "Buscar"}, "save": "Guardar"}


def test_regions_and_scripts_are_codes_too_and_the_name_falls_back_to_the_code(client: TestClient, folder: Path) -> None:
    put(folder, "pt-BR.json", {"save": "Salvar"})
    put(folder, "zh-Hant.json", {"save": "儲存"})
    names = {entry["code"]: entry["name"] for entry in listed(client)}
    assert names == {"pt-BR": "pt-BR", "zh-Hant": "zh-Hant"}
    assert client.get("/api/locales/zh-Hant").json() == {"save": "儲存"}


def test_a_byte_order_mark_is_fine(client: TestClient, folder: Path) -> None:
    put(folder, "fr.json", b"\xef\xbb\xbf" + json.dumps({"save": "Enregistrer"}).encode("utf-8"))
    assert client.get("/api/locales/fr").json() == {"save": "Enregistrer"}


# The reason as the shared module sprachen names it (a fixed wording, never a word of the file or of the parser).
@pytest.mark.parametrize(
    ("content", "why"),
    [
        (b"{not json", "not valid JSON"),
        (b"\xff\xfe\x00broken", "not UTF-8"),
        (json.dumps(["a", "b"]).encode(), "top level"),
        (json.dumps({"save": 5}).encode(), "only texts and groups of texts"),
        (json.dumps({"save": None}).encode(), "only texts and groups of texts"),
        (json.dumps({"save": ["a"]}).encode(), "only texts and groups of texts"),
        (json.dumps({}).encode(), "no texts"),
        (json.dumps({"_meta": {"name": 3}, "a": "b"}).encode(), "_meta"),
        (json.dumps({"": "empty key"}).encode(), "key is empty"),
    ],
)
def test_a_broken_file_is_skipped_and_named_in_the_log_but_the_others_stay(
    client: TestClient, folder: Path, content: bytes, why: str, caplog: pytest.LogCaptureFixture
) -> None:
    put(folder, "es.json", GOOD)
    put(folder, "it.json", content)
    with caplog.at_level("WARNING", logger="nextrans.locales"):
        assert [entry["code"] for entry in listed(client)] == ["es"]
    assert any("it.json skipped" in record.getMessage() and why in record.getMessage() for record in caplog.records)
    refused = client.get("/api/locales/it")
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "locale_unusable"


def test_too_deep_and_too_large_are_refused(client: TestClient, folder: Path) -> None:
    deep: dict = {"a": "b"}
    for _ in range(locales.MAX_DEPTH + 1):
        deep = {"x": deep}
    put(folder, "nl.json", deep)
    put(folder, "sv.json", b'{"a": "' + b"x" * (locales.MAX_BYTES + 1) + b'"}')
    assert listed(client) == []
    assert client.get("/api/locales/nl").status_code == 422
    assert client.get("/api/locales/sv").status_code == 422


def test_just_under_the_limits_is_accepted(client: TestClient, folder: Path) -> None:
    deep: dict = {"a": "b"}
    for _ in range(locales.MAX_DEPTH - 2):
        deep = {"x": deep}
    put(folder, "nl.json", deep)
    padding = locales.MAX_BYTES - len(b'{"a": ""}')
    put(folder, "sv.json", b'{"a": "' + b"x" * padding + b'"}')
    assert [entry["code"] for entry in listed(client)] == ["nl", "sv"]


@pytest.mark.parametrize(
    "code",
    ["../secret", "..%2Fsecret", "%2e%2e", "es.json", "ES", "e", "english", "es-", "es-b", "es_ES", "es-ES-x", " es"],
)
def test_only_language_codes_are_asked_for(client: TestClient, folder: Path, code: str) -> None:
    put(folder, "es.json", GOOD)
    assert client.get(f"/api/locales/{code}").status_code == 404


def test_nothing_outside_the_directory_is_read(client: TestClient, folder: Path) -> None:
    outside = folder.parent / "de.json"
    outside.write_bytes(json.dumps({"secret": "outside"}).encode())
    try:
        assert client.get("/api/locales/de").status_code == 404
        assert "outside" not in client.get("/api/locales/..%2Fde").text
    finally:
        outside.unlink()


def test_a_link_is_not_followed(client: TestClient, folder: Path) -> None:
    outside = folder.parent / "target.json"
    outside.write_bytes(json.dumps({"secret": "outside"}).encode())
    try:
        try:
            os.symlink(outside, folder / "es.json")
        except (OSError, NotImplementedError):
            pytest.skip("this system does not allow links for this user (Windows without developer mode)")
        assert listed(client) == []
        assert "outside" not in client.get("/api/locales/es").text
    finally:
        (folder / "es.json").unlink(missing_ok=True)
        outside.unlink()


def test_other_files_in_the_directory_are_ignored(client: TestClient, folder: Path) -> None:
    put(folder, "es.json", GOOD)
    put(folder, "notes.txt", b"hello")
    put(folder, "README.md", b"# languages")
    assert [entry["code"] for entry in listed(client)] == ["es"]


def test_no_directory_means_no_extra_languages(client: TestClient, folder: Path) -> None:
    folder.rmdir()
    try:
        assert listed(client) == []
        assert client.get("/api/locales/es").status_code == 404
    finally:
        folder.mkdir()


def test_a_broken_file_is_warned_about_once_not_on_every_page_load(
    client: TestClient, folder: Path, caplog: pytest.LogCaptureFixture
) -> None:
    put(folder, "it.json", b"{broken")
    with caplog.at_level("WARNING", logger="nextrans.locales"):
        for _ in range(5):
            assert listed(client) == []
    assert sum("it.json skipped" in record.getMessage() for record in caplog.records) == 1


def test_a_repaired_file_shows_up_and_a_removed_one_goes(client: TestClient, folder: Path) -> None:
    path = put(folder, "it.json", b"{broken")
    assert listed(client) == []
    put(folder, "it.json", {"_meta": {"name": "Italiano"}, "save": "Salva"})
    assert listed(client) == [{"code": "it", "name": "Italiano", "keys": 1}]
    path.unlink()
    assert listed(client) == []


def test_the_operator_uploads_and_removes_a_language(client: TestClient, folder: Path) -> None:
    from .conftest import make_account, sign_in

    body = json.dumps(GOOD, ensure_ascii=False).encode("utf-8")
    assert client.put("/api/locales/es", content=body).status_code == 401
    sign_in(client, make_account("member"))
    assert client.put("/api/locales/es", content=body).status_code == 403
    sign_in(client, make_account("boss", "operator"))
    saved = client.put("/api/locales/es", content=body)
    assert saved.status_code == 200 and saved.json() == {"code": "es", "name": "Español", "keys": 3}
    assert client.get("/api/locales/es").json()["save"] == "Guardar"
    assert [entry["code"] for entry in listed(client)] == ["es"]
    # Checked like a file laid into the directory: nothing broken gets in, and nothing lands outside.
    for code, raw in (("fr", b"{not json"), ("fr", b'{"a": 1}'), ("../x", body), ("es.json", body)):
        refused = client.put(f"/api/locales/{code}", content=raw)
        assert refused.status_code in (404, 422), code
    assert client.put("/api/locales/fr", content=b" " * (locales.MAX_BYTES + 1)).status_code == 413
    assert sorted(path.name for path in folder.iterdir()) == ["es.json"]
    assert client.delete("/api/locales/es").status_code == 204
    assert client.delete("/api/locales/es").status_code == 404
    assert listed(client) == []


def test_a_file_too_large_is_refused_before_it_is_read(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put(folder, "es.json", b" " * (locales.MAX_BYTES + 1))

    def never(self: Path) -> bytes:
        raise AssertionError(f"{self.name} was read whole")

    monkeypatch.setattr(Path, "read_bytes", never)
    assert locales.available() == []


def test_the_list_names_the_built_in_languages_first_and_keeps_the_fields_of_before(client: TestClient,
                                                                                     folder: Path) -> None:
    """sprachen 1.0.0: German and English first, marked ``built_in``, then the operator's files; every entry keeps
    ``code``, ``name`` and ``keys`` of before; a file over a built-in language marks it ``own``."""
    put(folder, "es.json", GOOD)
    put(folder, "de.json", {"save": "Sichern!"})
    entries = client.get("/api/locales").json()
    assert [(entry["code"], entry["built_in"], entry["own"]) for entry in entries] == [
        ("de", True, True), ("en", True, False), ("es", False, True),
    ]
    assert all({"code", "name", "keys"} <= set(entry) for entry in entries)
    assert entries[0]["keys"] == 1 and entries[2] == {"code": "es", "name": "Español", "keys": 3, "built_in": False,
                                                      "own": True}


# E52: the profile's language takes exactly what it took before the shared module (stand ``konten``): empty (the
# browser decides), a built-in code or the code of a usable file; anything else 422 ``unknown_language`` as before.
@pytest.mark.parametrize(
    ("code", "taken"),
    [("", True), ("de", True), ("en", True), ("es", True), ("pt-BR", True),
     ("xx", False), ("it", False), ("EN", False), ("es_ES", False), ("nl", False)],
)
def test_the_old_way_takes_a_language_as_before(
    client: TestClient, operator: object, folder: Path, code: str, taken: bool
) -> None:
    put(folder, "es.json", GOOD)
    put(folder, "pt-BR.json", GOOD)
    put(folder, "it.json", b"{ broken")  # a file, but not a usable one
    answer = client.put("/api/me/language", json={"language": code})
    if taken:
        assert answer.status_code == 200, answer.text
        assert answer.json()["language"] == code
    else:
        assert answer.status_code == 422 and answer.json()["detail"]["code"] == "unknown_language"
