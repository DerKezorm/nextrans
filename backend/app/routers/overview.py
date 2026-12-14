""""Zuletzt abgelegt" over every drawer one sees (nextrans-ios SRV-5, the web's place in the sidebar too) and what
changed since an anchor (SRV-7, the app's last state). Both for the browser, a paired device and an API key with the
right "read"."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from ..deps import Account, DbSession
from ..services import changes, recent

router = APIRouter(prefix="/api", tags=["overview"])


@router.get("/recent", summary="Every file of every drawer one sees, the newest first, a page at a time")
def recent_files(account: Account, db: DbSession, cursor: str = Query(default="", max_length=64),
                 limit: int = Query(default=recent.PAGE)) -> dict[str, Any]:
    return recent.page(db, account.id, cursor=cursor or None, limit=limit)


@router.get("/changes", summary="What changed in the drawers one sees since an anchor; without one, everything")
def changed(account: Account, db: DbSession, since: str | None = Query(default=None, max_length=64)) -> dict[str, Any]:
    return changes.collect(db, account.id, since)
