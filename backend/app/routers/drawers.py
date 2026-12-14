"""Drawers (TRANS-2) and what lies in them (TRANS-3 "Neuer Ordner", TRANS-4): list, make, change, delete; folders,
renaming, moving and deleting entries. Files come in through ``routers/uploads.py`` and go out through
``routers/downloads.py``."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ..deps import Account, DbSession
from ..errors import error
from ..models import Account as AccountRow
from ..models_drawers import EDIT, OWNER
from ..services import content, drawers, entries, expiry, idempotency, news, pickups, views

logger = logging.getLogger("nextrans.drawers")
router = APIRouter(prefix="/api/drawers", tags=["drawers"])


class DrawerIn(BaseModel):
    name: str = Field(default="", max_length=1000)
    #: The moment a drawer that runs out does; or ``content_days`` for one that stays (TRANS-14 AC-2).
    expires_at: datetime | None = None
    #: Whole days after which each file goes; checked by the service, so "7" or 7.5 are refused (EC-18).
    content_days: Any = None
    color: str = Field(default="", max_length=16)
    icon: str = Field(default="", max_length=48)
    #: The same key for a second click or a form sent again: the same drawer, never a second one (EC-12).
    key: str = Field(default="", max_length=64)


class DrawerChange(BaseModel):
    name: str | None = Field(default=None, max_length=1000)
    color: str | None = Field(default=None, max_length=16)
    icon: str | None = Field(default=None, max_length=48)


class FolderIn(BaseModel):
    parent_id: int | None = None
    name: str = Field(default="", max_length=1000)


class NameIn(BaseModel):
    name: str = Field(default="", max_length=1000)


class IdsIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=100000)


class MoveIn(IdsIn):
    target_id: int | None = None


def _one(db: DbSession, drawer: drawers.Drawer, level: str, account_id: int) -> dict[str, Any]:
    return views.one(db, drawer, level, account_id)


@router.get("", summary="The own drawers and those shared with me, soonest to run out first")
def listing(account: Account, db: DbSession) -> dict[str, Any]:
    found = drawers.listing(db, account.id)
    # New files per drawer (TRANS-8 AC-1); the sidebar shows the number for shared drawers only.
    counts = news.counts(db, account.id)
    for row in found["own"] + found["shared"]:
        row["new"] = counts.get(row["id"], 0)
    # The own room taken, beside ``limits.room``: what the app checks before it puts a file into an own drawer.
    found["room_used"] = drawers.room_used(db, account.id)
    return found


@router.post("/{drawer_id}/seen", status_code=204, summary="Mark every new file of a drawer as seen")
def all_seen(drawer_id: int, account: Account, db: DbSession) -> Response:
    drawers.reach(db, drawer_id, account.id)
    news.all_seen(db, account.id, drawer_id)
    return Response(status_code=204)


@router.post("", status_code=201, summary="Make a drawer")
def create(payload: DrawerIn, request: Request, account: Account, db: DbSession) -> dict[str, Any]:
    """With ``Idempotency-Key`` (the app, SRV-10) the same key gives the same drawer again for seven days, never a
    second one; once that drawer is gone, ``not_found``."""
    key = idempotency.key_of(request)
    asked = idempotency.fingerprint(idempotency.DRAWER, payload.model_dump(mode="json", exclude={"key"}))
    with idempotency.held(account.id, key):
        known = idempotency.found(db, account.id, key, idempotency.DRAWER, asked)
        if known is not None:
            drawer, level = drawers.reach(db, int(known.target), account.id, OWNER)
            return _one(db, drawer, level, account.id)
        owner = db.get(AccountRow, account.id)
        assert owner is not None
        drawer = drawers.create(db, owner, name=payload.name, expires_at=payload.expires_at, color=payload.color,
                                icon=payload.icon, key=payload.key, content_days=payload.content_days)
        idempotency.remember(db, account.id, key, idempotency.DRAWER, asked, str(drawer.id))
        return _one(db, drawer, OWNER, account.id)


class ExtendIn(BaseModel):
    #: The new moment, as the dialog "Verlängern" named it; from now on, to the minute.
    expires_at: datetime


@router.get("/{drawer_id}", summary="A drawer with everything in it")
def one(drawer_id: int, account: Account, db: DbSession) -> dict[str, Any]:
    try:
        drawer, level = drawers.reach(db, drawer_id, account.id)
    except HTTPException as exc:
        # A drawer of mine, or shared with me, that ran out: the page "abgelaufen" says what was in it (TRANS-6 AC-7).
        found = expiry.expired_for(db, drawer_id, account.id) if exc.status_code == 404 else None
        if found is None:
            raise
        raise error("drawer_expired", "The drawer has expired.", 410, expired=found) from exc
    return _one(db, drawer, level, account.id)


@router.post("/{drawer_id}/extend", summary="Extend a drawer: a new expiry from now on (owner only)")
def extend(drawer_id: int, payload: ExtendIn, account: Account, db: DbSession) -> dict[str, Any]:
    drawer, level = drawers.reach(db, drawer_id, account.id, OWNER)
    expiry.extend(db, drawer, payload.expires_at)
    return _one(db, drawer, level, account.id)


class ExpiryIn(BaseModel):
    """The dialog "Ablauf" (TRANS-14 AC-9): ``expires_at`` for a drawer that runs out then, or ``content_days`` for one
    that stays; ``confirm`` the number of files the owner agreed to see go at once (AC-13)."""

    expires_at: datetime | None = None
    content_days: Any = None
    confirm: Any = None


@router.post("/{drawer_id}/expiry", summary="How a drawer runs out: as a whole, or its contents (owner only)")
def set_expiry(drawer_id: int, payload: ExpiryIn, account: Account, db: DbSession) -> dict[str, Any]:
    drawer, level = drawers.reach(db, drawer_id, account.id, OWNER)
    content.set_expiry(db, drawer, expires_at=payload.expires_at, content_days=payload.content_days,
                       confirm=payload.confirm)
    return _one(db, drawer, level, account.id)


@router.patch("/{drawer_id}", summary="Rename a drawer or change its colour and symbol (owner only)")
def change(drawer_id: int, payload: DrawerChange, account: Account, db: DbSession) -> dict[str, Any]:
    drawer, level = drawers.reach(db, drawer_id, account.id, OWNER)
    drawers.change(db, drawer, payload.model_dump(exclude_none=True))
    return _one(db, drawer, level, account.id)


@router.delete("/{drawer_id}", status_code=204, summary="Delete a drawer and everything in it, for good (owner only)")
def remove(drawer_id: int, account: Account, db: DbSession) -> Response:
    drawers.reach(db, drawer_id, account.id, OWNER)
    drawers.remove(db, drawer_id)
    logger.info("Drawer deleted id=%s by=%s", drawer_id, account.name)
    return Response(status_code=204)


@router.get("/{drawer_id}/entries/{entry_id}/pickups", summary="Who picked up a file or folder, and when")
def who_picked_up(drawer_id: int, entry_id: int, account: Account, db: DbSession) -> dict[str, Any]:
    """"Wer hat abgeholt …" (TRANS-9 AC-1): for the owner and "Bearbeiten"; "Lesen" is refused (AC-7)."""
    drawers.reach(db, drawer_id, account.id, EDIT)
    return {"pickups": pickups.listing(db, entries.entry_of(db, drawer_id, entry_id))}


@router.post("/{drawer_id}/folders", status_code=201, summary="A new folder (Neuer Ordner, or a folder put in)")
def new_folder(drawer_id: int, payload: FolderIn, request: Request, account: Account, db: DbSession) -> dict[str, Any]:
    """With ``Idempotency-Key`` (SRV-10) the same key gives the same folder again, never "Fotos (2)"."""
    drawers.reach(db, drawer_id, account.id, EDIT)
    key = idempotency.key_of(request)
    asked = idempotency.fingerprint(idempotency.FOLDER, {"drawer": drawer_id, **payload.model_dump(mode="json")})
    with idempotency.held(account.id, key):
        known = idempotency.found(db, account.id, key, idempotency.FOLDER, asked)
        if known is not None:
            existing = entries.folder_of(db, drawer_id, int(known.target))
            assert existing is not None
            return {"id": existing.id, "name": existing.name, "parent_id": existing.parent_id}
        folder = entries.new_folder(db, drawer_id, payload.parent_id, payload.name, account)
        idempotency.remember(db, account.id, key, idempotency.FOLDER, asked, str(folder.id))
        return {"id": folder.id, "name": folder.name, "parent_id": folder.parent_id}


@router.patch("/{drawer_id}/entries/{entry_id}", summary="Rename a file or folder")
def rename(drawer_id: int, entry_id: int, payload: NameIn, account: Account, db: DbSession) -> dict[str, Any]:
    drawers.reach(db, drawer_id, account.id, EDIT)
    row = entries.rename(db, entries.entry_of(db, drawer_id, entry_id), payload.name)
    return {"id": row.id, "name": row.name}


@router.post("/{drawer_id}/entries/move", summary="Move files and folders into another folder of the drawer")
def move(drawer_id: int, payload: MoveIn, account: Account, db: DbSession) -> dict[str, int]:
    drawers.reach(db, drawer_id, account.id, EDIT)
    return {"moved": entries.move(db, drawer_id, payload.ids, payload.target_id)}


@router.post("/{drawer_id}/entries/delete", summary="Delete files and folders, for good")
def delete_entries(drawer_id: int, payload: IdsIn, account: Account, db: DbSession) -> dict[str, int]:
    drawers.reach(db, drawer_id, account.id, EDIT)
    # Deleted already (a second click, another window): nothing left to do.
    known = {row.id for row in entries.all_of(db, drawer_id)}
    ids = [entry_id for entry_id in payload.ids if entry_id in known]
    return {"deleted": entries.remove(db, drawer_id, ids) if ids else 0}
