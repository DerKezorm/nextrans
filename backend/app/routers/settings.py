"""The operator's settings: address, sign-in, limits, the switches of the features, invitation mail, backups,
the space in the data folder.

Secrets (the mail password) are written encrypted and never read back: the answer only says whether one is set.
The sign-in providers live in ``routers/oidc.py``.
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..config import get_settings
from ..deps import DbSession, OperatorAccount, unknown_proxy_seen
from ..errors import error
from ..models import Account as AccountRow
from ..security import encrypt_secret
from ..services import accounts, mailer, mounts, settings_service, storage
from ..services.oidc_store import SqlStore
from ..services.post_store import PostStore
from ..vendor import nexpost
from ..vendor.nexoidc import authentik
from . import server_signin

logger = logging.getLogger("nextrans.settings")

router = APIRouter(prefix="/api/settings", tags=["settings"])


class SettingsOut(BaseModel):
    public_url: str
    password_login: bool
    two_factor_required: bool
    backup_schedule: str
    backup_keep: int
    smtp_host: str
    smtp_port: int
    smtp_security: str
    smtp_user: str
    smtp_password_set: bool
    smtp_from: str
    #: The name the system mail goes out under ("" for nextrans), and the last result (the shared post module).
    smtp_sender_name: str = ""
    mail_last_ok_at: str = ""
    mail_last_error: str = ""
    mail_last_error_at: str = ""
    #: Passkeys may be added and used to sign in (on from the start).
    passkeys_allowed: bool = True
    update_check: bool
    #: The disk under the data folder, in bytes.
    data_total: int = 0
    data_used: int = 0
    data_free: int = 0
    #: What nextrans itself takes in the data folder, in bytes: the sum and its parts. The disk above
    #: may hold much else besides.
    nextrans_used: int = 0
    nextrans_parts: dict[str, int] = Field(default_factory=dict)
    #: The data folder lies on a network share.
    data_on_share: bool = False
    #: Requests come with proxy headers, but no trusted proxy is configured (only in the answer of GET).
    proxy_unknown: bool = False


class SettingsIn(BaseModel):
    public_url: str | None = Field(default=None, max_length=255)
    #: The operator answered the question that came back as 409 ``public_url_change`` (authentik knows the old
    #: address). Not a setting; it only goes with ``public_url``.
    confirm_address: bool = False
    password_login: bool | None = None
    two_factor_required: bool | None = None
    backup_schedule: Literal["off", "daily", "weekly", "monthly"] | None = None
    backup_keep: int | None = Field(default=None, ge=1, le=365)
    smtp_host: str | None = Field(default=None, max_length=255)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_security: Literal["starttls", "tls", "none"] | None = None
    smtp_user: str | None = Field(default=None, max_length=255)
    #: Empty removes the password; left out keeps it.
    smtp_password: str | None = Field(default=None, max_length=500)
    smtp_from: str | None = Field(default=None, max_length=255)
    smtp_sender_name: str | None = Field(default=None, max_length=100)
    passkeys_allowed: bool | None = None
    #: The operator's own password: asked when the second factor for everybody goes off (konten 1.1.0).
    current_password: str = Field(default="", max_length=200)
    update_check: bool | None = None


class TestMailIn(BaseModel):
    to: str = Field(max_length=255)
    #: The language the operator's page shows, for the mail when neither the receiver nor the operator has one.
    language: str = Field(default="", max_length=16)


def _view(db: DbSession) -> SettingsOut:
    values = settings_service.get_all(db)
    folder = get_settings().data_dir
    used = storage.usage(folder)
    own = storage.footprint(folder)
    return SettingsOut(
        public_url=values["public_url"],
        password_login=values["password_login"],
        two_factor_required=bool(values["two_factor_required"]),
        backup_schedule=values["backup_schedule"],
        backup_keep=values["backup_keep"],
        smtp_host=values["smtp_host"],
        smtp_port=values["smtp_port"],
        smtp_security=values["smtp_security"],
        smtp_user=values["smtp_user"],
        smtp_password_set=bool(values["smtp_password_enc"]),
        smtp_from=values["smtp_from"],
        smtp_sender_name=str(values.get("smtp_sender_name") or ""),
        mail_last_ok_at=str(values.get("mail_last_ok_at") or ""),
        mail_last_error=str(values.get("mail_last_error") or ""),
        mail_last_error_at=str(values.get("mail_last_error_at") or ""),
        passkeys_allowed=bool(values.get("passkeys_allowed", True)),
        update_check=bool(values["update_check"]),
        data_total=used.total,
        data_used=used.used,
        data_free=used.free,
        nextrans_used=own.total,
        nextrans_parts={"database": own.database, "backups": own.backups, "other": own.other},
        data_on_share=mounts.locate(folder).network,
    )


@router.get("", response_model=SettingsOut)
def read(request: Request, _operator: OperatorAccount, db: DbSession) -> SettingsOut:
    # Requests come through a proxy nextrans was not told about: the sign-in brake sees one sender for everybody.
    # The page names the setting.
    return _view(db).model_copy(update={"proxy_unknown": unknown_proxy_seen(request)})


@router.put("", response_model=SettingsOut)
def save(payload: SettingsIn, request: Request, operator: OperatorAccount, db: DbSession) -> SettingsOut:
    # The sign-in switches go through the rules of the shared account module, as on Server › Sign-in
    # (``routers/server_signin.py``): the password sign-in off only with an active provider, the second factor for
    # everybody on only with an own one and off only with the operator's password.
    switches = {
        name: value
        for name, value in (("password_login", payload.password_login),
                            ("factor_required", payload.two_factor_required),
                            ("passkeys_allowed", payload.passkeys_allowed))
        if value is not None
    }
    if switches:
        server_signin.change(db, request, operator, current_password=payload.current_password, **switches)
    changes: dict[str, Any] = {}
    for key, value in payload.model_dump(exclude_unset=True).items():
        if value is None or key in ("confirm_address", "current_password", "password_login", "two_factor_required",
                                    "passkeys_allowed"):
            continue
        if key == "public_url":
            try:
                value = settings_service.normalize_public_url(value)
            except ValueError as exc:
                raise error("invalid_url", "Enter an address starting with http:// or https://.", 422) from exc
            # Saving the address changes the return address of the sign-in: authentik, set up by the button, knows
            # the old one. Ask first, save nothing.
            question = authentik.public_url_guard(SqlStore(db), value, str(request.base_url),
                                                  confirm=payload.confirm_address)
            if question is not None:
                raise error("public_url_change", "The address changes what authentik knows.", 409, **question)
        elif key == "smtp_from":
            value = value.strip()
            if value and not accounts.EMAIL_PATTERN.match(value):
                raise error("invalid_email", "This is not a mail address.", 422)
        elif key == "smtp_sender_name":
            # One line: the name stands in the From header (the shared post module makes it one line again).
            value = " ".join(str(value).split())
        elif key == "smtp_password":
            changes["smtp_password_enc"] = encrypt_secret(value)
            continue
        elif isinstance(value, str):
            value = value.strip()
        changes[key] = value
    settings_service.save(db, changes)
    logger.info("Settings changed keys=%s by=%s", ",".join(sorted(changes)), operator.name)
    return _view(db)


@router.post("/mail-test", status_code=204, summary="Send a test mail through the configured server")
def mail_test(payload: TestMailIn, operator: OperatorAccount, db: DbSession) -> None:
    to = payload.to.strip()
    if not accounts.EMAIL_PATTERN.match(to):
        raise error("invalid_email", "This is not a mail address.", 422)
    # In the language of whoever receives it: an account with this address (its own, its browser's), else the
    # operator's own language, the page's, the operator's browser's, else the server's (konten 1.2.0), else English.
    known = db.scalar(select(AccountRow).where(func.lower(AccountRow.email) == to.lower()).limit(1))
    language = mailer.language_for(db, known, *mailer.sender_languages(operator, payload.language),
                                   languages=nexpost.letters.LANGUAGES)
    try:
        # The test mail of the shared post module (nextrans's logo, the same in every app), as on Server › Mail.
        nexpost.outbox.test_mail(PostStore(db), to, language=language)
    except nexpost.MailError as exc:
        if exc.code != "mail_off":
            logger.warning("Test mail not sent code=%s", exc.code)
        # No mail server is a setting, not a failing server: no gateway error, no ERROR in the log. The old way keeps
        # its two codes of before.
        code = "mail_off" if exc.code == "mail_off" else "mail_failed"
        raise error(code, "No mail server is set up." if code == "mail_off" else
                    "The mail server did not take the mail.", 409 if code == "mail_off" else 502) from exc
