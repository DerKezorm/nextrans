"""nexsicherung contract tests: nextrans' adapter (copied once from the module's template, now nextrans' file).

The contract tests in ``backend/tests/nexsicherung/`` run the module against nextrans' real hooks
(``app/services/backup_hooks.py``), its routes (``/api/server/storage``) and its data. The database and data folder are
the ones of the test session (``tests/conftest.py`` empties the database and the backups before every test). nextrans
was born with the module: it has no old backup routes.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sicherung_contract import StandardAdapter


class Adapter(StandardAdapter):
    package = "app.vendor.nexsicherung"
    prefix = "/api/server/storage"
    legacy_prefix = ""
    legacy_header = ""

    def description(self) -> dict[str, Any]:
        """nextrans publishes its description only with ``NEXTRANS_API_DOCS``: its own, never one only for the tests."""
        from app.main import app

        return app.openapi()

    def start(self) -> None:
        from fastapi.testclient import TestClient

        from app.main import app
        from app.models import MEMBER, OPERATOR
        from tests.conftest import TAB, make_account

        self._password = secrets.token_urlsafe(12)
        self._operator = make_account("olli", OPERATOR, password=self._password)
        self._member = make_account("mika", MEMBER, password=secrets.token_urlsafe(12))
        self._clients: list[Any] = []
        self._main = TestClient(app, base_url="http://testserver", headers=TAB)
        self._main.__enter__()

    def stop(self) -> None:
        for client in self._clients:
            client.close()
        self._main.__exit__(None, None, None)

    @property
    def password(self) -> str:
        return self._password

    def _client(self, account: Any) -> Any:
        from tests.conftest import new_client

        client = new_client(account)
        self._clients.append(client)
        return client

    def operator(self) -> Any:
        return self._client(self._operator)

    def member(self) -> Any:
        return self._client(self._member)

    def restart(self) -> None:
        """The next start: the database closed, the staged restore swapped in, the database opened and checked."""
        from app.db import engine, init_db
        from app.services import backups

        engine.dispose()
        backups.configure()
        backups.tidy_at_start()
        backups.apply_pending()
        init_db()

    def add_content(self, label: str) -> None:
        """An account named after ``label`` (the frame of nextrans holds accounts and settings; the news come later)."""
        from app.db import SessionLocal
        from app.models import MEMBER, Account

        with SessionLocal() as db:
            db.add(Account(name="u" + secrets.token_hex(6), display_name=label, email="", role=MEMBER,
                           password_hash=""))
            db.commit()

    def content(self) -> Any:
        from app.db import SessionLocal
        from app.models import Account

        with SessionLocal() as db:
            return sorted(account.display_name for account in db.query(Account))

    def legacy_archive(self) -> tuple[Path, Any]:
        """A backup of an older nextrans (version 0.0.1): the same members and manifest, an older version."""
        self.add_content("from the old version")
        held = self.content()
        from app.services import backup_hooks, backups

        folder = backups.folder()
        folder.mkdir(parents=True, exist_ok=True)
        moment = datetime(2026, 10, 1, 3, 0, 0, tzinfo=UTC)
        target = folder / f"nextrans-{moment.strftime('%Y-%m-%d-%H%M%S')}.zip"
        backup_hooks.write_archive(target, {"version": "0.0.1", "created": moment.isoformat(timespec="seconds"),
                                            "kind": "scheduled", "note": ""})
        return target, held

    def settings_schedule(self) -> tuple[str, int]:
        found = self.operator().get("/api/settings").json()
        return found["backup_schedule"], found["backup_keep"]
