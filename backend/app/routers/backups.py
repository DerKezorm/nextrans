"""Storage and backups over HTTP, operator only: the routes of the shared module ``sicherung``.

``/api/server/storage``: the module's own ways (the card "Speicher", the schedule with its time, the list, check,
download, restore, delete, upload). nextrans is new with the module: there are no ways of before to keep.

Download, restore, delete and upload ask for the operator's password again (``confirm_operator``: an account from a
provider confirms with a fresh sign-in there; wrong tries count like a sign-in).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from ..db import SessionLocal
from ..deps import OperatorAccount, confirm_operator
from ..errors import error
from ..services import backups  # noqa: F401  (configures the module before its routes are used)
from ..vendor.nexsicherung import routes


def _confirm(request: Request, account: Any, password: str) -> None:
    with SessionLocal() as db:
        confirm_operator(request, db, account, password)


def _error(code: str, text: str, status: int) -> Exception:
    return error(code, text, status)


def _viewer(account: Any) -> int:
    """Who asks for a check (nextrans's check names nobody's content)."""
    return int(account.id)


router = APIRouter()
router.include_router(routes.router(operator=OperatorAccount, confirm=_confirm, error=_error, viewer=_viewer,
                                    prefix="/api/server/storage"))
