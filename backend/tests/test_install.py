"""nextrans as an installed web app: the manifest names it and its symbols, the symbols are there in their sizes and in
the colours of the mark (``src/components/Logo.tsx``), and the server has the browser ask again for every file outside
``assets/`` (no hash in its name), so a new mark reaches an installed app too."""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.main import _mount_frontend

ROOT = Path(__file__).resolve().parents[2]
PUBLIC = ROOT / "frontend" / "public"
INDEX = ROOT / "frontend" / "index.html"
LOGO = ROOT / "frontend" / "src" / "components" / "Logo.tsx"


def _manifest() -> dict:
    return json.loads((PUBLIC / "manifest.webmanifest").read_text(encoding="utf-8"))


def test_the_manifest_starts_nextrans_as_an_app_with_its_symbols() -> None:
    manifest = _manifest()
    assert manifest["name"] == manifest["short_name"] == "nextrans"
    assert manifest["display"] == "standalone" and manifest["scope"] == "/" and manifest["id"] == "/"
    assert manifest["start_url"].startswith("/")
    assert re.fullmatch(r"#[0-9a-f]{6}", manifest["background_color"])
    assert re.fullmatch(r"#[0-9a-f]{6}", manifest["theme_color"])
    found = {(icon["sizes"], icon["purpose"]) for icon in manifest["icons"]}
    assert found == {("192x192", "any"), ("512x512", "any"), ("192x192", "maskable"), ("512x512", "maskable")}
    for icon in manifest["icons"]:
        file = PUBLIC / icon["src"].lstrip("/").split("?")[0]
        assert "?v=" in icon["src"], icon["src"]
        with Image.open(file) as image:
            assert f"{image.width}x{image.height}" == icon["sizes"], file
            if icon["purpose"] == "maskable":
                # The system cuts its own shape: the ground reaches every corner.
                assert image.convert("RGBA").getpixel((0, 0))[3] == 255, file


def test_the_page_links_the_manifest_and_the_symbol_for_iphone() -> None:
    page = INDEX.read_text(encoding="utf-8")
    assert '<link rel="manifest" href="/manifest.webmanifest"' in page
    touch = re.search(r'rel="apple-touch-icon" href="/(icons/apple-touch-icon\.png)\?v=\d+"', page)
    assert touch is not None
    with Image.open(PUBLIC / touch.group(1)) as image:
        assert image.size == (180, 180) and image.mode == "RGB", "iPhone wants it square and without see-through"
    assert re.search(r'rel="icon" type="image/svg\+xml" href="/favicon\.svg\?v=\d+"', page)
    assert '<meta name="apple-mobile-web-app-title" content="nextrans"' in page


def test_the_symbols_have_the_colours_of_the_mark() -> None:
    """The favicon (``public/logo.svg``, the whole mark) has the colours of ``LOGO_COLORS``, and ``scripts/symbols.sh`` draws the symbols
    from it: a new colour in the app must reach the favicon and the symbols too (run the script)."""
    logo = LOGO.read_text(encoding="utf-8")
    colours = {value.lower() for value in re.findall(r"'(#[0-9a-fA-F]{6})'", logo.split("LOGO_COLORS", 1)[1][:600])}
    assert len(colours) >= 6
    favicon = (PUBLIC / "logo.svg").read_text(encoding="utf-8").lower()
    assert "prefers-color-scheme:dark" in favicon
    assert {colour for colour in colours if colour not in favicon} == set()
    assert set(re.findall(r"#[0-9a-f]{6}", favicon)) <= colours, "no colour the mark does not have"


def test_the_browser_asks_again_for_every_file_outside_assets(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "icons").mkdir()
    (dist / "index.html").write_bytes(b"<!doctype html><title>nextrans</title>")
    (dist / "assets" / "index-abc.js").write_bytes(b"console.log(1)")
    (dist / "manifest.webmanifest").write_bytes(b"{}")
    (dist / "logo.svg").write_bytes(b"<svg/>")
    (dist / "icons" / "icon-192.png").write_bytes(b"png")
    app = FastAPI()
    _mount_frontend(app, dist)
    client = TestClient(app)
    manifest = client.get("/manifest.webmanifest")
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    for path in ("/manifest.webmanifest", "/logo.svg", "/icons/icon-192.png"):
        assert client.get(path).headers["cache-control"] == "no-cache", path
    assert "no-cache" not in client.get("/assets/index-abc.js").headers.get("cache-control", "")
