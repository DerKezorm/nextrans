"""The room left in the data folder, for a band when it is nearly full (TRANS-12); operator only. The card
"Speicher" itself (used, parts, free of total) comes from the shared module ``sicherung``."""

from __future__ import annotations

from fastapi import APIRouter

from ..config import get_settings
from ..deps import OperatorAccount
from ..services import storage

router = APIRouter(prefix="/api/server/space", tags=["storage"])


@router.get("", summary="How much room is left in the data folder, and whether it is nearly full or full")
def room(_operator: OperatorAccount) -> dict[str, int | bool]:
    found = storage.space(get_settings().data_dir)
    return {"free": found.free, "nearly_full": found.nearly_full, "full": found.full,
            "nearly_full_below": storage.NEARLY_FULL_BYTES}
