"""The link for guests (TRANS-10): the owner's routes under ``/api/drawers/{id}/guest-link`` and the guest's under
``/api/g/{token}``, the only ones besides the mailbox's a guest address answers (``guest_host.py``).

A guest's page first opens a visit (``POST /api/g/{token}/visit``, with the password where the link has one); every
later request of the page names the visit by its key in the header ``X-Nextrans-Guest``. What the browser fetches by
itself (a download, a picture, a video) carries a ticket of the visit instead (``?t=``, ``guests.ticket``), which the
page gets with every look and before every download: the key never stands in an address, a log or a history.
Downloads count as the visit's pickup once they went out to the last byte (``guest_links.picked_up``); previews never
count and never mark anything seen.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StrictInt

from ..db import SessionLocal
from ..deps import Account, DbSession
from ..errors import error
from ..models_drawers import FILE, OWNER
from ..services import blobs, deliveries, drawers, entries, guest_links, guests, idempotency, previews, zips
from . import downloads
from . import previews as preview_routes

router = APIRouter(tags=["guest links"])


# --- The owner --------------------------------------------------------------------------------------------------------


class OptionsIn(BaseModel):
    """What changes: a field left out stays, ``null`` takes it away."""

    password: str | None = Field(default=None, max_length=guests.PASSWORD_MAX)
    limit: StrictInt | None = None


def _owner_view(db: DbSession, request: Request, drawer_id: int, account: Any) -> dict[str, Any]:
    drawer, _level = drawers.reach(db, drawer_id, account.id, OWNER)
    return guest_links.owner_view(db, request, drawer)


@router.get("/api/drawers/{drawer_id}/guest-link", summary="The drawer's link for guests (its owner only)")
def owner_link(drawer_id: int, request: Request, account: Account, db: DbSession) -> dict[str, Any]:
    return _owner_view(db, request, drawer_id, account)


@router.post("/api/drawers/{drawer_id}/guest-link", summary="Make the drawer's link for guests (one per drawer)")
def make_link(drawer_id: int, request: Request, account: Account, db: DbSession) -> dict[str, Any]:
    guest_links.create(db, request, account, drawer_id)
    return _owner_view(db, request, drawer_id, account)


@router.post("/api/drawers/{drawer_id}/guest-link/ensure",
             summary="The drawer's link for guests in one step: the one it has, or a new one with the defaults")
def ensure_link(drawer_id: int, request: Request, account: Account, db: DbSession) -> dict[str, Any]:
    """For "Gast-Link danach teilen" of the app (nextrans-ios SRV-9): the link the drawer has, as it is (password,
    limit, used up), or a new one without password and limit, in a drawer that stays for its days from the start
    (TRANS-14). Also while files are still on their way in. Only the owner (``owner_only``); ``made`` says whether
    this request made it. With ``Idempotency-Key`` the same key answers the same way again and never makes a second
    one, even after the link was revoked meanwhile (then ``link`` is null)."""
    key = idempotency.key_of(request)
    asked = idempotency.fingerprint(idempotency.GUEST_LINK, {"drawer": drawer_id})
    _owner_view(db, request, drawer_id, account)
    with idempotency.held(account.id, key):
        known = idempotency.found(db, account.id, key, idempotency.GUEST_LINK, asked)
        if known is not None:
            return {**_owner_view(db, request, drawer_id, account), "made": known.target == "made"}
        made = guest_links.row_of(db, drawer_id) is None
        guest_links.create(db, request, account, drawer_id)
        idempotency.remember(db, account.id, key, idempotency.GUEST_LINK, asked, "made" if made else "found")
        return {**_owner_view(db, request, drawer_id, account), "made": made}


@router.patch("/api/drawers/{drawer_id}/guest-link", summary="Password and limit of pickups of the link")
def change_link(drawer_id: int, payload: OptionsIn, request: Request, account: Account,
                db: DbSession) -> dict[str, Any]:
    changes = {name: getattr(payload, name) for name in payload.model_fields_set}
    guest_links.change(db, account, drawer_id, **changes)
    return _owner_view(db, request, drawer_id, account)


class ExtendIn(BaseModel):
    """"Verlängern" in a drawer that stays (TRANS-14): whole days from now, checked by the service (EC-18)."""

    days: Any = None


@router.post("/api/drawers/{drawer_id}/guest-link/extend", summary="Give the link of a drawer that stays days from now")
def extend_link(drawer_id: int, payload: ExtendIn, request: Request, account: Account,
                db: DbSession) -> dict[str, Any]:
    guest_links.extend(db, account, drawer_id, payload.days)
    return _owner_view(db, request, drawer_id, account)


@router.delete("/api/drawers/{drawer_id}/guest-link", status_code=204, summary="Revoke the link for guests")
def revoke_link(drawer_id: int, account: Account, db: DbSession) -> Response:
    guest_links.revoke(db, account, drawer_id)
    return Response(status_code=204)


# --- The guest --------------------------------------------------------------------------------------------------------


class VisitIn(BaseModel):
    key: str = Field(default="", max_length=guests.KEY_MAX)
    password: str | None = Field(default=None, max_length=guests.PASSWORD_MAX)


#: The header the page names its visit in (the mailbox's pages use the same).
GUEST_HEADER = "X-Nextrans-Guest"


def _who(db: Any, opened: guest_links.Opened, request: Request, t: str) -> Any:
    """The visit of the request: by its key in the header, else by a ticket in the address; None for neither."""
    key = guests.clean_key(request.headers.get(GUEST_HEADER, ""))
    if key:
        return guest_links.visit_of(db, opened, key)
    return guest_links.visit_by_ticket(db, opened, t) if t else None


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"


@router.post("/api/g/{token}/visit", summary="Open the page of a link for guests (a visit per tab)")
def open_visit(token: str, payload: VisitIn, request: Request, response: Response, db: DbSession) -> dict[str, Any]:
    _private(response)
    opened = guest_links.find(db, token)
    visit, key = guest_links.visit(db, request, opened, guests.clean_key(payload.key), payload.password)
    return {"key": key, "ticket": guests.ticket(visit.id), **guest_links.view(db, opened, visit)}


@router.get("/api/g/{token}", summary="The page of a link for guests, again (an open visit)")
def page(token: str, request: Request, response: Response, db: DbSession) -> dict[str, Any]:
    _private(response)
    opened = guest_links.find(db, token)
    visit = _who(db, opened, request, "")
    if visit is None:
        raise error("guest_visit", "Open the page of the link first.", 403)
    return {"ticket": guests.ticket(visit.id), **guest_links.view(db, opened, visit)}


def _entry(db: Any, opened: guest_links.Opened, entry_id: int) -> entries.Entry:
    row = db.get(entries.Entry, entry_id)
    if row is None or row.drawer_id != opened.drawer.id or row.kind != FILE:
        raise error("not_found", "Not found.", 404)
    if row.missing or (not row.blob and row.size):
        raise error("file_missing", "The file is not on this server.", 404)
    return row


@router.get("/api/g/{token}/ready", summary="Whether a download of this visit may start now, with its ticket")
def ready(token: str, request: Request, response: Response) -> dict[str, str]:
    """The page asks before it starts a download, so that it can say "aufgebraucht" or "gerade belegt" (409
    ``guest_busy``) instead of a download that fails; the download itself checks again and takes the place. The
    answer is a fresh ticket for the download's address."""
    _private(response)
    with SessionLocal() as db:
        opened = guest_links.find(db, token)
        visit = guest_links.may_download(db, opened, _who(db, opened, request, ""))
        guest_links.may_start(db, opened, visit)
        return {"ticket": guests.ticket(visit.id)}


@router.get("/api/g/{token}/files/{entry_id}", summary="One file for a guest (with ranges)")
def download_file(token: str, entry_id: int, request: Request, t: str = "") -> Response:
    with SessionLocal() as db:
        opened = guest_links.find(db, token)
        visit = guest_links.may_download(db, opened, _who(db, opened, request, t))
        row = _entry(db, opened, entry_id)
        place = guest_links.take_place(db, opened, visit)
        name, size, blob, visit_id = row.name, row.size, row.blob, visit.id
    if not blob:
        try:
            guest_links.picked_up(visit_id, [entry_id], [])
        finally:
            place.leave()
        return Response(content=b"", media_type="application/octet-stream",
                        headers={"Content-Disposition": downloads.disposition(name)})
    try:
        handle = open(blobs.path_of(blob), "rb")  # noqa: SIM115 - closed by the stream
    except OSError:
        place.leave()
        raise error("file_missing", "The file is not on this server.", 404) from None

    def sent(start: int, count: int) -> None:
        # Counted first, the place given up after: the two together never pass the limit.
        try:
            if deliveries.note(entry_id, size, start, count, visit_id=visit_id):
                guest_links.picked_up(visit_id, [entry_id], [])
        finally:
            place.leave()

    headers = {"Content-Disposition": downloads.disposition(name), "Accept-Ranges": "bytes",
               "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}
    return downloads.ranged(handle, size, request.headers.get("range", ""), "application/octet-stream", headers,
                            on_sent=sent, on_step=place.step)


@router.get("/api/g/{token}/zip", summary="Everything, or a folder, as a ZIP for a guest")
def download_zip(token: str, request: Request, t: str = "", folder: int | None = None) -> StreamingResponse:
    with SessionLocal() as db:
        opened = guest_links.find(db, token)
        visit = guest_links.may_download(db, opened, _who(db, opened, request, t))
        rows = entries.all_of(db, opened.drawer.id)
        if folder is not None:
            top = entries.folder_of(db, opened.drawer.id, folder)
            assert top is not None
            roots, name, made_of = [row.id for row in rows if row.parent_id == top.id], top.name, top.id
        else:
            roots, name, made_of = [row.id for row in rows if row.parent_id is None], opened.drawer.name, None
        for row in rows:
            db.expunge(row)
        place = guest_links.take_place(db, opened, visit)
        visit_id = visit.id
    chosen = zips.members(rows, roots)
    files = [member.entry.id for member in chosen if member.entry.kind == FILE]
    folders = [member.entry.id for member in chosen if member.entry.kind != FILE]
    if made_of is not None:
        folders.insert(0, made_of)
    parts = downloads.counted(zips.stream(chosen), lambda: guest_links.picked_up(visit_id, files, folders),
                              on_close=place.leave, on_step=place.step)
    return downloads.ClosingStream(parts, media_type="application/zip",
                             headers={"Content-Disposition": downloads.disposition(f"{name}.zip"),
                                      "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"})


# --- Previews (TRANS-5 for guests): never a pickup, never "seen" -----------------------------------------------------


def _shown(token: str, entry_id: int, request: Request, t: str) -> tuple[str, int, str]:
    with SessionLocal() as db:
        opened = guest_links.find(db, token)
        if _who(db, opened, request, t) is None:
            raise error("guest_visit", "Open the page of the link first.", 403)
        row = _entry(db, opened, entry_id)
        return row.name, row.size, row.blob


@router.get("/api/g/{token}/previews/{entry_id}", summary="What the preview of a file shows, for a guest")
def describe(token: str, entry_id: int, request: Request) -> dict[str, Any]:
    with SessionLocal() as db:
        opened = guest_links.find(db, token)
        visit = _who(db, opened, request, "")
        if visit is None:
            raise error("guest_visit", "Open the page of the link first.", 403)
        visit_id = visit.id
    name, size, blob = _shown(token, entry_id, request, "")
    found = preview_routes.describe_file(entry_id, name, size, blob, f"/api/g/{token}/previews")
    if found["content"]:
        # The viewer's <img>, <video> and PDF fetch it by themselves: with a ticket, never the key.
        found["content"] += ("&" if "?" in found["content"] else "?") + f"t={guests.ticket(visit_id)}"
    return found


@router.get("/api/g/{token}/previews/{entry_id}/content", summary="The bytes a guest's preview shows")
def content(token: str, entry_id: int, request: Request, t: str = "") -> Response:
    name, size, blob = _shown(token, entry_id, request, t)
    return preview_routes.content_of(name, size, blob, request)


@router.get("/api/g/{token}/previews/{entry_id}/text", summary="The beginning of a text file, for a guest")
def text(token: str, entry_id: int, request: Request) -> dict[str, Any]:
    name, size, blob = _shown(token, entry_id, request, "")
    return preview_routes.text_of(name, size, blob)


@router.get("/api/g/{token}/previews/{entry_id}/thumb", summary="The small picture of a picture file, for a guest")
async def thumb(token: str, entry_id: int, request: Request, t: str = "") -> Response:
    name, size, blob = await run_in_threadpool(_shown, token, entry_id, request, t)
    return await preview_routes.picture_of(name, size, blob, previews.THUMB, preview_routes.THUMB_KINDS)


@router.get("/api/g/{token}/previews/{entry_id}/view", summary="A HEIC photo as a picture, for a guest")
async def view(token: str, entry_id: int, request: Request, t: str = "") -> Response:
    name, size, blob = await run_in_threadpool(_shown, token, entry_id, request, t)
    return await preview_routes.picture_of(name, size, blob, previews.VIEW, preview_routes.VIEW_KINDS)
