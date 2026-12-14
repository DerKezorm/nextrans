"""Looking at a file without downloading it (TRANS-5): what kind of preview a file gets, small pictures for tiles and
the strip of the viewer, a picture of a HEIC photo, and the beginning of a text.

* **The kind** comes from the first bytes where they tell (pictures, PDF), from the ending for video, music, SVG and
  text; a file whose bytes say something else than its ending gets no preview (an HTML page named ``.jpg``). Videos
  are never converted (EC-1): the browser plays what it can, the page shows "Keine Vorschau" for the rest.
* **Small pictures** are made by Pillow, HEIC with pillow-heif (the libraries every nex-app with photos uses), one at a
  time (``SLOTS``) in a thread of their own, never in the threads that answer requests: a folder of 2,000 photos asks
  for its tiles as they scroll into view and waits in line (EC-8). A tile scrolled away before its turn is skipped.
  A file larger than ``MAX_BYTES`` gets none, and a picture gets none whose unpacking would take more than
  ``DECODE_BUDGET`` (``_cost``): its size and kind come from the header, before a pixel is unpacked, so a small file
  that claims a huge picture is refused for what it claims. JPEGs are decoded at a reduced scale (``draft``) and
  counted at that scale, so a 48-megapixel photo never sits in memory whole; a HEIC photo counts libheif's buffer
  beside Pillow's, and both go before the picture is made smaller.
* **The cache** lies beside the files, ``<files>/previews/<ab>/<blob>-<size>.webp``: never in a backup (only the
  database is), never counted as anybody's room (that counts the files' own sizes), made again when missing. It goes
  with its file (``blobs.discard``) and with the sweep of leftovers. A file Pillow cannot read leaves a mark, so it
  is not tried again on every request (EC-4).
* **Text** (AC-4, EC-3): the first ``TEXT_BYTES`` only, decoded as UTF-8 (or UTF-16 with its mark, else Windows-1252),
  handed to the page as text, never as a page of its own.
"""

from __future__ import annotations

import asyncio
import logging
import os
import struct
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import blobs

logger = logging.getLogger("nextrans.previews")

#: Pictures made at the same time; the rest wait in line.
SLOTS = 1
#: Requests that may wait for a picture; beyond them the server says it is busy (the page tries again later).
MAX_WAITING = 400
#: Larger files get no small picture (the viewer still shows the original, if the browser can).
MAX_BYTES = 200 * 1024 * 1024
#: Memory one picture may take while it is unpacked and turned into colours the small picture needs. In pixels: 64 MP
#: for RGB and RGBA (4 bytes each), 51 MP for grey and palette pictures (1 byte, then 4 when turned into colours),
#: 32 MP for HEIC (libheif's buffer beside Pillow's); a JPEG counts at the scale ``draft`` decodes it at.
DECODE_BUDGET = 256 * 1024 * 1024
#: The longer side of the small picture of a tile and of the strip, and of the picture made from a HEIC photo.
THUMB = 320
VIEW = 2560
#: The beginning of a text the viewer shows (EC-3).
TEXT_BYTES = 256 * 1024

IMAGE = "image"
HEIC = "heic"
SVG = "svg"
VIDEO = "video"
AUDIO = "audio"
PDF = "pdf"
TEXT = "text"
NONE = "none"

#: Pictures the browser shows itself, by their first bytes, and the type they are served with.
PICTURE_TYPES = {"jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp",
                 "bmp": "image/bmp", "avif": "image/avif"}
#: Video and music by their ending. A QuickTime film is served as MP4: the same container, and the type every browser
#: tries (``video/quicktime`` only Safari plays).
VIDEO_TYPES = {"mp4": "video/mp4", "m4v": "video/mp4", "mov": "video/mp4", "webm": "video/webm", "ogv": "video/ogg",
               "mkv": "video/webm"}
AUDIO_TYPES = {"mp3": "audio/mpeg", "m4a": "audio/mp4", "aac": "audio/aac", "wav": "audio/wav", "oga": "audio/ogg",
               "ogg": "audio/ogg", "opus": "audio/ogg", "flac": "audio/flac"}
TEXT_ENDINGS = {
    "txt", "text", "md", "markdown", "csv", "tsv", "log", "json", "xml", "yaml", "yml", "ini", "conf", "cfg", "toml",
    "env", "properties", "sql", "html", "htm", "css", "js", "mjs", "ts", "tsx", "jsx", "py", "rb", "go", "rs", "java",
    "kt", "swift", "c", "h", "cpp", "hpp", "cs", "php", "sh", "bash", "zsh", "ps1", "bat", "srt", "vtt", "tex", "rtf",
    "gpx", "kml", "ics", "vcf", "nfo", "diff", "patch",
}

HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs", b"mif1", b"msf1", b"mif2"}
AVIF_BRANDS = {b"avif", b"avis"}


def ending(name: str) -> str:
    dot = name.rfind(".")
    return name[dot + 1:].lower() if 0 < dot < len(name) - 1 else ""


def sniff(head: bytes) -> str | None:
    """The kind of a picture by its first bytes (at least 64 of them), never by its name."""
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head.startswith(b"BM") and len(head) > 14:
        return "bmp"
    if head[4:8] == b"ftyp" and len(head) >= 12:
        size = struct.unpack(">I", head[:4])[0]
        brands = {head[8:12]} | {head[at:at + 4] for at in range(16, min(size, len(head)) - 3, 4)}
        if brands & AVIF_BRANDS:
            return "avif"
        if brands & HEIF_BRANDS:
            return "heic"
    return None


@dataclass(frozen=True)
class Kind:
    """What the viewer does with a file: ``kind`` and the type its bytes are served with for it ("" for none)."""

    kind: str
    media_type: str = ""


def _head(blob: str, count: int = 4096) -> bytes:
    try:
        with open(blobs.path_of(blob), "rb") as handle:
            return handle.read(count)
    except OSError:
        return b""


def _looks_like_text(head: bytes) -> bool:
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return True
    return b"\x00" not in head


def kind_of(name: str, blob: str, size: int) -> Kind:
    """The preview a file gets (AC-1 to AC-5). An empty file is an empty text, when its ending is one."""
    end = ending(name)
    head = _head(blob) if blob and size else b""
    found = sniff(head[:64]) if head else None
    if found == "heic":
        return Kind(HEIC, "image/webp")
    if found in PICTURE_TYPES:
        return Kind(IMAGE, PICTURE_TYPES[found])
    if head.lstrip().startswith(b"%PDF-") or b"%PDF-" in head[:1024]:
        return Kind(PDF, "application/pdf")
    if end == "svg" and b"<" in head[:1024] and b"\x00" not in head:
        return Kind(SVG, "image/svg+xml")
    if end in VIDEO_TYPES and size:
        return Kind(VIDEO, VIDEO_TYPES[end])
    if end in AUDIO_TYPES and size:
        return Kind(AUDIO, AUDIO_TYPES[end])
    if end in TEXT_ENDINGS and _looks_like_text(head[:4096]):
        return Kind(TEXT, "text/plain; charset=utf-8")
    return Kind(NONE)


# --- The beginning of a text ------------------------------------------------------------------------------------------


def text_of(blob: str, size: int) -> tuple[str, bool]:
    """The first ``TEXT_BYTES`` of a text as text, and whether there is more (EC-3)."""
    if not blob or not size:
        return "", False
    with open(blobs.path_of(blob), "rb") as handle:
        data = handle.read(TEXT_BYTES)
    cut = size > len(data)
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        if len(data) % 2:
            data = data[:-1]
        return data.decode("utf-16", errors="replace").lstrip("﻿"), cut
    raw = data[3:] if data.startswith(b"\xef\xbb\xbf") else data
    try:
        return raw.decode("utf-8"), cut
    except UnicodeDecodeError as exc:
        # Cut in the middle of a character, at the very end: the whole characters before it.
        if cut and exc.start >= len(raw) - 3:
            try:
                return raw[:exc.start].decode("utf-8"), cut
            except UnicodeDecodeError:
                pass
    return raw.decode("cp1252", errors="replace"), cut


# --- Small pictures ---------------------------------------------------------------------------------------------------


class Busy(RuntimeError):
    """Too many pictures wait already: the page asks again later."""


def cache_dir() -> Path:
    return blobs.root() / "previews"


def cached(blob: str, size: int) -> Path:
    return cache_dir() / blob[:2] / f"{blob}-{size}.webp"


def _failed(blob: str, size: int) -> Path:
    return cache_dir() / blob[:2] / f"{blob}-{size}.none"


def forget(blob: str) -> None:
    """The cached pictures of a file that is gone (``blobs.discard``)."""
    folder = cache_dir() / blob[:2]
    if not folder.is_dir():
        return
    for path in folder.glob(f"{blob}-*"):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("A preview of a deleted file could not be removed yet")


_registered = False


def _register() -> None:
    global _registered
    if not _registered:
        import pillow_heif

        pillow_heif.register_heif_opener()
        _registered = True


def _cost(image: Any) -> int:
    """Bytes the unpacking of ``image`` takes at the most, from its header (``DECODE_BUDGET``)."""
    mode = str(image.mode)
    held = 1 if mode in ("1", "L", "P") else 2 if mode.startswith("I;16") else 4
    if image.format == "HEIF":
        held += 4
    turned = 0 if mode in ("RGB", "RGBA") else 4
    return int(image.width) * int(image.height) * (held + turned)


def _let_go(image: Any) -> None:
    """The decoder's own copy of a HEIC picture goes once Pillow holds it: pillow-heif keeps the frames of a sequence
    (a burst, a live photo) decoded beside the picture otherwise."""
    if getattr(image, "_heif_file", None) is not None:
        image._heif_file = None


def make(blob: str, longest: int) -> Path | None:
    """The small picture of ``blob``, ``longest`` pixels on its longer side, made now if it is not there; None for a
    file Pillow cannot read or will not open (too large)."""
    target = cached(blob, longest)
    if target.is_file():
        return target
    if _failed(blob, longest).exists():
        return None
    source = blobs.path_of(blob)
    try:
        if source.stat().st_size > MAX_BYTES:
            return None
    except OSError:
        return None
    from PIL import Image, ImageOps

    _register()
    try:
        with Image.open(source) as image:
            if (image.format or "").lower() not in {"jpeg", "mpo", "png", "gif", "webp", "bmp", "heif", "avif"}:
                raise ValueError("not a picture")
            if image.format in ("JPEG", "MPO"):
                # Decoded at a reduced scale: a fraction of the memory and the time of the whole picture.
                image.draft("RGB", (longest * 2, longest * 2))
            if _cost(image) > DECODE_BUDGET:
                raise ValueError("too large")
            image.load()
            _let_go(image)
            alpha = image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info)
            picture = image if image.mode in ("RGB", "RGBA") else image.convert("RGBA" if alpha else "RGB")
            # Smaller in place: the whole picture goes before it is turned upright.
            picture.thumbnail((longest, longest), Image.Resampling.LANCZOS)
            picture = ImageOps.exif_transpose(picture) or picture
            _folder(target.parent)
            part = target.with_suffix(".part")
            picture.save(part, "WEBP", quality=80, method=4)
            os.replace(part, target)
            return target
    except Exception as exc:  # noqa: BLE001 - every decoder fails in its own way
        # A broken, cut off or hostile picture fails in the decoder's own way (EC-4): marked, not tried again.
        logger.info("No preview for a file: %s", type(exc).__name__)
        try:
            _folder(_failed(blob, longest).parent)
            _failed(blob, longest).touch()
        except OSError:
            pass
        return None


def _folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


@dataclass
class _Job:
    blob: str
    longest: int
    skipped: bool = field(default=False)


_executor: ThreadPoolExecutor | None = None
_waiting = 0
_lock = threading.Lock()


def _pool() -> ThreadPoolExecutor:
    global _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=SLOTS, thread_name_prefix="nextrans-preview")
        return _executor


def _run(job: _Job) -> Path | None:
    if job.skipped:
        return None
    return make(job.blob, job.longest)


async def picture(blob: str, longest: int) -> Path | None:
    """The cached picture at once, else one made in line with every other (``SLOTS`` at a time). A request that is
    given up while it waits (the tile scrolled away) leaves its turn unused. ``Busy`` when the line is full."""
    global _waiting
    target = cached(blob, longest)
    if target.is_file():
        return target
    if _failed(blob, longest).exists():
        return None
    with _lock:
        if _waiting >= MAX_WAITING:
            raise Busy
        _waiting += 1
    job = _Job(blob, longest)
    try:
        return await asyncio.get_running_loop().run_in_executor(_pool(), _run, job)
    except asyncio.CancelledError:
        job.skipped = True
        raise
    finally:
        with _lock:
            _waiting -= 1


def sweep_orphans(known: set[str]) -> int:
    """Cached pictures of files no entry names any more (a crash between deleting a row and its file)."""
    folder = cache_dir()
    if not folder.is_dir():
        return 0
    removed = 0
    for path in folder.glob("*/*"):
        blob = path.name.split("-", 1)[0]
        if blob in known:
            continue
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed
