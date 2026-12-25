"""Putting files in (TRANS-3) over tus 1.0 (core, creation, termination): why tus, and what is checked when, stands in
``services/uploads.py``. A piece is written to disk as it arrives, in parts of at most 1 MB; nothing waits in memory.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import logging
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect

from ..db import SessionLocal
from ..deps import Account
from ..errors import detail, error
from ..models_drawers import Upload
from ..services import idempotency, storage, uploads

logger = logging.getLogger("nextrans.uploads")
router = APIRouter(prefix="/api/uploads", tags=["uploads"])

TUS_VERSION = "1.0.0"
TUS_HEADERS = {"Tus-Resumable": TUS_VERSION, "Cache-Control": "no-store"}
#: What goes to disk at once.
WRITE_PIECE = 1024 * 1024

#: One PATCH per upload at a time; a second one meanwhile hears "locked" and tries again (tus-js-client does).
_busy: dict[str, asyncio.Lock] = {}


def metadata(header: str) -> dict[str, str]:
    """``Upload-Metadata``: comma separated ``key base64value`` pairs."""
    found: dict[str, str] = {}
    for pair in header.split(","):
        parts = pair.strip().split(" ", 1)
        if not parts[0]:
            continue
        try:
            found[parts[0]] = base64.b64decode(parts[1], validate=True).decode("utf-8") if len(parts) > 1 else ""
        except (binascii.Error, UnicodeDecodeError, ValueError):
            raise error("invalid_input", "The input is not valid.", 400, fields=["Upload-Metadata"]) from None
    return found


def _digits(text: str) -> bool:
    """Plain digits 0 to 9 only: ``str.isdigit`` also takes "²" or "٣", which ``int`` refuses (TRANS-3)."""
    return text.isascii() and text.isdigit() and len(text) <= 20


def whole(text: str | None, field: str) -> int:
    if text is None or not _digits(text):
        raise error("invalid_input", "The input is not valid.", 400, fields=[field])
    return int(text)


def number_or_none(text: str, field: str) -> int | None:
    if not text:
        return None
    if not _digits(text):
        raise error("invalid_input", "The input is not valid.", 400, fields=[field])
    return int(text)


@router.options("", summary="What this tus server offers", include_in_schema=False)
def options() -> Response:
    return Response(status_code=204, headers={**TUS_HEADERS, "Tus-Version": TUS_VERSION,
                                               "Tus-Extension": "creation,termination"})


@router.post("", status_code=201, summary="Start putting a file in (tus creation)")
def create(request: Request, account: Account) -> Response:
    """With ``Idempotency-Key`` (the app, SRV-10) the same key gives the same upload again for seven days: its address
    and how far it came, or "all there" with the entry once it arrived; never a second file " (2)". An upload that
    was given up meanwhile (quiet too long) starts anew under the same key (TRANSIOS-6 EC-11)."""
    length = whole(request.headers.get("upload-length"), "Upload-Length")
    meta = metadata(request.headers.get("upload-metadata", ""))
    drawer_id = number_or_none(meta.get("drawer", ""), "drawer")
    if drawer_id is None:
        raise error("invalid_input", "The input is not valid.", 400, fields=["drawer"])
    folder_id = number_or_none(meta.get("folder", ""), "folder")
    key = idempotency.key_of(request)
    asked = idempotency.fingerprint(idempotency.UPLOAD, {"drawer": drawer_id, "folder": folder_id,
                                                         "name": meta.get("name"), "length": length})
    by_device = getattr(request.state, "device", None) is not None
    with idempotency.held(account.id, key), SessionLocal() as db:
        known = idempotency.found(db, account.id, key, idempotency.UPLOAD, asked)
        if known is not None and known.entry is not None:
            return Response(status_code=201, headers={**TUS_HEADERS, "Location": "/api/uploads/done",
                                                      "Upload-Offset": str(length),
                                                      "Nextrans-Entry": str(known.entry)})
        if known is not None and db.get(Upload, known.target) is not None:
            row = uploads.own(db, known.target, account.id)
            uploads.check_target(db, row)
            uploads.touched(row.id)
            return Response(status_code=201, headers={**TUS_HEADERS, "Location": f"/api/uploads/{row.id}",
                                                      "Upload-Offset": str(uploads.offset_of(row.id))})
        row, entry = uploads.create(db, account, drawer_id=drawer_id, folder_id=folder_id, name=meta.get("name"),
                                    length=length, by_device=by_device)
        if row is None:
            assert entry is not None
            idempotency.remember(db, account.id, key, idempotency.UPLOAD, asked, "", entry=entry.id)
            # An empty file is there at once (TRANS-3 EC-5); the upload's address answers "all there".
            return Response(status_code=201, headers={**TUS_HEADERS, "Location": "/api/uploads/done",
                                                      "Upload-Offset": "0", "Nextrans-Entry": str(entry.id)})
        idempotency.remember(db, account.id, key, idempotency.UPLOAD, asked, row.id)
        return Response(status_code=201, headers={**TUS_HEADERS, "Location": f"/api/uploads/{row.id}",
                                                  "Upload-Offset": "0"})


@router.head("/{upload_id}", summary="How far a file came (tus)")
def offset(upload_id: str, account: Account) -> Response:
    """An upload that arrived answers "all there" with its entry for seven days, also when the file was deleted since:
    a 404 would make the app or the browser that missed the last answer send the whole file again."""
    with SessionLocal() as db:
        there = idempotency.arrived(db, account.id, upload_id)
        if there is not None:
            entry, length = there
            return Response(status_code=200, headers={**TUS_HEADERS, "Upload-Offset": str(length),
                                                      "Upload-Length": str(length), "Nextrans-Entry": str(entry)})
        row = uploads.own(db, upload_id, account.id)
        uploads.check_target(db, row)
        length = row.length
    # Asking how far it came keeps an upload alive: an app in the background asks before every piece (SRV-8).
    uploads.touched(upload_id)
    return Response(status_code=200, headers={**TUS_HEADERS, "Upload-Offset": str(uploads.offset_of(upload_id)),
                                              "Upload-Length": str(length)})


def refusal(exc: HTTPException) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=TUS_HEADERS)


@router.patch("/{upload_id}", summary="The next bytes of a file (tus)")
async def append(upload_id: str, request: Request, account: Account) -> Response:
    refused = bad_type(request)
    if refused is not None:
        return refused
    start = whole(request.headers.get("upload-offset"), "Upload-Offset")
    with SessionLocal() as db:
        there = idempotency.arrived(db, account.id, upload_id)
    if there is not None:
        return mismatch(there[1])
    lock = busy_lock(upload_id)
    if lock is None:
        return locked()
    async with lock:
        try:
            return await stream_in(upload_id, request, start, check=lambda db: _checked(db, upload_id, account.id),
                                   finish=lambda: _finish(upload_id, account.id))
        finally:
            release(upload_id)


def _checked(db: Session, upload_id: str, account_id: int) -> Upload:
    row = uploads.own(db, upload_id, account_id)
    uploads.check_target(db, row)
    return row


def bad_type(request: Request) -> Response | None:
    """tus PATCH bodies come as ``application/offset+octet-stream``; anything else is refused."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/offset+octet-stream":
        return JSONResponse(status_code=415, headers=TUS_HEADERS,
                            content={"detail": detail("invalid_input", "The input is not valid.")})
    return None


def busy_lock(upload_id: str) -> asyncio.Lock | None:
    """The lock of one upload's PATCH, or None while another PATCH of it runs (it hears "locked" and tries again)."""
    lock = _busy.setdefault(upload_id, asyncio.Lock())
    return None if lock.locked() else lock


def release(upload_id: str) -> None:
    _busy.pop(upload_id, None)


def locked() -> Response:
    return JSONResponse(status_code=423, headers=TUS_HEADERS,
                        content={"detail": detail("busy", "The server is busy. Try again in a moment.")})


def mismatch(at: int) -> Response:
    """The piece does not begin where the upload stands (``at``)."""
    return JSONResponse(status_code=409, headers={**TUS_HEADERS, "Upload-Offset": str(at)},
                        content={"detail": detail("offset_mismatch", "The upload is elsewhere.", offset=at)})


async def stream_in(upload_id: str, request: Request, start: int, *, check: Callable[[Session], Upload],
                    finish: Callable[[], int]) -> Response:
    """The next bytes of an upload to its part file (also a mailbox's, TRANS-11): ``check`` finds the upload and
    whether it may still arrive, ``finish`` makes the entry once all bytes are there and answers its id."""
    with SessionLocal() as db:
        try:
            row = check(db)
        except HTTPException as exc:
            return refusal(exc)
        length = row.length
    at = uploads.offset_of(upload_id)
    if start != at:
        return mismatch(at)
    part = uploads.part_of(upload_id)
    handle = await asyncio.to_thread(open, part, "ab")
    buffer = bytearray()
    try:
        try:
            async for piece in request.stream():
                if at + len(buffer) + len(piece) > length:
                    raise error("too_large", "The request is too large.", 413)
                buffer += piece
                if len(buffer) >= WRITE_PIECE:
                    await asyncio.to_thread(handle.write, bytes(buffer))
                    at += len(buffer)
                    buffer.clear()
        except ClientDisconnect:
            # The connection broke (AC-4): what came stays, the next HEAD says how far.
            pass
        if buffer:
            await asyncio.to_thread(handle.write, bytes(buffer))
            at += len(buffer)
            buffer.clear()
        await asyncio.to_thread(handle.flush)
    except HTTPException as exc:
        return refusal(exc)
    except OSError as exc:
        if not storage.disk_full(exc):
            raise
        # The server's disk is full (EC-4): the part goes, nothing half stays.
        with contextlib.suppress(OSError):
            handle.close()
        with SessionLocal() as db:
            uploads.abandon(db, upload_id)
        logger.warning("Disk full while a file came in; the upload was given up")
        return refusal(error("server_full", "There is no room left on the server.", 507))
    finally:
        with contextlib.suppress(OSError):
            handle.close()
    await asyncio.to_thread(uploads.touched, upload_id)
    headers: dict[str, Any] = {**TUS_HEADERS, "Upload-Offset": str(at)}
    if at == length:
        try:
            entry_id = await asyncio.to_thread(finish)
        except HTTPException as exc:
            return refusal(exc)
        headers["Nextrans-Entry"] = str(entry_id)
    return Response(status_code=204, headers={key: str(value) for key, value in headers.items()})


def _finish(upload_id: str, account_id: int) -> int:
    with SessionLocal() as db:
        row = uploads.own(db, upload_id, account_id)
        return uploads.finish(db, row).id


@router.delete("/{upload_id}", status_code=204, summary="Give up a file on its way in (tus termination)")
def terminate(upload_id: str, account: Account) -> Response:
    with SessionLocal() as db:
        if upload_id != "done":
            uploads.abandon(db, uploads.own(db, upload_id, account.id).id)
    return Response(status_code=204, headers=TUS_HEADERS)
