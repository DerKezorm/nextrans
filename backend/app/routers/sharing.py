"""Sharing a drawer (TRANS-7): the routes of the shared module teilen under ``/api/sharing`` (people of the server,
the dialog, sharing, changing the level, taking back and leaving). The logic lives in ``services/sharing.py``;
nextrans has no iPhone app yet, so no app ways."""

from __future__ import annotations

from ..deps import Account
from ..errors import error
from ..services import sharing
from ..vendor import nexteilen
from ..vendor.nexteilen import api as nexteilen_api

sharing.install()


def _viewer(account: Account) -> nexteilen.Viewer:
    return sharing.viewer_of(account)


def _refuse(code: str, message: str, status: int, field: str = "") -> Exception:
    return error(code, message, status, field=field or None)


router = nexteilen_api.router(
    viewer=_viewer, store=sharing.request_store, prefix="/api/sharing", error=_refuse,
    schema_names={"LevelIn": "ShareLevelIn", "LinkIn": "ShareLinkIn"},
)
