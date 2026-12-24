"""Which paired device a request came from, for what happens far below its route (``services/widget_push.py``: the
device that made a change knows it already). ``deps.require_account`` names it on ``request.state``; the middleware
binds that state to the request's context, which its threads carry along. Outside a request nobody acts."""

from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Any

_state: ContextVar[dict[str, Any] | None] = ContextVar("nextrans_request_state", default=None)


def bind(state: dict[str, Any]) -> Token[dict[str, Any] | None]:
    return _state.set(state)


def unbind(token: Token[dict[str, Any] | None]) -> None:
    _state.reset(token)


def device_id() -> Any:
    """The device of this request; ``None`` for a browser, a guest, a program and the server itself."""
    device = (_state.get() or {}).get("device")
    return getattr(device, "id", None)
