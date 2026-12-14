"""Server › Mail (plan "Einstellungen", Mail; post 1.1.0): the routes of the shared post module for the card "Mail":
the mail server (``GET``, ``PUT``; the password is never read back), the test mail with nextrans's logo in the page's
language (``POST /test``). The ways of before (``/api/settings`` with ``smtp_*``, ``/api/settings/mail-test``) stay."""

from __future__ import annotations

from ..deps import DbSession, require_operator
from ..errors import error
from ..services.post_store import PostStore
from ..vendor.nexpost import api


def _store(db: DbSession) -> PostStore:
    return PostStore(db)


router = api.router(operator=require_operator, store=_store, prefix="/api/server/mail", error=error, tags=["settings"])
