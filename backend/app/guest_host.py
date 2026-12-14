"""The address for guests answers only the guest pages (TRANS-10 AC-7, EC-10; TRANS-11 EC-16).

An operator may open only the address for guests to the outside (TRANS-12) and keep the app and its sign-in inside.
A request that comes to the host of that address, when it is another than the normal address's, reaches the pages of
links and mailboxes, their API, the page's own files and the languages; everything else answers "not found", as if
it were not there: no sign-in, no other drawer, no settings.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy.exc import SQLAlchemyError

#: What a guest address answers.
GUEST_PATHS = re.compile(
    r"^/(?:g|b)/[A-Za-z0-9_-]{1,100}/?$"
    r"|^/api/(?:g|b)/[A-Za-z0-9_-]{1,100}(?:/.*)?$"
    r"|^/api/guest-check/[A-Za-z0-9_-]{1,100}$"
    r"|^/api/locales(?:/.*)?$"
    r"|^/assets/[^/]+$"
    r"|^/icons/[^/]+$"
    r"|^/(?:favicon\.svg|logo\.svg|theme\.js|robots\.txt)$"
)
#: How long the host of the address for guests is kept before it is read again.
CACHE_SECONDS = 5.0

_cache: dict[str, Any] = {"at": 0.0, "hosts": ("", "")}
_lock = threading.Lock()


def host_name(host: str) -> str:
    """The name of a host as it is compared: without the port, without a dot at the end, in small letters.

    ``gast.example.com``, ``GAST.example.com:443``, ``gast.example.com.:8443`` are all ``gast.example.com``;
    ``[2001:db8::1]:443`` is ``2001:db8::1``. A proxy may hand the host on in any of these forms, and each of them
    must meet the same wall.
    """
    name = host.strip().lower()
    if name.startswith("["):
        end = name.find("]")
        name = name[1:end] if end > 0 else name[1:]
    elif name.count(":") == 1:
        name = name.split(":", 1)[0]
    return name.rstrip(".")


def _host(url: str) -> str:
    try:
        return host_name(urlsplit(url).netloc.rsplit("@", 1)[-1] if url else "")
    except ValueError:
        return ""


def _hosts() -> tuple[str, str]:
    """The host of the address for guests and of the normal address ("" for none)."""
    now = time.monotonic()
    with _lock:
        if now - _cache["at"] < CACHE_SECONDS:
            return _cache["hosts"]
    from .db import SessionLocal
    from .services import settings_service

    try:
        with SessionLocal() as db:
            found = (_host(str(settings_service.get(db, "guest_url") or "")),
                     _host(settings_service.public_url(db) or ""))
    except SQLAlchemyError:
        # A database that cannot answer this moment: the hosts known last, the next request asks again.
        with _lock:
            return _cache["hosts"]
    with _lock:
        _cache.update(at=now, hosts=found)
    return found


def forget() -> None:
    with _lock:
        _cache.update(at=0.0, hosts=("", ""))


def guest_only(host: str) -> bool:
    guest, public = _hosts()
    return bool(guest) and host_name(host) == guest and guest != public


class GuestHostMiddleware:
    """Pure ASGI, so downloads and uploads stream through untouched."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope["type"] in ("http", "websocket"):
            headers = dict(scope.get("headers") or [])
            host = headers.get(b"host", b"").decode("latin-1")
            if host and guest_only(host) and not GUEST_PATHS.match(scope.get("path", "")):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                body = json.dumps({"detail": {"code": "not_found", "message": "Not found."}}).encode()
                await send({"type": "http.response.start", "status": 404,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"content-length", str(len(body)).encode())]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)
