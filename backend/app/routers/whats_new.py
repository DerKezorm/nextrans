"""What's new (the shared module ``vendor/nexwasneu``): the texts of each version for the signed-in account.

``GET /api/whats-new``, ``GET /api/whats-new/history`` and ``POST /api/whats-new/seen`` come from the module; here is
only the account as the module needs it. The route of before, ``POST /api/me/whats-new/seen`` (``routers/auth.py``),
stays and puts the running version away through the same ``viewer``. The texts lie in ``app/whatsnew/``.
"""

from __future__ import annotations

from ..deps import Account, DbSession
from ..models import OPERATOR
from ..models import Account as AccountRow
from ..vendor import nexwasneu
from ..vendor.nexwasneu import api


def viewer(account: Account, db: DbSession) -> nexwasneu.Viewer:
    """The signed-in account: the version it read, whether it runs the server, and its language."""

    def mark(version: str) -> None:
        row = db.get(AccountRow, account.id)
        if row is not None:
            row.whats_new_seen = version
            db.commit()

    return nexwasneu.Viewer(
        seen=account.whats_new_seen or "",
        operator=account.role == OPERATOR,
        mark=mark,
        language=account.language or account.browser_language or None,
    )


router = api.router(viewer=viewer)
