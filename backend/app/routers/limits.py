"""Server › Storage and backups, nextrans's own cards (TRANS-12): the limits, links for guests on or off, the address
for guests with "Prüfen", and the disk of the server with its band when nearly full. Operator only (EC-7).

``GET /api/guest-check/<word>`` is the other end of "Prüfen": it answers only the word this server just asked with.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from ..deps import DbSession, OperatorAccount
from ..errors import error
from ..services import server_limits, settings_service

logger = logging.getLogger("nextrans.limits")
router = APIRouter(tags=["limits"])


class LimitsIn(BaseModel):
    #: As typed (a text) or as a number, anything else refused by ``server_limits.clean_limit``.
    largest_file_gb: Any = None
    room_per_account_gb: Any = None
    mailbox_suggest_gb: Any = None
    longest_days: Any = None
    guest_links: bool | None = None
    guest_url: str | None = Field(default=None, max_length=300)


class CheckIn(BaseModel):
    #: The address as it stands in the field (it may not be saved yet); left out: the saved one.
    url: str | None = Field(default=None, max_length=300)


def _view(db: DbSession) -> dict[str, Any]:
    values = settings_service.get_all(db)
    found = values.get("guest_check")
    return {
        "largest_file_gb": values["largest_file_gb"],
        "room_per_account_gb": values["room_per_account_gb"],
        "mailbox_suggest_gb": values["mailbox_suggest_gb"],
        "longest_days": values["longest_days"],
        "guest_links": bool(values["guest_links"]),
        "guest_url": values["guest_url"] or "",
        "guest_check": found if isinstance(found, dict) else None,
        "disk": server_limits.disk_view(server_limits.disk()),
    }


@router.get("/api/server/limits", summary="Limits, links for guests, the address for guests, the disk (operator)")
def read(_operator: OperatorAccount, db: DbSession) -> dict[str, Any]:
    return _view(db)


@router.put("/api/server/limits", summary="Save the limits and the address for guests (operator)")
def save(payload: LimitsIn, operator: OperatorAccount, db: DbSession) -> dict[str, Any]:
    given = payload.model_dump(exclude_unset=True)
    changes: dict[str, Any] = {}
    # Every field first: nothing is saved while one of them is wrong (EC-6).
    for field in server_limits.FIELDS:
        if field in given:
            changes[field] = server_limits.clean_limit(field, given[field])
    if "guest_url" in given:
        changes["guest_url"] = server_limits.clean_guest_url(given["guest_url"])
    if given.get("guest_links") is not None:
        changes["guest_links"] = bool(given["guest_links"])
    settings_service.save(db, changes)
    logger.info("Limits changed keys=%s by=%s", ",".join(sorted(changes)), operator.name)
    return _view(db)


@router.post("/api/server/limits/check", summary="Is the address for guests reachable from outside? (operator)")
def check(payload: CheckIn, _operator: OperatorAccount, db: DbSession) -> dict[str, Any]:
    url = server_limits.clean_guest_url(payload.url if payload.url is not None else
                                        settings_service.get(db, "guest_url"))
    if not url:
        raise error("guest_url_empty", "Enter an address for guests first.", 422)
    return server_limits.check(db, url)


@router.get("/api/guest-check/{word}", include_in_schema=False)
def answer_check(word: str) -> PlainTextResponse:
    if len(word) > 64 or not server_limits.knows(word):
        raise error("not_found", "Not found.", 404)
    return PlainTextResponse("nextrans", headers={"Cache-Control": "no-store"})
