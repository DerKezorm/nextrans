"""Version and license (open to anybody), and whether a newer nextrans is out: the routes of the shared module
``vendor/nexupdates`` (updates 0.1.1) under ``/api/about``, as before.

An operator sees the state, switches the daily check and asks now; a member gets the same answer form as before with
every field empty and ``hidden`` (U15, U21) and never makes a question go out. The routes keep nextrans's names in the
description of the interface (E53): the operationIds are the same functions on the same paths, the summaries are
nextrans's own.
"""

from __future__ import annotations

from typing import Any

from ..deps import Account, OperatorAccount
from ..models import OPERATOR
from ..services import updates  # noqa: F401  (configures the module before the first request)
from ..vendor.nexupdates import api


def _account(account: Account) -> Any:
    return account


def _operator(account: OperatorAccount) -> Any:
    return account


def _is_operator(account: Any) -> bool:
    return getattr(account, "role", None) == OPERATOR


#: nextrans's summaries from before the module (E53).
SUMMARIES = {
    "about": "About nextrans",
    "update_state": "Whether a newer nextrans is out (asked once a day)",
}

router = api.router(account=_account, operator=_operator, is_operator=_is_operator, prefix="/api/about",
                    summaries=SUMMARIES)
