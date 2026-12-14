"""nexpost contract tests: nextrans's adapter (copied once from the module's template, now nextrans's file).

The contract tests in ``backend/tests/nexpost/`` run the module against nextrans's real store
(``app.services.post_store``) over the operator's settings and the table ``mail_outbox``. The database is the one of
the test session (``tests/conftest.py`` empties it before every test).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from post_contract import Legacy, StandardAdapter, password


class Adapter(StandardAdapter):
    package = "app.vendor.nexpost"

    def start(self) -> None:
        from app.services import post_store

        post_store.configure()

    def stop(self) -> None:
        from app.vendor import nexpost

        nexpost.use_smtp(None)

    @contextmanager
    def store(self) -> Iterator[Any]:
        from app.db import SessionLocal
        from app.services.post_store import PostStore

        with SessionLocal() as db:
            yield PostStore(db)

    def raw_text(self) -> str:
        from sqlalchemy import text

        from app.db import engine

        parts: list[str] = []
        with engine.connect() as connection:
            for table in ("settings", "mail_outbox"):
                parts += [repr(tuple(row)) for row in connection.execute(text(f"SELECT * FROM {table}"))]  # noqa: S608
        return "\n".join(parts)

    def legacy(self) -> Legacy:
        """The mail server as the settings page of 0.1.0 saved it (``PUT /api/settings``: the keys ``smtp_*``, the
        password sealed with the server's key); 0.1.0 had no outbox."""
        from app.db import SessionLocal
        from app.security import encrypt_secret
        from app.services import settings_service
        from app.vendor.nexpost.model import MailSettings

        secret = password()
        with SessionLocal() as db:
            settings_service.save(db, {
                "smtp_host": "smtp.example.com",
                "smtp_port": 465,
                "smtp_security": "tls",
                "smtp_user": "notes@example.com",
                "smtp_password_enc": encrypt_secret(secret),
                "smtp_from": "notes@example.com",
            })
        return Legacy(
            settings=MailSettings(
                host="smtp.example.com",
                port=465,
                security="tls",
                user="notes@example.com",
                password=secret,
                sender="notes@example.com",
                sender_name="",
            ),
            queued=0,
        )

    def new_sign_in_letter(self, where: str, sender: str) -> Any:
        """Since post 1.0.0: the letter of the mail "New sign-in" as nextrans writes it, after a real sign-in through
        ``POST /api/auth/login`` from a browser the account does not know (User-Agent ``where``, address ``sender``),
        caught with ``nexpost.testing.catch_mail``."""
        from fastapi.testclient import TestClient

        from app.db import SessionLocal
        from app.main import app
        from app.models import MEMBER, SIGN_IN_PASSWORD, Account
        from app.security import brake, hash_password
        from app.services import settings_service
        from app.vendor.nexpost import testing

        password = "A-long-enough-password"
        with SessionLocal() as db:
            settings_service.save(db, {"smtp_host": "smtp.example.com", "smtp_from": "news@example.com",
                                       "public_url": "https://news.example.com"})
            row = Account(name="new-sign-in", display_name="New Sign-in", email="new-sign-in@example.com",
                          email_confirmed=True, role=MEMBER, sign_in=SIGN_IN_PASSWORD,
                          password_hash=hash_password(password))
            db.add(row)
            db.commit()
        brake.forget()
        browser = TestClient(app, base_url="https://news.example.com", client=(sender, 50000),
                             headers={"X-Nextrans-Client": "tab-contract", "User-Agent": where})
        with testing.catch_mail() as caught:
            answer = browser.post("/api/auth/login", json={"name": "new-sign-in", "password": password})
            assert answer.status_code == 200, answer.text
        return next(letter for letter in caught.letters if letter.kind == "new_sign_in")

    # --- post 1.1.0 --------------------------------------------------------------------------------------------------

    def account(self, address: str, *, language: str, name: str, confirmed: bool) -> Any:
        from app.db import SessionLocal
        from app.models import MEMBER, SIGN_IN_PASSWORD, Account
        from app.security import hash_password

        with SessionLocal() as db:
            row = Account(name=f"post-{name.lower()}", display_name=name, email=address, email_confirmed=confirmed,
                          language=language, role=MEMBER, sign_in=SIGN_IN_PASSWORD,
                          password_hash=hash_password("A-long-enough-password"))
            db.add(row)
            db.commit()
            return row.id

    def client(self, role: str) -> Any:
        from app.models import MEMBER, OPERATOR
        from tests.conftest import make_account, new_client

        if role == "anonymous":
            return new_client()
        return new_client(make_account(f"post-{role}", OPERATOR if role == "operator" else MEMBER))
