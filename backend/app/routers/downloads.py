"""Getting files out (TRANS-4): one file unchanged in full quality (AC-3), a folder, a drawer or a choice as a ZIP
(AC-4, AC-10). Plain ``GET`` addresses, so the browser downloads them itself, with its own progress and pause.

A single file is opened before its answer starts: deleted meanwhile (the file, its folder, its drawer), the download in
progress runs to its end, the next one finds nothing (TRANS-2 EC-5, TRANS-4 EC-2). It answers ranges, so a browser can
go on with a broken download.

A file that arrived completely is a pickup (TRANS-9 AC-4, ``services/pickups.py``); one that broke off is none (EC-1).
A browser that resumes a download asks for the rest as a range: the pieces count once together they make the whole
file from its first byte (``services/deliveries.py``), a lone range at the end never does.
The preview has its own addresses (``routers/previews.py``) and never counts (TRANS-5 AC-7).
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from typing import Any, BinaryIO
from urllib.parse import quote

import anyio
from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..deps import Account
from ..errors import error
from ..models_drawers import FILE
from ..services import blobs, deliveries, drawers, entries, news, pickups, zips

logger = logging.getLogger("nextrans.downloads")
router = APIRouter(prefix="/api", tags=["downloads"])

PIECE = 1024 * 1024
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


def disposition(name: str) -> str:
    """``attachment`` with the name as it is (RFC 6266/5987) and a plain fallback for old clients."""
    plain = "".join(char if 32 <= ord(char) < 127 and char not in '"\\' else "_" for char in name) or "download"
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"


def _done(on_done: Callable[[], object] | None) -> None:
    """What a download that went out completely sets off; its failure never breaks the download itself."""
    if on_done is None:
        return
    try:
        on_done()
    except Exception:
        logger.exception("A finished download could not be noted as picked up")


def read(handle: BinaryIO, start: int, length: int, on_sent: Callable[[int], object] | None = None,
         on_step: Callable[[], object] | None = None) -> Iterator[bytes]:
    """``length`` bytes from ``start``, a piece at a time. ``on_sent`` gets, when the download ends however it ends,
    how many bytes went out (a piece counts once the next one was asked for, the last once the generator finished);
    ``on_step`` after every piece. A download that breaks off ends the generator at a ``yield``."""
    left, sent = length, 0
    try:
        handle.seek(start)
        while left > 0:
            data = handle.read(min(PIECE, left))
            if not data:
                break
            left -= len(data)
            yield data
            sent += len(data)
            if on_step is not None:
                on_step()
    finally:
        handle.close()
        if on_sent is not None:
            _done(lambda: on_sent(sent))


class ClosingStream(StreamingResponse):
    """A streamed answer whose parts are closed the moment it ends, also when the browser went away: Starlette leaves a
    generator it did not finish to the garbage collector, and only closing it tells ``read`` and ``counted`` how far the
    download came (a place under a guest link's limit is given back then, TRANS-10)."""

    def __init__(self, parts: Iterator[bytes], **options: Any) -> None:
        self._parts = parts
        super().__init__(parts, **options)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(self._parts.close)


def counted(parts: Iterable[bytes], on_done: Callable[[], object], on_close: Callable[[], object] | None = None,
            on_step: Callable[[], object] | None = None) -> Iterator[bytes]:
    """A stream that sets off ``on_done`` once its last part went out and ``on_close`` when it ends at all."""
    try:
        for part in parts:
            yield part
            if on_step is not None:
                on_step()
        _done(on_done)
    finally:
        if on_close is not None:
            _done(on_close)


@router.get("/downloads/entries/{entry_id}", summary="One file, unchanged (with ranges)")
def download_file(entry_id: int, request: Request, account: Account) -> Response:
    with SessionLocal() as db:
        row = db.get(entries.Entry, entry_id)
        if row is None or row.kind != FILE:
            raise error("not_found", "Not found.", 404)
        drawer, _level = drawers.reach(db, row.drawer_id, account.id)
        # Opened or downloaded: no longer new for this account (TRANS-8 AC-2); a part of it (a range) counts too.
        news.seen(db, account.id, [row.id])
        name, size, blob, drawer_id, entry_id = row.name, row.size, row.blob, row.drawer_id, row.id
        # Who may pick it up at all (TRANS-9 EC-3, EC-12): never the owner, never whoever put it in.
        counts = drawer.owner_id != account.id and row.added_by != account.id
        if row.missing or not row.blob:
            if row.size == 0 and not row.missing:
                if counts:
                    pickups.by_account(drawer_id, account.id, [entry_id])
                return Response(content=b"", media_type="application/octet-stream",
                                headers={"Content-Disposition": disposition(row.name)})
            raise error("file_missing", "The file is not on this server.", 404)
    try:
        handle = open(blobs.path_of(blob), "rb")  # noqa: SIM115 - closed by the stream
    except OSError:
        raise error("file_missing", "The file is not on this server.", 404) from None
    headers = {"Content-Disposition": disposition(name), "Accept-Ranges": "bytes", "Cache-Control": "private, no-store"}
    account_id = account.id

    def sent(start: int, count: int) -> None:
        if deliveries.note(entry_id, size, start, count, account_id=account_id):
            pickups.by_account(drawer_id, account_id, [entry_id])

    return ranged(handle, size, request.headers.get("range", ""), "application/octet-stream", headers,
                  on_sent=sent if counts else None)


def ranged(handle: BinaryIO, size: int, asked: str, media_type: str, headers: dict[str, str],
           on_sent: Callable[[int, int], object] | None = None,
           on_step: Callable[[], object] | None = None) -> Response:
    """The whole file or the range asked for (``Range: bytes=a-b``). ``on_sent(start, count)`` when the answer ends,
    however it ends, with where it began and how many bytes went out (``services/deliveries.py`` decides from that
    whether the whole file arrived); ``on_step`` after every piece."""
    wanted = _RANGE.match(asked.strip())
    start, length, status = 0, size, 200
    if wanted and size > 0 and (wanted.group(1) or wanted.group(2)):
        first, last = wanted.group(1), wanted.group(2)
        start = int(first) if first else max(0, size - int(last))
        end = min(int(last), size - 1) if first and last else size - 1
        if start >= size or start > end:
            handle.close()
            if on_sent is not None:
                _done(lambda: on_sent(0, 0))
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        length, status = end - start + 1, 206
        headers = {**headers, "Content-Range": f"bytes {start}-{end}/{size}"}
    headers = {**headers, "Content-Length": str(length)}
    done = None if on_sent is None else (lambda count: on_sent(start, count))
    return ClosingStream(read(handle, start, length, done, on_step), status_code=status, media_type=media_type,
                         headers=headers)


def _zip(name: str, chosen: list[zips.Member], drawer_id: int, account_id: int,
         top: int | None = None) -> StreamingResponse:
    """The ZIP; once it went out completely, every file in it and every folder of it counts as picked up (TRANS-9
    AC-4, AC-6), and the folder ``top`` it was made of."""
    files = [member.entry.id for member in chosen if member.entry.kind == FILE]
    folders = [member.entry.id for member in chosen if member.entry.kind != FILE]
    if top is not None:
        folders.insert(0, top)
    parts = counted(zips.stream(chosen), lambda: pickups.by_account(drawer_id, account_id, files, folders))
    return ClosingStream(parts, media_type="application/zip",
                             headers={"Content-Disposition": disposition(f"{name}.zip"),
                                      "Cache-Control": "private, no-store"})


@router.get("/downloads/drawers/{drawer_id}/zip", summary="A drawer or one of its folders as a ZIP")
def download_zip(drawer_id: int, account: Account, folder: int | None = None) -> StreamingResponse:
    with SessionLocal() as db:
        drawer, _level = drawers.reach(db, drawer_id, account.id)
        rows = entries.all_of(db, drawer_id)
        if folder is not None:
            top = entries.folder_of(db, drawer_id, folder)
            assert top is not None
            roots, name, made_of = [row.id for row in rows if row.parent_id == top.id], top.name, top.id
        else:
            roots, name, made_of = [row.id for row in rows if row.parent_id is None], drawer.name, None
        for row in rows:
            db.expunge(row)
        _seen(db, account.id, rows, roots)
    return _zip(name, zips.members(rows, roots), drawer_id, account.id, made_of)


def _seen(db: Session, account_id: int, rows: list[entries.Entry], roots: list[int]) -> None:
    """Every file a ZIP takes is no longer new for the account (TRANS-8 AC-2)."""
    inside: dict[int | None, list[entries.Entry]] = {}
    for row in rows:
        inside.setdefault(row.parent_id, []).append(row)
    chosen = {row.id: row for row in rows}
    files: list[int] = []
    waiting = [chosen[root] for root in roots if root in chosen]
    while waiting:
        row = waiting.pop()
        if row.kind == FILE:
            files.append(row.id)
        else:
            waiting.extend(inside.get(row.id, []))
    news.seen(db, account_id, files)


# --- A choice (AC-10): too many ids for an address, so a short-lived ticket first ------------------------------------

TICKET_SECONDS = 300
_tickets: dict[str, tuple[float, int, int, list[int]]] = {}
_tickets_lock = threading.Lock()


class ChoiceIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=100000)


@router.post("/drawers/{drawer_id}/zip", summary="A choice of entries as a ZIP: the address to download it from")
def choose_zip(drawer_id: int, payload: ChoiceIn, account: Account) -> dict[str, str]:
    with SessionLocal() as db:
        drawers.reach(db, drawer_id, account.id)
        entries.below(db, drawer_id, payload.ids)
    ticket = secrets.token_urlsafe(18)
    with _tickets_lock:
        now = time.monotonic()
        for stale in [key for key, value in _tickets.items() if now - value[0] > TICKET_SECONDS]:
            del _tickets[stale]
        _tickets[ticket] = (now, account.id, drawer_id, list(dict.fromkeys(payload.ids)))
    return {"url": f"/api/downloads/choices/{ticket}"}


@router.get("/downloads/choices/{ticket}", summary="The ZIP of a choice")
def download_choice(ticket: str, account: Account) -> StreamingResponse:
    with _tickets_lock:
        found = _tickets.get(ticket)
    if found is None or found[1] != account.id or time.monotonic() - found[0] > TICKET_SECONDS:
        raise error("not_found", "Not found.", 404)
    _when, _account, drawer_id, ids = found
    with SessionLocal() as db:
        drawer, _level = drawers.reach(db, drawer_id, account.id)
        rows = entries.all_of(db, drawer_id)
        known = {row.id for row in rows}
        for row in rows:
            db.expunge(row)
        _seen(db, account.id, rows, [entry_id for entry_id in ids if entry_id in known])
        name = drawer.name
    return _zip(name, zips.members(rows, [entry_id for entry_id in ids if entry_id in known]), drawer_id, account.id)
