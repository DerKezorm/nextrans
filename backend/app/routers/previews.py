"""The preview (TRANS-5): what the viewer shows of a file, its bytes to show, the beginning of a text and the small
pictures of tiles and the strip. Every route asks what the download asks: an account that reaches the drawer (owner,
"Lesen", "Bearbeiten", AC-8), a file that is there (EC-5); after a file or its drawer is gone, a new preview finds
nothing, one under way runs to its end (EC-6).

Opening a preview is seeing the file (TRANS-8 AC-2): it is no longer new. It is never a pickup (AC-7, TRANS-9 EC-4).

Nothing a file holds runs in nextrans (EC-7): the bytes come with the type the server found (never the browser's
guess, ``nosniff``), ``inline`` and with a policy of their own that allows no script and sandboxes the address when
somebody opens it alone. An SVG is shown only as a picture (``<img>``), a text only as text in the page, a PDF only
drawn by pdf.js on a canvas.
"""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response

from ..db import SessionLocal
from ..deps import Account, require_account
from ..errors import error
from ..models_drawers import FILE
from ..services import blobs, drawers, entries, news, preview_tickets, previews
from .downloads import ranged

router = APIRouter(prefix="/api/previews", tags=["previews"])

#: The policy of every byte of a preview: no script, no plugin, no form, nothing fetched; opened alone, a sandbox.
POLICY = "default-src 'none'; img-src data:; media-src 'self'; style-src 'unsafe-inline'; sandbox"


def inline(name: str) -> str:
    plain = "".join(char if 32 <= ord(char) < 127 and char not in '"\\' else "_" for char in name) or "preview"
    return f"inline; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"


def _headers(name: str, cache: str = "private, no-store") -> dict[str, str]:
    return {"Content-Disposition": inline(name), "Content-Security-Policy": POLICY, "X-Content-Type-Options": "nosniff",
            "Cache-Control": cache, "Cross-Origin-Resource-Policy": "same-origin"}


def _file(entry_id: int, account_id: int) -> tuple[str, int, str, int]:
    """Name, size and file on disk of a file the account sees, and its drawer; refused like a download would be."""
    with SessionLocal() as db:
        row = db.get(entries.Entry, entry_id)
        if row is None or row.kind != FILE:
            raise error("not_found", "Not found.", 404)
        drawers.reach(db, row.drawer_id, account_id)
        if row.missing or (not row.blob and row.size):
            raise error("file_missing", "The file is not on this server.", 404)
        return row.name, row.size, row.blob, row.drawer_id


def describe_file(entry_id: int, name: str, size: int, blob: str, base: str) -> dict[str, Any]:
    """What the viewer shows of a file, its bytes under ``base`` (``/api/previews/entries``, or a guest's)."""
    found = previews.kind_of(name, blob, size)
    kind = previews.IMAGE if found.kind in (previews.HEIC, previews.SVG) else found.kind
    shown = f"{base}/{entry_id}/content" if kind in (previews.IMAGE, previews.VIDEO, previews.AUDIO,
                                                     previews.PDF) else ""
    if found.kind == previews.HEIC:
        # The browser cannot show HEIC: the picture the server makes of it (EC-2); the file itself stays as it is.
        shown = f"{base}/{entry_id}/view?s={blobs.stamp(blob)}"
    return {"id": entry_id, "kind": kind, "type": found.media_type.split(";")[0], "content": shown}


def content_of(name: str, size: int, blob: str, request: Request) -> Response:
    found = previews.kind_of(name, blob, size)
    if found.kind not in (previews.IMAGE, previews.SVG, previews.VIDEO, previews.AUDIO, previews.PDF):
        raise error("no_preview", "There is no preview for this file.", 404)
    try:
        handle = open(blobs.path_of(blob), "rb")  # noqa: SIM115 - closed by the stream
    except OSError:
        raise error("file_missing", "The file is not on this server.", 404) from None
    headers = {**_headers(name), "Accept-Ranges": "bytes"}
    return ranged(handle, size, request.headers.get("range", ""), found.media_type, headers)


def text_of(name: str, size: int, blob: str) -> dict[str, Any]:
    if previews.kind_of(name, blob, size).kind != previews.TEXT:
        raise error("no_preview", "There is no preview for this file.", 404)
    try:
        shown, cut = previews.text_of(blob, size)
    except OSError:
        raise error("file_missing", "The file is not on this server.", 404) from None
    return {"text": shown, "cut": cut}


async def picture_of(name: str, size: int, blob: str, longest: int, kinds: tuple[str, ...]) -> Response:
    """A picture made from the file, in line with every other (``services/previews.picture``)."""
    found = await run_in_threadpool(previews.kind_of, name, blob, size)
    if found.kind not in kinds:
        raise error("no_preview", "There is no preview for this file.", 404)
    try:
        made = await previews.picture(blob, longest)
    except previews.Busy:
        raise error("busy", "The server is busy. Please try again.", 503) from None
    if made is None:
        raise error("no_preview", "There is no preview for this file.", 404)
    # The same id is always the same file (nothing replaces a file's bytes): the browser may keep it a day.
    return FileResponse(made, media_type="image/webp", headers=_headers(name, "private, max-age=86400"))


def _viewer(entry_id: int, request: Request, t: str = "") -> int:
    """Who looks: the account of a ticket for this file (``?t=``, nextrans-ios: a player fetches without headers),
    else the signed-in account as everywhere."""
    if t:
        return preview_tickets.account_of(t, entry_id)
    return require_account(request).id


#: The routes a ticket's address names: the bytes of a preview and the picture of a HEIC photo.
Viewer = Annotated[int, Depends(_viewer)]

THUMB_KINDS = (previews.IMAGE, previews.HEIC)
VIEW_KINDS = (previews.HEIC,)


@router.get("/entries/{entry_id}", summary="What the preview of a file shows (opening it sees it)")
def describe(entry_id: int, account: Account) -> dict[str, Any]:
    name, size, blob, _drawer = _file(entry_id, account.id)
    shown = describe_file(entry_id, name, size, blob, "/api/previews/entries")
    with SessionLocal() as db:
        news.seen(db, account.id, [entry_id])
    return shown


@router.get("/entries/{entry_id}/content", summary="The bytes a preview shows (inline, with ranges)")
def content(entry_id: int, request: Request, viewer: Viewer) -> Response:
    name, size, blob, _drawer = _file(entry_id, viewer)
    return content_of(name, size, blob, request)


@router.get("/entries/{entry_id}/text", summary="The beginning of a text file, as text")
def text(entry_id: int, account: Account) -> dict[str, Any]:
    name, size, blob, _drawer = _file(entry_id, account.id)
    return text_of(name, size, blob)


@router.get("/entries/{entry_id}/thumb", summary="The small picture of a picture file (tiles, the strip)")
async def thumb(entry_id: int, account: Account) -> Response:
    name, size, blob, _drawer = await run_in_threadpool(_file, entry_id, account.id)
    return await picture_of(name, size, blob, previews.THUMB, THUMB_KINDS)


@router.get("/entries/{entry_id}/view", summary="A HEIC photo as a picture the browser shows")
async def view(entry_id: int, viewer: Viewer) -> Response:
    name, size, blob, _drawer = await run_in_threadpool(_file, entry_id, viewer)
    return await picture_of(name, size, blob, previews.VIEW, VIEW_KINDS)


@router.post("/entries/{entry_id}/ticket", summary="A short-lived address that plays the preview without headers")
def ticket(entry_id: int, request: Request, account: Account) -> dict[str, Any]:
    """For a player that fetches by itself (AVPlayer): the preview's address with a ticket for this account and file,
    good for 30 minutes and in ranges. It is neither "seen" nor a pickup; ``describe`` is what opens the file."""
    name, size, blob, _drawer = _file(entry_id, account.id)
    shown = describe_file(entry_id, name, size, blob, "/api/previews/entries")["content"]
    if not shown:
        raise error("no_preview", "There is no preview for this file.", 404)
    made, until = preview_tickets.make(account.id, entry_id, preview_tickets.source_of(request))
    return {"url": f"{shown}{'&' if '?' in shown else '?'}t={made}", "expires_at": until.isoformat()}
