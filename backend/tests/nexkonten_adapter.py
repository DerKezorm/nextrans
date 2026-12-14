"""nexkonten contract tests: nextrans's adapter (copied once from the module's template, now nextrans's file).

The contract tests in ``backend/tests/nexkonten/`` run the module's flows against nextrans's real ``Store``
(``app.services.konten_store``) over nextrans's real tables, and sign in through nextrans's own route
``POST /api/auth/login`` with its field names (``name``, ``password``).

The database is the one of the test session (``tests/conftest.py`` empties it before every test and runs ``init_db``).
nextrans was born with the module: there is no older version whose database ``legacy()`` could load, the contract
tests about it are skipped with that reason.

⚠️ **What nextrans does not have is said, not faked:** nextrans's invitations are used by one person each
(``reusable_invites``), and a second factor is required only by the operator's switch for everybody
(``two_factor_required``, the contract's ``switch``), never of one account alone (``required_second_factor``): the
contract passes over those parts. An invitation that fixes a username is skipped with its reason.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from konten_contract import Legacy, StandardAdapter, png

HERE = Path(__file__).resolve().parent
NO_OLDER = "nextrans was born with the module: there is no older version"


class Adapter(StandardAdapter):
    package = "app.vendor.nexkonten"
    #: 10 wrong passwords, then 15 minutes (``security.MAX_FAILURES``, ``LOCK_MINUTES``).
    lock_after: int | None = 10
    #: What nextrans has (since 0.3.2 the contract passes over the rest instead of skipping it).
    blocking: bool = True
    #: konten 1.1.5: paired devices since the module geraete (the iPhone and iPad app, nextrans-ios SRV-1).
    paired_devices: bool = True
    required_second_factor: bool = False
    reusable_invites: bool = False

    def start(self) -> None:
        from app.security import brake
        from app.services import konten_store, totp

        konten_store.configure()
        konten_store.PICTURE_IN_THREAD = False
        brake.forget()
        totp.forget()

    def stop(self) -> None:
        from app.db import engine
        from app.services import konten_store

        konten_store.PICTURE_IN_THREAD = True
        engine.dispose()

    @contextmanager
    def store(self) -> Iterator[Any]:
        from app.db import SessionLocal
        from app.services.konten_store import KontenStore

        with SessionLocal() as db:
            yield KontenStore(db)

    def seed(
        self,
        username: str,
        *,
        display_name: str = "",
        email: str = "",
        email_confirmed: bool = True,
        email_proven: bool = False,
        email_source: str = "",
        password: str | None = None,
        operator: bool = False,
        blocked: bool = False,
        picture: bool = False,
        second_factor: str = "none",
    ) -> Any:
        from app.db import SessionLocal
        from app.models import MEMBER, OPERATOR, SIGN_IN_OIDC, SIGN_IN_PASSWORD, Account, utcnow
        from app.security import hash_password
        from app.services import totp

        with SessionLocal() as db:
            row = Account(
                name=username,
                display_name=display_name,
                email=email,
                email_confirmed=email_confirmed,
                email_proven=email_proven,
                email_source=email_source,
                role=OPERATOR if operator else MEMBER,
                sign_in=SIGN_IN_PASSWORD if password else SIGN_IN_OIDC,
                password_hash=hash_password(password) if password else "",
                blocked_at=utcnow() if blocked else None,
                avatar=png() if picture else None,
                avatar_at=utcnow() if picture else None,
                totp_secret_enc=totp.seal_seed(totp.generate_seed()) if second_factor == "active" else "",
            )
            db.add(row)
            db.commit()
            return row.id

    def _operator_id(self) -> int:
        from sqlalchemy import select

        from app.db import SessionLocal
        from app.models import OPERATOR, Account

        with SessionLocal() as db:
            found = db.scalar(select(Account.id).where(Account.role == OPERATOR).order_by(Account.id).limit(1))
        return found if found is not None else self.seed("first-operator", operator=True, password="x" * 16)

    def make_invite(
        self,
        *,
        email: str = "",
        display_name: str = "",
        username: str = "",
        expired: bool = False,
        reusable: bool = False,
    ) -> str:
        """As ``POST /api/invites`` makes it (``accounts.create_invite``)."""
        if username:
            pytest.skip("nextrans's invitations never fixed a username")
        from app.db import SessionLocal
        from app.models import Account, utcnow
        from app.services import accounts

        with SessionLocal() as db:
            by = db.get(Account, self._operator_id())
            assert by is not None
            invite, token = accounts.create_invite(db, by, days=7, email=email)
            invite.display_name = display_name
            if expired:
                invite.expires_at = utcnow() - timedelta(minutes=5)
            db.commit()
        return token

    def open_session(self, account_id: Any, kind: str = "browser") -> Any:
        """``browser`` a browser session, ``waiting`` a sign-in waiting for its code (``totp.start_pending``),
        ``device`` a paired device (module geraete), ``program`` none (nextrans has no API keys and no programs'
        passwords, TRANS-1), ``known_browser`` the mark in the device cookie."""
        from app.db import SessionLocal
        from app.models import Account
        from app.security import server_key, start_session
        from app.services import totp
        from app.services.konten_store import KontenStore
        from app.vendor.nexkonten import sessions

        with SessionLocal() as db:
            row = db.get(Account, account_id)
            assert row is not None
            if kind == "browser":
                return ("browser", start_session(db, row, "127.0.0.1", "contract"))
            if kind == "waiting":
                return ("waiting", totp.start_pending(row.id))
            if kind == "program":
                return None
            if kind == "device":
                return ("device", self.pair_device(row.id))
            if kind == "known_browser":
                store = KontenStore(db)
                mark = sessions.mark(server_key(), store.device_key(row.id))
                db.commit()
                return ("known", row.id, sessions.add_mark("", mark))
        raise ValueError(kind)

    def session_alive(self, handle: Any) -> bool:
        if handle is None:
            return False
        from app.db import SessionLocal
        from app.models import Account
        from app.security import server_key, session_account
        from app.services import totp
        from app.vendor.nexkonten import sessions

        with SessionLocal() as db:
            if handle[0] == "browser":
                return session_account(db, handle[1]) is not None
            if handle[0] == "waiting":
                return totp.get_pending(handle[1]) is not None
            if handle[0] == "device":
                return self.device_kept(handle[1])
            if handle[0] == "known":
                row = db.get(Account, handle[1])
                return bool(row and row.device_key) and sessions.is_known(handle[2], server_key(), row.device_key)
        raise ValueError(handle)

    def switch(self, name: str, on: bool) -> None:
        from app.db import SessionLocal
        from app.services import konten_store, settings_service

        key = {"factor_required": konten_store.SWITCH_FACTOR_REQUIRED, "passkeys_allowed": konten_store.SWITCH_PASSKEYS}
        with SessionLocal() as db:
            settings_service.save(db, {key[name]: on})

    def delete_account(self, account_id: Any) -> None:
        """nextrans deletes to a bin first (30 days), as the operator's list does."""
        from app.db import SessionLocal
        from app.models import Account
        from app.services import accounts

        with SessionLocal() as db:
            row = db.get(Account, account_id)
            assert row is not None
            accounts.delete_account(db, row)

    def raw_text(self) -> str:
        from sqlalchemy import text

        from app.db import engine

        parts: list[str] = []
        with engine.connect() as connection:
            for table in ("accounts", "invites", "password_resets", "email_changes", "former_names", "auth_sessions"):
                parts += [repr(tuple(row)) for row in connection.execute(text(f"SELECT * FROM {table}"))]  # noqa: S608
        return "\n".join(parts)

    def legacy(self) -> Legacy:
        pytest.skip(NO_OLDER)

    @contextmanager
    def oidc_store(self) -> Iterator[Any]:
        from app.db import SessionLocal
        from app.services.oidc_store import SqlStore

        with SessionLocal() as db:
            yield SqlStore(db)

    def provider_sign_in(self, subject: str) -> Any:
        pytest.skip(NO_OLDER)

    def sign_in(self, typed: str, password: str) -> Any:
        """Through ``POST /api/auth/login`` (field ``name``) up to the session or the code of the second factor. The
        brake is emptied first: it counts in memory and would answer 429 in a test that tries many."""
        from fastapi.testclient import TestClient

        from app.main import app
        from app.security import brake

        brake.forget()
        browser = TestClient(app, base_url="https://news.example.com", headers={"X-Nextrans-Client": "tab-contract"})
        answer = browser.post("/api/auth/login", json={"name": typed, "password": password})
        if answer.status_code != 200:
            return None
        package = __import__(self.package, fromlist=["login"])
        with self.store() as store:
            account = package.login.resolve_login(store, typed)
        return account.id if account is not None else None

    def sign_in_from(self, typed: str, password: str, sender: str) -> tuple[int, Any]:
        """Since konten 0.3.10: the same sign-in through ``POST /api/auth/login`` from the address ``sender`` (the
        app's brake counts it), as ``(status, account id)``."""
        from fastapi.testclient import TestClient

        from app.main import app

        browser = TestClient(app, base_url="https://news.example.com", client=(sender, 50000),
                             headers={"X-Nextrans-Client": "tab-contract"})
        answer = browser.post("/api/auth/login", json={"name": typed, "password": password})
        if answer.status_code != 200:
            return answer.status_code, None
        package = __import__(self.package, fromlist=["login"])
        with self.store() as store:
            account = package.login.resolve_login(store, typed)
        return 200, account.id if account is not None else None

    # --- konten 1.2.0 ------------------------------------------------------------------------------------------------

    def sign_in_speaking(self, typed: str, password: str, accept_language: str) -> Any:
        """Through ``POST /api/auth/login`` from a browser that sends this ``Accept-Language`` (``auth.sign_in`` hands
        it to ``profiles.note_browser_language``)."""
        from fastapi.testclient import TestClient

        from app.main import app
        from app.security import brake

        brake.forget()
        browser = TestClient(app, base_url="https://news.example.com",
                             headers={"X-Nextrans-Client": "tab-contract", "Accept-Language": accept_language})
        answer = browser.post("/api/auth/login", json={"name": typed, "password": password})
        if answer.status_code != 200:
            return None
        package = __import__(self.package, fromlist=["login"])
        with self.store() as store:
            account = package.login.resolve_login(store, typed)
        return account.id if account is not None else None

    def accept_invite_speaking(self, token: str, username: str, password: str, accept_language: str) -> Any:
        """Through ``POST /api/invite/{token}`` (display name and username ``username``, no address) from a browser
        that sends this ``Accept-Language``."""
        from fastapi.testclient import TestClient

        from app.main import app
        from app.security import brake

        brake.forget()
        browser = TestClient(app, base_url="https://news.example.com",
                             headers={"X-Nextrans-Client": "tab-contract", "Accept-Language": accept_language})
        answer = browser.post(f"/api/invite/{token}", json={"display_name": username, "name": username,
                                                            "password": password, "password_confirm": password})
        assert answer.status_code == 200, answer.text
        return answer.json()["id"]

    def mail_language(self, account_id: Any) -> str:
        """As ``services/kontenpost`` writes a mail of the module (``from_account_mail``): ``mailer.mail_language``."""
        from app.db import SessionLocal
        from app.services import mailer

        with SessionLocal() as db:
            return mailer.mail_language(db, account_id)

    def listed_invites(self) -> list[dict[str, Any]]:
        """Since konten 0.3.10: the open invitations as ``GET /api/invites`` gives them to the operator's list."""
        from fastapi.testclient import TestClient

        from app.db import SessionLocal
        from app.main import app
        from app.models import Account
        from app.security import SESSION_COOKIE, start_session

        with SessionLocal() as db:
            row = db.get(Account, self._operator_id())
            assert row is not None
            token = start_session(db, row, "127.0.0.1", "contract")
        browser = TestClient(app, base_url="https://news.example.com", headers={"X-Nextrans-Client": "tab-contract"})
        browser.cookies.set(SESSION_COOKIE, token)
        answer = browser.get("/api/invites")
        assert answer.status_code == 200, answer.text
        return [{"email": entry["email"], "expired": bool(entry.get("expired"))} for entry in answer.json()]

    def forgot_through_route(self, typed: str, *, mail_fails: bool) -> tuple[list[str], int]:
        """Since konten 1.0.0: "Forgot your password?" through ``POST /api/auth/forgot`` with a mail server set up;
        returns (addresses mailed at once, letters put into the outbox)."""
        from fastapi.testclient import TestClient

        from app.db import SessionLocal
        from app.main import app
        from app.routers import auth as auth_router
        from app.security import brake
        from app.services import settings_service
        from app.vendor.nexpost import testing

        with SessionLocal() as db:
            settings_service.save(db, {"smtp_host": "smtp.example.com", "smtp_from": "news@example.com",
                                       "public_url": "https://news.example.com"})
        brake.forget()
        before, auth_router.FORGOT_AT_ONCE = auth_router.FORGOT_AT_ONCE, True
        try:
            with testing.catch_mail(fail=mail_fails) as caught:
                browser = TestClient(app, base_url="https://news.example.com",
                                     headers={"X-Nextrans-Client": "tab-contract"})
                browser.post("/api/auth/forgot", json={"name": typed})
        finally:
            auth_router.FORGOT_AT_ONCE = before
        return [letter.to for letter in caught.sent], len(caught.queued)

    def picture_status(self, owner: Any, viewer: Any | None) -> int:
        """Since konten 1.0.0: ``GET /api/avatars/{owner}``, signed in as ``viewer`` or without a session."""
        from fastapi.testclient import TestClient

        from app.db import SessionLocal
        from app.main import app
        from app.models import Account
        from app.security import SESSION_COOKIE, start_session

        browser = TestClient(app, base_url="https://news.example.com", headers={"X-Nextrans-Client": "tab-contract"})
        if viewer is not None:
            with SessionLocal() as db:
                row = db.get(Account, viewer)
                assert row is not None
                browser.cookies.set(SESSION_COOKIE, start_session(db, row, "127.0.0.1", "contract"))
        return browser.get(f"/api/avatars/{owner}").status_code

    # --- konten 1.1.0 ------------------------------------------------------------------------------------------------

    def age_deletion(self, account_id: Any, days: int) -> None:
        """The account was deleted ``days`` days earlier than it was."""
        from app.db import SessionLocal
        from app.models import Account

        with SessionLocal() as db:
            row = db.get(Account, account_id)
            assert row is not None and row.deleted_at is not None
            row.deleted_at = row.deleted_at - timedelta(days=days)
            db.commit()

    def provider_active(self, on: bool) -> None:
        """One provider of the module oidc's table, enabled or not (nextrans counts ``oidc_providers.enabled``)."""
        from sqlalchemy import delete

        from app.db import SessionLocal
        from app.models import OidcProvider

        with SessionLocal() as db:
            db.execute(delete(OidcProvider).where(OidcProvider.slug == "contract"))
            db.add(OidcProvider(slug="contract", label="Contract", issuer="https://auth.example.com/", client_id="c",
                                enabled=on))
            db.commit()

    def readiness(self, operator: Any) -> dict[str, Any]:
        """``GET /api/server/sign-in/readiness`` over https, signed in as the operator (a session of its own)."""
        from fastapi.testclient import TestClient

        from app.db import SessionLocal
        from app.main import app
        from app.models import Account
        from app.security import SESSION_COOKIE, start_session

        with SessionLocal() as db:
            row = db.get(Account, operator)
            assert row is not None
            token = start_session(db, row, "127.0.0.1", "contract")
        browser = TestClient(app, base_url="https://news.example.com", headers={"X-Nextrans-Client": "tab-contract"})
        browser.cookies.set(SESSION_COOKIE, token)
        answer = browser.get("/api/server/sign-in/readiness")
        assert answer.status_code == 200, answer.text
        return dict(answer.json())

    def push_ready(self, account_id: Any) -> bool | None:
        """Nothing reaches an account by itself yet (the mails of DESIGN-15 come later)."""
        return None

    def pair_device(self, account_id: Any) -> Any:
        """Through the device module, as a pairing makes one (``nexgeraete.devices.add``): its key."""
        from tests.conftest import pair_device

        return pair_device(int(account_id), "Contract iPhone")

    def device_works(self, handle: Any) -> bool:
        """``GET /api/drawers`` with the device's key: a member route."""
        from fastapi.testclient import TestClient

        from app.main import app

        answer = TestClient(app, base_url="http://testserver").get(
            "/api/drawers", headers={"Authorization": f"Bearer {handle}"})
        return answer.status_code == 200

    def device_kept(self, handle: Any) -> bool:
        from app.db import SessionLocal
        from app.services import geraete
        from app.vendor.nexgeraete import tokens

        with SessionLocal() as db:
            return geraete.GeraeteStore(db).device_by_hash(tokens.digest(str(handle))) is not None
