"""``GET /api/live``: the stream an open page listens to (Server-Sent Events), as in nextime. It carries only "changed":
the page then asks for its drawers again (TRANS-8 AC-9). A comment every 20 seconds keeps proxies from closing it; a
session that ended (or a paired device disconnected) closes it, and the page falls back to asking now and then until
it can listen again. The app listens the same way with its device key (nextrans-ios SRV-2)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from ..db import SessionLocal
from ..deps import Account, _bearer, is_device
from ..security import SESSION_COOKIE, session_account
from ..services import live

router = APIRouter(tags=["live"])

#: Seconds between two keep-alive comments; each also checks that the session still holds.
BEAT = 20


def _still_signed_in(cookie: str | None, account_id: int, device_key: str = "") -> bool:
    """The session, or for a paired device (the app, ``Bearer trd_…``) its key, still opens the account."""
    with SessionLocal() as db:
        if device_key:
            from ..services import geraete
            from ..vendor.nexgeraete import DeviceRefused

            try:
                caller = geraete.authenticate(db, device_key)
            except DeviceRefused:
                return False
            db.commit()
            return str(caller.holder.id) == str(account_id)
        found = session_account(db, cookie)
        return found is not None and found.id == account_id


@router.get("/api/live", summary="Changes of the drawers one sees as they happen (Server-Sent Events)")
async def stream(request: Request, account: Account) -> StreamingResponse:
    cookie = request.cookies.get(SESSION_COOKIE)
    device_key = _bearer(request) if is_device(request) else ""
    entry = live.subscribe(account.id)

    async def events() -> AsyncIterator[bytes]:
        try:
            yield b"retry: 5000\n: listening\n\n"
            while True:
                try:
                    message = await asyncio.wait_for(entry[1].get(), BEAT)
                except TimeoutError:
                    if await request.is_disconnected():
                        return
                    if not await asyncio.to_thread(_still_signed_in, cookie, account.id, device_key):
                        return
                    yield b": beat\n\n"
                    continue
                yield f"event: {message}\ndata: {{}}\n\n".encode()
        finally:
            live.unsubscribe(account.id, entry)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
