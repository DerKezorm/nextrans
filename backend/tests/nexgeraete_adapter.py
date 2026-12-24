"""nexgeraete contract tests: nextrans's adapter (copied once from the module's template, now nextrans's file).

The contract tests in ``backend/tests/nexgeraete/`` run the module inside nextrans: its real app (``app.main``), its
browser sessions, its ``GeraeteStore`` over ``api_tokens``, ``app_pairings`` and ``app_codes``
(``app/services/geraete.py``), its own device route ``GET /api/app/1/me``. The module's app routes sit under
``/api/app/1``, its browser routes under ``/api`` (``routers/geraete.py``). Relay and clock go through
``geraete.Hooks``.

The database is the one of the test session (``tests/conftest.py`` empties it before every test).

Devices of before: none. The frame of nextrans had a table for device tokens (``api_tokens``) but never made a row; the
module took it over. The contract still asks for one form to write straight into the table: a row as the frame's
table holds it, with only name, hash of the whole key and when it came.
"""

from __future__ import annotations

import secrets
import time
from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from geraete_contract import LegacyDevice, Made, Relay, StandardAdapter

from tests.conftest import PASSWORD, make_account, new_client

#: The accounts of the contract: username, display name, role.
ROLES = {"owner": ("kim", "Kim Example", "member"), "other": ("mila", "Mila Example", "member"),
         "operator": ("olli", "Olli Example", "operator")}


class Adapter(StandardAdapter):
    package = "app.vendor.nexgeraete"
    app_prefix = "/api/app/1"
    browser_prefix = "/api"

    def start(self) -> None:
        from app.db import SessionLocal
        from app.models import Account
        from app.services.geraete import Hooks

        self.relay = Relay()
        Hooks.send = self.relay
        Hooks.offset = timedelta(0)
        self.paired: list[tuple[Any, str]] = []
        Hooks.listeners.append(self._heard)
        self.clients: dict[str, TestClient] = {}
        self.ids = {role: make_account(login, role_name).id for role, (login, _name, role_name) in ROLES.items()}
        with SessionLocal() as db:
            for role, (_login, name, _role) in ROLES.items():
                row = db.get(Account, self.ids[role])
                assert row is not None
                row.display_name = name
            db.commit()

    def _heard(self, holder: Any, device: Any) -> None:
        self.paired.append((holder.id, device.name))

    def stop(self) -> None:
        from app.services.geraete import Hooks

        for client in self.clients.values():
            client.close()
        Hooks.send = None
        Hooks.offset = timedelta(0)
        self.widgets().forget()
        self.widgets().clock = time.monotonic
        if self._heard in Hooks.listeners:
            Hooks.listeners.remove(self._heard)

    def restart(self) -> None:
        """Nothing about devices is kept in memory but the brake and which widgets wait; both start anew."""
        from app.vendor.nexkonten.brake import BRAKE

        for client in self.clients.values():
            client.close()
        self.clients = {}
        BRAKE.forget()
        self.widgets().forget()

    def widgets(self) -> Any:
        from app.services.widget_push import WIDGETS

        return WIDGETS

    def change_widgets(self, account: str = "owner") -> None:
        """Another drawer that runs out, made in the browser."""
        from tests.drawer_helpers import make_drawer

        make_drawer(self.client(account), "Something else")

    def config(self) -> Any:
        from app.services.geraete import CONFIG

        return CONFIG

    def client(self, role: str) -> TestClient:
        from app.db import SessionLocal
        from app.main import app
        from app.models import Account

        if role not in self.clients:
            if role == "anonymous":
                self.clients[role] = TestClient(app, base_url="http://testserver")
            else:
                with SessionLocal() as db:
                    row = db.get(Account, self.ids[role])
                    assert row is not None
                    db.expunge(row)
                self.clients[role] = new_client(row)
        return self.clients[role]

    def account_id(self, role: str) -> Any:
        return self.ids[role]

    def legacy_devices(self) -> list[LegacyDevice]:
        return [LegacyDevice("written straight into the table")]

    def make_legacy(self, spec: LegacyDevice, *, account: str = "owner") -> Made:
        """A row of ``api_tokens`` with only what the frame's table held: name, hash of the whole key, when."""
        from app.db import SessionLocal
        from app.models import TOKEN_DEVICE, ApiToken
        from app.services import geraete
        from app.vendor.nexgeraete import tokens

        token = geraete.KEY_PREFIX + secrets.token_urlsafe(32)
        with SessionLocal() as db:
            db.add(ApiToken(account_id=self.ids[account], kind=TOKEN_DEVICE, name=spec.label,
                            token_hash=tokens.digest(token), prefix=geraete.KEY_PREFIX,
                            created_at=geraete.clock() - timedelta(days=3)))
            db.commit()
        return Made(token)

    def probe(self, token: str | None, headers: dict[str, str] | None = None) -> Any:
        sent = dict(headers or {})
        if token is not None:
            sent["Authorization"] = f"Bearer {token}"
        return self.device_client().get(f"{self.app_prefix}/me", headers=sent)

    def database_text(self) -> bytes:
        from app.config import get_settings
        from app.db import engine

        engine.dispose()
        path = get_settings().database_path
        found = path.read_bytes()
        for suffix in ("-wal", "-shm"):
            extra = path.with_name(path.name + suffix)
            if extra.exists():
                found += extra.read_bytes()
        return found

    def _manage(self, action: str, account: str) -> None:
        from app.db import SessionLocal
        from app.services.konten_store import KontenStore
        from app.vendor.nexkonten import manage

        with SessionLocal() as db:
            getattr(manage, action)(KontenStore(db), self.ids[account], actor_id=self.ids["operator"],
                                    password=PASSWORD)
        # Blocking and deleting end the account's browser sessions: its browser signs in anew when asked next.
        old = self.clients.pop(account, None)
        if old is not None:
            old.close()

    def block(self, account: str = "owner") -> None:
        self._manage("block", account)

    def unblock(self, account: str = "owner") -> None:
        self._manage("unblock", account)

    def remove(self, account: str = "owner") -> None:
        self._manage("remove", account)

    def restore(self, account: str = "owner") -> None:
        self._manage("restore", account)

    def purge(self, account: str = "owner") -> None:
        """Deleted, and the 30 days have passed (``manage.purge_due`` through ``accounts.purge_deleted``)."""
        from app.db import SessionLocal
        from app.models import Account
        from app.services import accounts

        self.remove(account)
        with SessionLocal() as db:
            row = db.get(Account, self.ids[account])
            assert row is not None and row.deleted_at is not None
            row.deleted_at = row.deleted_at - timedelta(days=accounts.DELETE_GRACE_DAYS + 1)
            db.commit()
            accounts.purge_deleted(db)

    def owe_factor(self, account: str = "owner") -> None:
        """The operator asks a second factor of everybody; the others have an authenticator, ``account`` has none."""
        from app.db import SessionLocal
        from app.models import Account
        from app.services import settings_service, totp

        with SessionLocal() as db:
            for role, number in self.ids.items():
                row = db.get(Account, number)
                assert row is not None
                row.totp_secret_enc = "" if role == account else totp.seal_seed(totp.generate_seed())
            db.commit()
            settings_service.save(db, {"two_factor_required": True})

    def switch(self, name: str, on: bool) -> None:
        from app.db import SessionLocal
        from app.services import geraete, settings_service

        with SessionLocal() as db:
            settings_service.save(db, {geraete.SETTINGS[name]: on})

    def travel(self, delta: timedelta) -> None:
        from app.services.geraete import Hooks

        Hooks.offset += delta

    def tell(self, account: str, kind: str) -> None:
        """nextrans's own way (``device_push.tell``, SRV-3): each device in its language and zone, through the
        module's ``push.tell``."""
        from app.db import SessionLocal
        from app.services import device_push
        from app.vendor.nexgeraete import push

        with SessionLocal() as db:
            device_push.tell(db, self.ids[account], kind,
                             lambda _language, _zone: push.message(kind, "Mila Example", "changed something"))

    def announce(self, version: str) -> None:
        """The way of ``updates._on_devices`` (G56), with the version nextrans runs."""
        from app.services import updates

        updates._on_devices(version)

    def update_wanted(self) -> bool:
        """What ``updates.devices_want`` asks (``notices.update_wanted`` over nextrans's store)."""
        from app.services import updates

        return updates._devices_want()

    def running(self) -> str:
        from app import __version__

        return __version__

    def sweep(self) -> int:
        from app.services import geraete

        return geraete.sweep()

    def paired_mails(self) -> list[tuple[Any, str]]:
        return list(self.paired)
