"""What an account wants to hear by mail (Settings › My account › Notices, TRANS-6 AC-9, TRANS-8, TRANS-9, TRANS-11, the
module teilen) and the time zone its mails write moments in (TRANS-6 EC-5). Both live in the account's own
``preferences``: only what it chose, the rest from the start.

The switches are one per account, never per drawer. TRANS-6 reads ``expiring``; the others are kept here for the
features that send those mails.
"""

from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..models import Account

#: The switches in the order of the page, and how each starts: new files in shared drawers (TRANS-8), a drawer runs
#: out tomorrow (TRANS-6), somebody picked something up (TRANS-9, off from the start), something is in the mailbox
#: (TRANS-11), somebody shares a drawer with you (the module teilen).
DEFAULTS: dict[str, bool] = {
    "new_files": True,
    "expiring": True,
    "picked_up": False,
    "mailbox": True,
    "shared": True,
}

#: The longest name of a time zone (``America/Argentina/ComodRivadavia`` has 32).
ZONE_MAX = 64


def _preferences(account: Account) -> dict[str, Any]:
    found = account.preferences
    return dict(found) if isinstance(found, dict) else {}


def of(account: Account) -> dict[str, bool]:
    chosen = _preferences(account).get("notices")
    chosen = chosen if isinstance(chosen, dict) else {}
    return {key: bool(chosen[key]) if isinstance(chosen.get(key), bool) else start for key, start in DEFAULTS.items()}


def wants(account: Account | None, key: str) -> bool:
    return account is not None and of(account).get(key, False)


def change(db: Session, account: Account, changes: dict[str, bool]) -> dict[str, bool]:
    """Only the switches given; whoever saves last wins."""
    values = of(account)
    values.update({key: value for key, value in changes.items() if key in DEFAULTS})
    preferences = _preferences(account)
    preferences["notices"] = values
    account.preferences = preferences
    flag_modified(account, "preferences")
    db.commit()
    return values


def zone_name(account: Account | None) -> str:
    """The zone the account's browser last named, or "" (the server's then)."""
    if account is None:
        return ""
    found = _preferences(account).get("zone")
    return found if isinstance(found, str) else ""


def remember_zone(db: Session, account: Account, name: str) -> bool:
    """The browser's zone (``Intl…timeZone``), when it is a real one and another than before; False otherwise."""
    text = name.strip()
    if not text or len(text) > ZONE_MAX or text == zone_name(account):
        return False
    try:
        ZoneInfo(text)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    preferences = _preferences(account)
    preferences["zone"] = text
    account.preferences = preferences
    flag_modified(account, "preferences")
    db.commit()
    return True
