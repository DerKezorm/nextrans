"""nexwasneu contract tests: nextrans's adapter (copied once from the module's template, now nextrans's file).

The contract tests in ``backend/tests/nexwasneu/`` run the module inside nextrans: its start (``main.py`` configures it
with the texts in ``app/whatsnew/``), the routes under ``/api/whats-new`` (``routers/whats_new.py``), the route of
before ``POST /api/me/whats-new/seen`` (``routers/auth.py``) and the field ``whats_new_seen`` in ``/api/auth/me``. The
database is the one of the test session (``tests/conftest.py`` empties it before every test); the accounts come only
when a test asks for a client. A new account is made the way setup and invitations make it (``KontenStore``).
"""

from __future__ import annotations

import itertools
from typing import Any

from wasneu_contract import StandardAdapter

ROLES = {"operator": "olli", "member": "mika"}
_names = itertools.count()


class Adapter(StandardAdapter):
    package = "app.vendor.nexwasneu"
    root_package = "app"
    prefix = "/api/whats-new"
    old_seen: tuple[str, ...] = ("/api/me/whats-new/seen",)
    me = "/api/auth/me"
    me_field = "whats_new_seen"

    def start(self) -> None:
        self._accounts: dict[str, Any] = {}
        self._clients: dict[str, Any] = {}

    def stop(self) -> None:
        for client in self._clients.values():
            client.close()

    def _account(self, role: str) -> Any:
        from app.models import MEMBER, OPERATOR
        from tests.conftest import make_account

        if role not in self._accounts:
            self._accounts[role] = make_account(ROLES[role], OPERATOR if role == "operator" else MEMBER)
        return self._accounts[role]

    def client(self, role: str) -> Any:
        from tests.conftest import new_client

        if role not in self._clients:
            self._clients[role] = new_client(None if role == "anonymous" else self._account(role))
        return self._clients[role]

    def stored_seen(self, role: str) -> str:
        from app.db import SessionLocal
        from app.models import Account

        with SessionLocal() as db:
            row = db.get(Account, self._account(role).id)
            assert row is not None
            return row.whats_new_seen or ""

    def set_seen(self, role: str, version: str) -> None:
        from app.db import SessionLocal
        from app.models import Account

        with SessionLocal() as db:
            row = db.get(Account, self._account(role).id)
            assert row is not None
            row.whats_new_seen = version
            db.commit()

    def new_account_seen(self) -> str:
        from app.db import SessionLocal
        from app.models import Account
        from app.services.konten_store import KontenStore
        from app.vendor.nexkonten.model import NewAccount

        name = f"neu{next(_names)}"
        with SessionLocal() as db:
            store = KontenStore(db)
            account_id = store.add_account(NewAccount(username=name, display_name=name.capitalize(),
                                                      email=f"{name}@example.com", email_confirmed=True,
                                                      password="correct horse battery"))
            db.commit()
            row = db.get(Account, int(account_id))
            assert row is not None
            return row.whats_new_seen or ""
