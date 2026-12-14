"""Operator settings in the database, with defaults."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Setting
from ..vendor.nexoidc import flow

DEFAULTS: dict[str, Any] = {
    #: The version that ran last on this data: a different one at the start makes a backup first.
    "running_version": "",
    "log_mode": "normal",
    "log_mode_until": None,
    #: off | daily | weekly | monthly (the shared module sicherung). Daily in the night unless the operator decides
    #: otherwise, at 03:00 in the server's zone; 7 kept.
    "backup_schedule": "daily",
    "backup_time": "03:00",
    "backup_keep": 7,
    #: The address people use to reach nextrans: invitation links, the OIDC redirect. Empty means
    #: ``NEXTRANS_PUBLIC_URL``, and without that the request's own.
    "public_url": "",
    #: Members may sign in with a password. The operator always may: the emergency exit when OIDC fails.
    "password_login": True,
    #: Every account that signs in with a password needs a second factor; until it has one, it reaches only its
    #: account page. Accounts from OIDC bring their provider's.
    "two_factor_required": False,
    #: Ask GitHub once a day whether a newer nextrans is out (services/updates). Only the question goes out, so on.
    "update_check": True,
    #: Invitation mail: without a host nothing is sent, the link to copy is enough.
    "smtp_host": "",
    "smtp_port": 587,
    #: starttls | tls | none
    "smtp_security": "starttls",
    "smtp_user": "",
    "smtp_password_enc": "",
    "smtp_from": "",
    #: The name the system mail goes out under; empty: "nextrans" (the shared post module).
    "smtp_sender_name": "",
    #: The last mail that went out, the last error and when (the operator's mail card; the shared post module).
    "mail_last_ok_at": "",
    "mail_last_error": "",
    "mail_last_error_at": "",
    #: Members may make API keys and programs may use them (Server › Verbindungen › "Schnittstellen", the module
    #: schluessel): on from the start, as in the other nex apps; off, every request with a key is refused and the
    #: keys stay.
    "api_enabled": True,
    #: The iPhone and iPad app may connect and work (Server › Verbindungen › "Schnittstellen", module geraete): on
    #: from the start; off, every device is refused (``app_disabled``) and stays paired.
    "app_enabled": True,
    #: New devices may be paired; off, the devices there work on, no new one comes in (``app_pairing_disabled``).
    "app_pairing_allowed": True,
    #: The version the operators' devices were last told about (module updates, ``on_devices``).
    "update_told": "",
    #: Passkeys may be added and used to sign in (the shared account module, part 2): on from the start.
    "passkeys_allowed": True,
    #: The limits of the drawers (Server › Storage and backups, TRANS-12): the longest a drawer may last, in days;
    #: the largest file, in GB (1024³ bytes); the room of each account, in GB, None for no limit; the limit a new
    #: mailbox starts with, in GB (TRANS-11).
    "longest_days": 90,
    "largest_file_gb": 20,
    "room_per_account_gb": None,
    "mailbox_suggest_gb": 5,
    #: Links for guests and mailboxes may be made and used (TRANS-12 AC-9); off, every one of them stops answering
    #: until it is on again.
    "guest_links": True,
    #: The address links for guests start with (``https://host[:port]``, no path); empty: the normal address.
    "guest_url": "",
    #: The last "Prüfen" of that address: ``{"url": …, "ok": bool, "at": ISO}`` (TRANS-12 AC-4, EC-12).
    "guest_check": None,
    #: The day (UTC, YYYY-MM-DD) the operators were last told by mail that the disk is nearly full (AC-10).
    "storage_notice_day": "",
}


def get(db: Session, key: str) -> Any:
    row = db.get(Setting, key)
    if row is None:
        return DEFAULTS.get(key)
    return row.value


def get_all(db: Session) -> dict[str, Any]:
    values = dict(DEFAULTS)
    for row in db.scalars(select(Setting)):
        values[row.key] = row.value
    return values


def save(db: Session, changes: dict[str, Any], *, commit: bool = True) -> None:
    for key, value in changes.items():
        if key not in DEFAULTS:
            raise KeyError(key)
        row = db.get(Setting, key)
        if row is None:
            db.add(Setting(key=key, value=value))
        else:
            row.value = value
    if commit:
        db.commit()
    else:
        db.flush()


def normalize_public_url(value: str) -> str:
    """``scheme://host[:port]`` and nothing else, or empty. ``ValueError`` for anything people could not type into
    a browser: no other schemes, no credentials, no path, no query, nothing the shared sign-in module refuses."""
    text = value.strip()
    if not text:
        return ""
    parts = urlsplit(text)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError("scheme or host")
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/"):
        raise ValueError("path, query or credentials")
    try:
        parts.port  # noqa: B018 - raises ValueError when the port is not a number
    except ValueError as exc:
        raise ValueError("port") from exc
    # Never more than the sign-in module takes (the host's letters, at most 199 characters): what it refuses is no
    # address here either, or the authentik card and the sign-in would disagree about it.
    return flow.clean_public_url(f"{parts.scheme.lower()}://{parts.netloc}")


def public_url(db: Session) -> str:
    """The public address without a trailing slash: the setting, otherwise the environment, otherwise empty."""
    stored = str(get(db, "public_url") or "").strip().rstrip("/")
    return stored or get_settings().public_url.strip().rstrip("/")
