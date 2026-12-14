"""nexteilen contract tests: nextrans's adapter (copied once from the module's template, now nextrans's file).

The contract tests in ``backend/tests/nexteilen/`` run the module inside nextrans: its configuration
(``services/sharing.py``), its routes under ``/api/sharing`` (nextrans has no iPhone app yet, so no app ways), a drawer
as the thing (``read``/``edit``), and the lists of the sidebar (``GET /api/drawers``: own and "Mit mir geteilt") as what
a person sees. The link for guests comes with TRANS-10: until then no thing offers one. The database is the one of the
test session.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from teilen_contract import StandardAdapter

ROLES = ("owner", "friend", "other")
TAB = {"X-Nextrans-Client": "tab-teilen00"}
_names = itertools.count()


class Adapter(StandardAdapter):
    package = "app.vendor.nexteilen"
    post_package = "app.vendor.nexpost"
    prefix = "/api/sharing"
    app_prefix: str | None = None
    hello: str | None = None
    has_owner = True
    words_places: tuple[str, ...] = ("frontend/src",)
    old_words_kept: tuple[tuple[str, str, str], ...] = ()

    def start(self) -> None:
        from app.db import SessionLocal
        from app.models import MEMBER, OPERATOR, Account
        from app.security import hash_password
        from app.services import sharing

        sharing.configure()
        self.ids: dict[str, int] = {}
        self.clients: list[Any] = []
        run = next(_names)
        with SessionLocal() as db:
            for role in ROLES:
                row = Account(name=f"teilen{run}{role}", display_name=f"{role.capitalize()} {run}",
                              email=f"{role}{run}@example.com", role=OPERATOR if role == "owner" else MEMBER,
                              password_hash=hash_password("correct horse battery"))
                db.add(row)
                db.commit()
                self.ids[role] = row.id

    def stop(self) -> None:
        for found in self.clients:
            found.close()

    def client(self, role: str) -> Any:
        from fastapi.testclient import TestClient

        from app.db import SessionLocal
        from app.main import app
        from app.models import Account
        from app.security import SESSION_COOKIE, start_session

        made = TestClient(app, base_url="https://trans.example.com", headers=TAB)
        if role in self.ids:
            with SessionLocal() as db:
                row = db.get(Account, self.ids[role])
                assert row is not None
                made.cookies.set(SESSION_COOKIE, start_session(db, row, "127.0.0.1", "contract"))
        self.clients.append(made)
        return made

    def device(self, role: str) -> Any:
        raise NotImplementedError("nextrans has no app ways yet")

    def account_id(self, role: str) -> Any:
        return self.ids[role]

    def address(self, role: str) -> str:
        from app.db import SessionLocal
        from app.models import Account

        with SessionLocal() as db:
            row = db.get(Account, self.ids[role])
            assert row is not None
            return row.email

    def thing(self) -> tuple[str, Any]:
        moment = (datetime.now(UTC) + timedelta(days=7)).isoformat()
        made = self.client("owner").post("/api/drawers", json={"name": f"Urlaub {next(_names)}",
                                                                "expires_at": moment})
        assert made.status_code == 201, made.text
        return "drawer", made.json()["id"]

    def sees(self, role: str, kind: str, thing_id: Any) -> bool:
        listed = self.client(role).get("/api/drawers")
        assert listed.status_code == 200, listed.text
        body = listed.json()
        return any(row["id"] == thing_id for row in body["own"] + body["shared"])

    def guest_opens(self, url: str) -> bool:
        raise NotImplementedError("the link for guests comes with TRANS-10")

    def allow_guest_links(self, allowed: bool) -> None:
        from app.db import SessionLocal
        from app.services import settings_service

        with SessionLocal() as db:
            settings_service.save(db, {"guest_links": allowed})

    def switch_share_mail(self, role: str, on: bool) -> None:
        response = self.client(role).put("/api/me/notices", json={"shared": on})
        assert response.status_code == 200, response.text
        assert response.json()["shared"] is on

    def block(self, role: str) -> None:
        from app.db import SessionLocal
        from app.models import Account, utcnow

        with SessionLocal() as db:
            row = db.get(Account, self.ids[role])
            assert row is not None
            row.blocked_at = utcnow()
            db.commit()

    @contextmanager
    def store(self) -> Iterator[Any]:
        from app.db import SessionLocal
        from app.services.sharing import TeilenStore

        with SessionLocal() as db:
            yield TeilenStore(db, base="https://trans.example.com")
