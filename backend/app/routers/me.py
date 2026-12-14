"""What an account sees of itself beyond the account module: its room with a line per drawer (TRANS-12 AC-5), its
notices by mail (Settings › My account › Notices, TRANS-6 AC-9) and the time zone its mails speak in (TRANS-6 EC-5).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..deps import Account, DbSession
from ..models import Account as AccountRow
from ..models import utcnow
from ..models_drawers import FILE, Drawer, Entry, Upload
from ..services import content, drawers, notices

router = APIRouter(prefix="/api/me", tags=["me"])


class NoticesIn(BaseModel):
    new_files: bool | None = None
    expiring: bool | None = None
    picked_up: bool | None = None
    mailbox: bool | None = None
    shared: bool | None = None


class ZoneIn(BaseModel):
    zone: str = Field(max_length=notices.ZONE_MAX)


@router.get("/room", summary="The room the account takes, with a line per own drawer")
def room(account: Account, db: DbSession) -> dict[str, Any]:
    now = utcnow()
    # What ran out of drawers that stay is no longer counted (TRANS-14 AC-4).
    for staying in list(db.scalars(select(Drawer).where(Drawer.owner_id == account.id,
                                                        Drawer.content_days.is_not(None)))):
        content.sweep_drawer(db, staying, now)
    # Drawers that stay first, as in the sidebar (TRANS-14 AC-8).
    own = drawers.in_order(list(db.scalars(select(Drawer).where(Drawer.owner_id == account.id, drawers.alive(now)))))
    ids = [row.id for row in own]
    files = dict(db.execute(
        select(Entry.drawer_id, func.coalesce(func.sum(Entry.size), 0))
        .where(Entry.drawer_id.in_(ids), Entry.kind == FILE, Entry.missing.is_(False)).group_by(Entry.drawer_id)
    ).tuples().all()) if ids else {}
    coming = dict(db.execute(
        select(Upload.drawer_id, func.coalesce(func.sum(Upload.length), 0))
        .where(Upload.drawer_id.in_(ids)).group_by(Upload.drawer_id)
    ).tuples().all()) if ids else {}
    rows = [{"id": row.id, "name": row.name,
             "expires_at": row.expires_at.isoformat() if row.expires_at is not None else None,
             "content_days": row.content_days,
             "bytes": int(files.get(row.id, 0)) + int(coming.get(row.id, 0))} for row in own]
    return {"used": drawers.room_used(db, account.id, now), "room": drawers.limits(db).room, "drawers": rows}


@router.get("/notices", summary="Which notices the account gets by mail")
def read_notices(account: Account) -> dict[str, bool]:
    return notices.of(account)


@router.put("/notices", summary="Change the notices by mail")
def change_notices(payload: NoticesIn, account: Account, db: DbSession) -> dict[str, bool]:
    row = db.get(AccountRow, account.id)
    assert row is not None
    return notices.change(db, row, payload.model_dump(exclude_none=True))


@router.put("/zone", status_code=204, summary="The browser's time zone, for the moments in mails")
def zone(payload: ZoneIn, account: Account, db: DbSession) -> Response:
    row = db.get(AccountRow, account.id)
    assert row is not None
    notices.remember_zone(db, row, payload.zone)
    return Response(status_code=204)
