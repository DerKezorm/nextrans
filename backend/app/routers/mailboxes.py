"""The mailbox (TRANS-11): the owner's routes under ``/api/drawers/{id}/mailbox`` and the guest's under
``/api/b/{token}``, the only ones besides the link's a guest address answers (``guest_host.py``).

A guest's page first opens its browser's guest (``POST /api/b/{token}/visit``, with the password where the mailbox has
one); every later request names it by its key in the header ``X-Nextrans-Guest``. Files come over tus 1.0 as in
``routers/uploads.py``, under ``/api/b/{token}/uploads``; the mailbox is checked again with every piece, so a mailbox
closed meanwhile ends the upload at once (EC-11).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, StrictInt

from ..db import SessionLocal
from ..deps import Account, DbSession
from ..models_drawers import OWNER, Upload
from ..services import drawers, guests, mailboxes, uploads
from . import uploads as tus

router = APIRouter(tags=["mailboxes"])

GUEST_HEADER = "x-nextrans-guest"


# --- The owner --------------------------------------------------------------------------------------------------------


class OptionsIn(BaseModel):
    """What changes: a field left out stays; ``password: null`` takes it away."""

    password: str | None = Field(default=None, max_length=guests.PASSWORD_MAX)
    limit: StrictInt | None = None


def _owner_view(db: DbSession, request: Request, drawer_id: int, account: Any) -> dict[str, Any]:
    drawer, _level = drawers.reach(db, drawer_id, account.id, OWNER)
    return mailboxes.owner_view(db, request, drawer)


@router.get("/api/drawers/{drawer_id}/mailbox", summary="The drawer's mailbox (its owner only)")
def owner_box(drawer_id: int, request: Request, account: Account, db: DbSession) -> dict[str, Any]:
    return _owner_view(db, request, drawer_id, account)


@router.post("/api/drawers/{drawer_id}/mailbox", summary="Open the drawer's mailbox (one per drawer)")
def open_box(drawer_id: int, request: Request, account: Account, db: DbSession) -> dict[str, Any]:
    mailboxes.create(db, request, account, drawer_id)
    return _owner_view(db, request, drawer_id, account)


@router.patch("/api/drawers/{drawer_id}/mailbox", summary="Limit and password of the mailbox")
def change_box(drawer_id: int, payload: OptionsIn, request: Request, account: Account,
               db: DbSession) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    if "password" in payload.model_fields_set:
        changes["password"] = payload.password
    if "limit" in payload.model_fields_set:
        changes["limit"] = payload.limit
    mailboxes.change(db, account, drawer_id, **changes)
    return _owner_view(db, request, drawer_id, account)


class ExtendIn(BaseModel):
    """"Verlängern" in a drawer that stays (TRANS-14): whole days from now, checked by the service (EC-18)."""

    days: Any = None


@router.post("/api/drawers/{drawer_id}/mailbox/extend", summary="Give the mailbox of a drawer that stays days from now")
def extend_mailbox(drawer_id: int, payload: ExtendIn, request: Request, account: Account,
                   db: DbSession) -> dict[str, Any]:
    mailboxes.extend(db, account, drawer_id, payload.days)
    return _owner_view(db, request, drawer_id, account)


@router.delete("/api/drawers/{drawer_id}/mailbox", status_code=204, summary="Close the mailbox")
def close_box(drawer_id: int, account: Account, db: DbSession) -> Response:
    mailboxes.close(db, account, drawer_id)
    return Response(status_code=204)


# --- The guest --------------------------------------------------------------------------------------------------------


class VisitIn(BaseModel):
    key: str = Field(default="", max_length=guests.KEY_MAX)
    password: str | None = Field(default=None, max_length=guests.PASSWORD_MAX)


class FolderIn(BaseModel):
    parent_id: int | None = None
    name: str = Field(max_length=1000)
    guest_name: str = Field(default="", max_length=1000)


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"


def _key(request: Request) -> str:
    return guests.clean_key(request.headers.get(GUEST_HEADER, ""))


@router.post("/api/b/{token}/visit", summary="Open the page of a mailbox (a guest per browser)")
def open_visit(token: str, payload: VisitIn, request: Request, response: Response, db: DbSession) -> dict[str, Any]:
    _private(response)
    opened = mailboxes.find(db, token)
    guest, key = mailboxes.visit(db, request, opened, guests.clean_key(payload.key), payload.password)
    return {"key": key, **mailboxes.view(db, opened, guest)}


@router.get("/api/b/{token}", summary="The page of a mailbox, again")
def page(token: str, request: Request, response: Response, db: DbSession) -> dict[str, Any]:
    _private(response)
    opened = mailboxes.find(db, token)
    return mailboxes.view(db, opened, mailboxes.guest_of(db, opened, _key(request)))


@router.post("/api/b/{token}/folders", status_code=201, summary="A folder the guest drops")
def make_folder(token: str, payload: FolderIn, request: Request, db: DbSession) -> dict[str, Any]:
    opened = mailboxes.find(db, token)
    guest = mailboxes.guest_of(db, opened, _key(request))
    made = mailboxes.make_folder(db, opened, guest, payload.parent_id, payload.name, payload.guest_name)
    return {"id": made.id, "name": made.name, "parent_id": made.parent_id}


@router.delete("/api/b/{token}/entries/{entry_id}", status_code=204, summary="Take back what the guest dropped")
def remove(token: str, entry_id: int, request: Request, db: DbSession) -> Response:
    opened = mailboxes.find(db, token)
    mailboxes.remove(db, opened, mailboxes.guest_of(db, opened, _key(request)), entry_id)
    return Response(status_code=204)


# --- The guest's files over tus ---------------------------------------------------------------------------------------


@router.options("/api/b/{token}/uploads", include_in_schema=False)
def options(token: str) -> Response:
    del token
    return tus.options()


@router.post("/api/b/{token}/uploads", status_code=201, summary="Start dropping a file (tus creation)")
def create(token: str, request: Request) -> Response:
    length = tus.whole(request.headers.get("upload-length"), "Upload-Length")
    meta = tus.metadata(request.headers.get("upload-metadata", ""))
    folder_id = tus.number_or_none(meta.get("folder", ""), "folder")
    with SessionLocal() as db:
        opened = mailboxes.find(db, token)
        guest = mailboxes.guest_of(db, opened, _key(request))
        row, entry = mailboxes.start_upload(db, opened, guest, folder_id=folder_id, name=meta.get("name"),
                                            length=length, guest_name=meta.get("guest", ""))
    if row is None:
        assert entry is not None
        return Response(status_code=201, headers={**tus.TUS_HEADERS, "Location": f"/api/b/{token}/uploads/done",
                                                  "Upload-Offset": "0", "Nextrans-Entry": str(entry.id)})
    return Response(status_code=201, headers={**tus.TUS_HEADERS, "Location": f"/api/b/{token}/uploads/{row.id}",
                                              "Upload-Offset": "0"})


def _checked(db: Any, token: str, key: str, upload_id: str) -> Upload:
    opened = mailboxes.find(db, token)
    row, _link = mailboxes.own_upload(db, opened, mailboxes.guest_of(db, opened, key), upload_id)
    return row


def _finish(token: str, key: str, upload_id: str) -> int:
    with SessionLocal() as db:
        opened = mailboxes.find(db, token)
        return mailboxes.finish(db, opened, mailboxes.guest_of(db, opened, key), upload_id).id


@router.head("/api/b/{token}/uploads/{upload_id}", summary="How far a dropped file came (tus)")
def offset(token: str, upload_id: str, request: Request) -> Response:
    with SessionLocal() as db:
        length = _checked(db, token, _key(request), upload_id).length
    return Response(status_code=200, headers={**tus.TUS_HEADERS, "Upload-Offset": str(uploads.offset_of(upload_id)),
                                              "Upload-Length": str(length)})


@router.patch("/api/b/{token}/uploads/{upload_id}", summary="The next bytes of a dropped file (tus)")
async def append(token: str, upload_id: str, request: Request) -> Response:
    refused = tus.bad_type(request)
    if refused is not None:
        return refused
    start = tus.whole(request.headers.get("upload-offset"), "Upload-Offset")
    key = _key(request)
    lock = tus.busy_lock(upload_id)
    if lock is None:
        return tus.locked()
    async with lock:
        try:
            return await tus.stream_in(upload_id, request, start,
                                       check=lambda db: _checked(db, token, key, upload_id),
                                       finish=lambda: _finish(token, key, upload_id))
        finally:
            tus.release(upload_id)


@router.delete("/api/b/{token}/uploads/{upload_id}", status_code=204, summary="Give up a dropped file (tus)")
def terminate(token: str, upload_id: str, request: Request) -> Response:
    if upload_id != "done":
        with SessionLocal() as db:
            try:
                _checked(db, token, _key(request), upload_id)
            except HTTPException:
                return Response(status_code=204, headers=tus.TUS_HEADERS)
            uploads.abandon(db, upload_id)
    return Response(status_code=204, headers=tus.TUS_HEADERS)

