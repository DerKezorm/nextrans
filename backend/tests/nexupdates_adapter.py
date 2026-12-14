"""nexupdates contract tests: nextrans's adapter (copied once from the module's template, now nextrans's file).

The contract tests in ``backend/tests/nexupdates/`` run the module inside nextrans: its start (``services/updates.py``
configures the module with the switch ``update_check`` in the settings table), its checks of accounts and operators,
the routes under ``/api/about`` and the setup route ``POST /api/setup`` with its box "Nach neuen Versionen sehen". The
database is the one of the test session (``tests/conftest.py`` empties it before every test). The accounts come only
when a test asks for a client, so the setup still finds an empty installation.

nextrans has no bell (U19, ``has_bell = False``): nothing looks in the background and no operator is told; the
contract checks that, and that the first visit of an operator on "Über nextrans" asks once. Its bell is a paired
device of an operator (module geraete since nextrans-ios, ``has_devices``, updates 0.1.3, U24): while one wants new
versions, the background looks at most once a day and tells it once per version; the relay is a recorder
(``geraete.Hooks.send``).
"""

from __future__ import annotations

import json
from typing import Any

from updates_contract import StandardAdapter

ROLES = {"operator": "olli", "member": "mika"}


class Adapter(StandardAdapter):
    package = "app.vendor.nexupdates"
    prefix = "/api/about"
    also: tuple[str, ...] = ()
    has_bell = False
    has_devices = True

    def start(self) -> None:
        from fastapi.testclient import TestClient

        from app.main import app
        from app.services.geraete import Hooks
        from tests.conftest import TAB

        self._accounts: dict[str, Any] = {}
        self._clients: dict[str, Any] = {}
        self.relayed: list[dict[str, Any]] = []
        self.phone: tuple[Any, str] | None = None
        Hooks.send = lambda _url, body: self.relayed.append(body) or 200
        self._main = TestClient(app, base_url="http://testserver", headers=TAB)
        self._main.__enter__()

    def stop(self) -> None:
        from app.services import updates
        from app.services.geraete import Hooks

        Hooks.send = None
        for client in self._clients.values():
            client.close()
        self._main.__exit__(None, None, None)
        # The contract pointed the module at its stand-in; the next test gets nextrans's own configuration again.
        updates.configure()

    def restart(self) -> None:
        """The next start on the same data: nextrans configures the module as at every start."""
        from app.services import updates

        updates.configure()

    def client(self, role: str) -> Any:
        from app.models import MEMBER, OPERATOR
        from tests.conftest import new_client

        if role not in self._clients:
            if role == "anonymous":
                self._clients[role] = new_client(None)
            else:
                if role not in self._accounts:
                    from tests.conftest import make_account

                    self._accounts[role] = make_account(ROLES[role], OPERATOR if role == "operator" else MEMBER)
                self._clients[role] = new_client(self._accounts[role])
        return self._clients[role]

    def stored_switch(self) -> Any:
        from app.db import SessionLocal
        from app.models import Setting

        with SessionLocal() as db:
            row = db.get(Setting, "update_check")
            return None if row is None else row.value

    def store_legacy_switch(self, on: bool) -> None:
        """As nextrans wrote it before the module: a boolean under ``update_check`` (the settings page, the about
        page)."""
        from app.db import SessionLocal
        from app.services import settings_service

        with SessionLocal() as db:
            settings_service.save(db, {"update_check": on})

    def setup(self, on: bool) -> None:
        from tests.conftest import SETUP_CODE

        answer = self._main.post("/api/setup", json={
            "display_name": "Setup", "password": "correct horse battery staple", "code": SETUP_CODE,
            "update_check": on,
        })
        assert answer.status_code == 200, answer.text

    def want_on_device(self, on: bool) -> None:
        """The operator's iPhone, paired once and signed up for ``update``; the kind switched on or off."""
        from app.db import SessionLocal
        from app.models import OPERATOR
        from app.services import geraete
        from app.vendor import nexgeraete
        from app.vendor.nexgeraete import seal
        from tests.conftest import make_account

        if "operator" not in self._accounts:
            self._accounts["operator"] = make_account(ROLES["operator"], OPERATOR)
        with SessionLocal() as db:
            store = geraete.GeraeteStore(db)
            if self.phone is None:
                holder = store.holder(self._accounts["operator"].id)
                assert holder is not None
                device, _key = nexgeraete.devices.add(store, geraete.CONFIG, holder, name="Olli's iPhone", kind="ios",
                                                      via=nexgeraete.VIA_QR, now=geraete.clock())
                private, public = seal.key_pair()
                store.set_push(device.id, nexgeraete.PushState("olli-phone", public, ("update",)))
                self.phone = (device.id, private)
            store.set_kinds(self.phone[0], {"update": on})
            store.commit()

    def devices_told(self) -> list[str]:
        """The versions the relay carried to the operator's iPhone, unsealed with its key."""
        from app.services.geraete import CONFIG
        from app.vendor.nexgeraete import seal

        if self.phone is None:
            return []
        told = []
        for body in self.relayed:
            message = json.loads(seal.unseal(body["enc"], self.phone[1], CONFIG.push_info))
            if message.get("type") == "update":
                told.append("v" + str(message["version"]))
        return told
