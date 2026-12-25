"""The data model.

Everything lives in SQLite. This frame holds accounts, sessions, sign-in providers, invitations, tokens of paired
devices, and the operator's settings. The drawers (files, shares, links for guests, mailboxes) come with their own
tables later (see ``services/account_cleanup.py`` for where they report back to the accounts). The files themselves lie
in ``<data_dir>/files``, never in the database.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Any, ClassVar

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    event,
    false,
    true,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from . import clock


def utcnow() -> datetime:
    """Now, by the server's clock (``app/clock.py``: a test can move it)."""
    return clock.now()


class UtcDateTime(TypeDecorator[datetime]):
    """SQLite forgets the time zone. Stored as UTC, read back as UTC with the zone attached."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    pass


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON, nullable=True)


OPERATOR = "operator"
MEMBER = "member"
ROLES = (OPERATOR, MEMBER)

SIGN_IN_PASSWORD = "password"
SIGN_IN_OIDC = "oidc"

#: How long a deleted account can be brought back by the operator before it goes for good.
DELETE_GRACE_DAYS = 30



class Account(Base):
    """A person. The first account is the operator; the others come by invitation or through OIDC."""

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: The username (the shared account module): lower case, unique without regard to case, chosen at setup or
    #: invitation and changeable in the profile; a former one stays reserved for good (``former_names``). People sign
    #: in with it or with their address. The field keeps its name ``name`` in every route.
    name: Mapped[str] = mapped_column(String(64), unique=True)
    #: What people see: the name as typed (umlauts and emoji kept, blanks at the edges gone).
    display_name: Mapped[str] = mapped_column(String(80), default="")
    #: The version whose "What's new" the account has read or put away.
    whats_new_seen: Mapped[str] = mapped_column(String(32), default="")
    role: Mapped[str] = mapped_column(String(16), default=MEMBER)
    sign_in: Mapped[str] = mapped_column(String(16), default=SIGN_IN_PASSWORD)
    #: Argon2id. Empty for accounts that sign in through OIDC only.
    password_hash: Mapped[str] = mapped_column(String(255), default="")
    password_changed_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: Unique ignoring case; empty for an account without one.
    email: Mapped[str] = mapped_column(String(255), default="")
    #: Where ``email`` came from: "" (typed or an invitation) or ``provider`` (a sign-in provider's address). An
    #: address from a provider goes with the account's last link (the shared sign-in module).
    email_source: Mapped[str] = mapped_column(String(16), default="", server_default="")
    #: The address **counts** (signing in, a forgotten password, notices; the shared account module). Every address
    #: of 0.1.0 counts, also one taken over from a provider: whoever signed in with it keeps doing so.
    email_confirmed: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    #: Somebody opened a link mailed to the address (a confirmation link). 0.1.0 mailed none: false for the Bestand.
    email_proven: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    #: The address a provider knows the account by, offered on the account page to an account with a password (it
    #: takes it only when it says so); ``provider_email_off``: the address the account said "don't ask again" to.
    provider_email: Mapped[str] = mapped_column(String(255), default="", server_default="")
    provider_email_off: Mapped[str] = mapped_column(String(255), default="", server_default="")
    #: The name of the provider whose address is offered, as on its button (konten 0.3.4, ``offered_email_provider``).
    provider_email_from: Mapped[str] = mapped_column(String(80), default="", server_default="")
    #: The interface language chosen under "My account"; empty: the browser's. Travels to every device.
    language: Mapped[str] = mapped_column(String(16), default="")
    #: The browser's language at the last sign-in: what a mail to the account is written in while ``language`` is
    #: empty.
    browser_language: Mapped[str] = mapped_column(String(16), default="")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    last_seen_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: Set when the operator blocked the account: no sign-in, sessions and device tokens end at once.
    blocked_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: Set when the operator deleted the account. It counts as blocked and as gone for everybody else; for 30 days the
    #: operator can bring it back, then it goes with everything it owns.
    deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: The password was set through a reset link of the operator: the account hears so at its next sign-in, until it
    #: puts the notice away (the operator never signs in as somebody else unnoticed).
    password_reset_notice: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    #: The second factor (``services/totp.py``): the seed encrypted with the server secret, empty while off; the
    #: recovery codes as a JSON list of SHA-256 hashes; the time step of the last code taken (no replay).
    totp_secret_enc: Mapped[str] = mapped_column(Text, default="")
    totp_recovery: Mapped[str] = mapped_column(Text, default="")
    totp_last_step: Mapped[int] = mapped_column(Integer, default=0)
    #: An authenticator being set up (the shared account module, since 0.3.3): its seed sealed in a context of its
    #: own, waiting ten minutes for its first code; it survives a restart between the QR code and that code. Never a
    #: factor while it waits.
    totp_pending: Mapped[str] = mapped_column(Text, default="", server_default="")
    totp_pending_until: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: The profile picture (``services/avatars.py``): a square WebP drawn anew, loaded only when asked for.
    avatar: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    avatar_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: "" for a picture the person set (and every picture of 0.1.0), ``provider`` for one taken from a sign-in
    #: provider: a provider's picture never replaces an own one.
    avatar_source: Mapped[str] = mapped_column(String(16), default="", server_default="")
    #: The random user handle of the account's passkeys (WebAuthn), made with the first passkey and kept.
    passkey_handle: Mapped[str] = mapped_column(String(64), default="", server_default="")
    #: "A mail at a new sign-in" (on from the start): a browser that never signed in as the account before.
    new_sign_in_mail: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    #: The password was set through a link: where it came from (``self``, ``operator``, ``server``), "" for none.
    #: The account page then lists the ways in that stayed ("These devices still have access"), until put away.
    new_password_origin: Mapped[str] = mapped_column(String(16), default="", server_default="")
    #: The account's own preferences; only what it chose.
    preferences: Mapped[Any] = mapped_column(JSON, nullable=True)
    #: Light, dark or as the system (``light``, ``dark``, ``system``; "" chose nothing yet), kept at the account on
    #: every device since konten 1.1.0; the first load takes the browser's value of before once
    #: (``profiles.adopt_theme``).
    theme: Mapped[str] = mapped_column(String(16), default="", server_default="")
    #: What the device cookies of this account are signed with (``security.device_token``): drawn anew on a new
    #: password, a block or unblock, "sign out everywhere" and a reset second factor, so no browser from before counts
    #: as known any more.
    device_key: Mapped[str] = mapped_column(String(64), default="")
    #: Not stored. True on the account of a session that came through a provider which checks the second factor.
    provider_checked: ClassVar[bool] = False

    @property
    def shown_name(self) -> str:
        return self.display_name or self.name


def new_device_key() -> str:
    return secrets.token_urlsafe(24)


@event.listens_for(Account, "before_insert")
def _first_device_key(_mapper: Any, _connection: Any, target: Account) -> None:
    if not target.device_key:
        target.device_key = new_device_key()


@event.listens_for(Account.password_hash, "set")
@event.listens_for(Account.blocked_at, "set")
@event.listens_for(Account.deleted_at, "set")
def _forget_devices(target: Account, value: Any, old: Any, _initiator: Any) -> None:
    """A new password, a block or an unblock: the browsers known before are not known any more, whatever the way it
    happens."""
    if value != old:
        target.device_key = new_device_key()


class AuthSession(Base):
    """A browser session. Only the hash of the token is stored; the token itself lives in the cookie."""

    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    ip: Mapped[str] = mapped_column(String(64), default="")
    user_agent: Mapped[str] = mapped_column(String(255), default="")
    #: This sign-in came through a provider that checks the second factor itself (the entry's switch was on): the
    #: operator's "second factor required" does not force a setup for this session, whatever the account is.
    provider_checked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    #: The id the list "Where you are signed in" names the session by (the token's hash never leaves the server).
    #: Sessions of 0.1.0 get one at the first start (``services/konten_wanderung``).
    uid: Mapped[str | None] = mapped_column(String(32), nullable=True, unique=True, index=True)
    #: "Stay signed in": 30 days from the last use, sliding; without it the session ends with the browser and lives
    #: at most 12 hours. Sessions of 0.1.0 were all remembered (30 days).
    remember: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    #: ``full``, or ``setup``: the session may only set up the second factor the operator requires (15 minutes).
    stage: Mapped[str] = mapped_column(String(8), default="full", server_default="full")
    #: ``browser``; ``waiting`` a sign-in that waits for its second factor, ``device`` a paired device's session
    #: (the shared account module's kinds; nextrans's own devices hold tokens, ``api_tokens``). 0.1.0: browsers only.
    kind: Mapped[str] = mapped_column(String(8), default="browser", server_default="browser")


class OidcProvider(Base):
    """A sign-in provider (OpenID Connect), one row each; the columns as the shared sign-in blueprint names them. Read
    and written only through ``services/oidc_store.py`` for the shared module ``vendor/nexoidc``."""

    __tablename__ = "oidc_providers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: Part of the callback address ``/api/oidc/<slug>/callback``; fixed once made.
    slug: Mapped[str] = mapped_column(String(40), unique=True)
    #: The name on the sign-in button.
    label: Mapped[str] = mapped_column(String(64))
    #: Stored without blanks and without a slash at the end.
    issuer: Mapped[str] = mapped_column(String(500))
    client_id: Mapped[str] = mapped_column(String(255))
    #: Encrypted with the server secret under the context ``oidc-provider:<id>``; empty for a public client.
    client_secret_enc: Mapped[str] = mapped_column(Text, default="")
    scopes: Mapped[str] = mapped_column(String(500), default="openid profile email")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    #: "New people get an account": off from the start.
    auto_create: Mapped[bool] = mapped_column(Boolean, default=False)
    #: "The provider checks the second factor itself": on from the start.
    trusts_second_factor: Mapped[bool] = mapped_column(Boolean, default=True)
    #: "" by hand, "authentik" made by the authentik button; anything else counts as by hand.
    managed: Mapped[str] = mapped_column(String(20), default="")
    position: Mapped[int] = mapped_column(Integer, default=0)
    #: A callback path the provider knew before (a migration sets it); "" is the standard one.
    redirect_path: Mapped[str] = mapped_column(String(300), default="")
    #: The redirect address the authentik button registered at authentik the last time ("" for none; an entry of
    #: before 1.0.10 has none). The card reports ``stale`` when today's address is another.
    registered_redirect: Mapped[str] = mapped_column(String(500), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class OidcLink(Base):
    """One identity at one provider, bound to one account. Found only by ``(provider_id, subject)``, never by an
    address: ``email`` is for display."""

    __tablename__ = "oidc_links"
    __table_args__ = (
        UniqueConstraint("provider_id", "subject"),
        UniqueConstraint("provider_id", "account_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("oidc_providers.id", ondelete="CASCADE"), index=True)
    subject: Mapped[str] = mapped_column(String(255))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    #: The ``iss`` of the token that made the link (with Entra ``common`` the real tenant).
    issuer: Mapped[str] = mapped_column(String(500))
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)




class Invite(Base):
    """A link that lets somebody in as a new account. Only the hash of the token is stored; used once, then gone."""

    __tablename__ = "invites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    #: The role the new account gets.
    role: Mapped[str] = mapped_column(String(16), default=MEMBER)
    email: Mapped[str] = mapped_column(String(255), default="")
    #: What the operator gave as the display name (the form shows it); invitations of 0.1.0 have none.
    display_name: Mapped[str] = mapped_column(String(80), default="", server_default="")
    #: The link went by mail to ``email``: whoever comes through it proved the address.
    mailed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_by: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)


class PasswordReset(Base):
    """A link the operator makes for an account that forgot its password: the person sets a new one themselves, the
    operator never knows it. Only the hash of the token is stored; used once, then gone; one per account."""

    __tablename__ = "password_resets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)
    #: ``self`` ("Forgot your password?"), ``operator`` (under Accounts) or ``server`` (the emergency command). Every
    #: link of 0.1.0 was the operator's.
    origin: Mapped[str] = mapped_column(String(16), default="operator", server_default="operator")


#: The kind of every row of ``api_tokens``: a paired device (the iPhone and iPad app, module geraete). API keys live in
#: ``api_keys`` (module schluessel); nextrans has no MCP keys (TRANS-1).
TOKEN_DEVICE = "device"


class ApiToken(Base):
    """A paired device (the iPhone and iPad app nextrans-ios, the shared module geraete, ``services/geraete.py``): its
    key (``Authorization: Bearer trd_…``, only the SHA-256 of the whole key is stored), its name and model, when it was
    last seen, and where its notifications go. The table of the frame, taken over by the module: the frame never made a
    row, so there is no older form. A blocked or deleted account's devices rest and are refused until it is back."""

    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default=TOKEN_DEVICE)
    name: Mapped[str] = mapped_column(String(100))
    #: Left from the frame; a device acts with its account's rights, never more.
    level: Mapped[str] = mapped_column(String(8), default="write")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    prefix: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    #: When the device was last seen (module geraete: ``last_seen_at``).
    last_used_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: Left from the frame: a row with it counts for nothing.
    blocked_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: What the device said of itself: ``ios``, ``ipados``, ``macos`` …; its model, system and app version.
    device_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    system: Mapped[str | None] = mapped_column(String(100), nullable=True)
    app_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    #: How it came in: ``qr``, ``code``, ``browser`` or ``icloud`` (module geraete).
    via: Mapped[str | None] = mapped_column(String(16), nullable=True)
    #: The relay's ticket and the key notifications are sealed with; what kinds the app understands and wants.
    push_ticket: Mapped[str | None] = mapped_column(String(500), nullable=True)
    push_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    push_understands: Mapped[list | None] = mapped_column(JSON, nullable=True)
    push_kinds: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    #: The language and time zone the device named for its notifications (nextrans-ios SRV-11, beside the module's
    #: columns): a language tag (``de-DE``) and a zone (``Europe/Berlin``); empty, the account's are used.
    push_language: Mapped[str | None] = mapped_column(String(35), nullable=True)
    push_zone: Mapped[str | None] = mapped_column(String(64), nullable=True)


class WidgetPush(Base):
    """Where the widgets of a paired device are told that what they show changed (module geraete 0.2.0): the relay's
    ticket for them, another one than the device's own, and the mark of what they were told of last. It goes with its
    device."""

    __tablename__ = "widget_push"

    device_id: Mapped[int] = mapped_column(ForeignKey("api_tokens.id", ondelete="CASCADE"), primary_key=True,
                                           autoincrement=False)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    ticket: Mapped[str] = mapped_column(String(2000))
    shown: Mapped[str] = mapped_column(String(64), default="", server_default="")


class AppPairing(Base):
    """A pairing started in the browser (QR code and the code to type): ten minutes, one device. Secret and code are
    kept as SHA-256 only (module geraete)."""

    __tablename__ = "app_pairings"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    secret_hash: Mapped[str] = mapped_column(String(64))
    code_hash: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: The device that used it; empty while it waits.
    device_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AppCode(Base):
    """The one-time code the sign-in in the browser (``/app-connect?state=…``) hands to the app: five minutes, once,
    only its SHA-256 kept."""

    __tablename__ = "app_codes"

    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    state: Mapped[str] = mapped_column(String(200), default="")
    challenge: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)


class AppGoneSibling(Base):
    """When a disconnected device that came in over iCloud was made: the limit of new devices per hour counts it on
    after it was disconnected (module geraete, G33). Rows older than an hour go at the next disconnect."""

    __tablename__ = "app_gone_siblings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)


class IdempotentAnswer(Base):
    """What a request with ``Idempotency-Key`` made (SRV-10): a new drawer, a folder, an upload. The same key from the
    same account within ``services/idempotency.KEEP`` gives the same thing again, never a second one; a request that
    differs (another drawer, another length) under the same key is refused. Swept with the hourly round."""

    __tablename__ = "idempotent_answers"
    __table_args__ = (UniqueConstraint("account_id", "key", name="uq_idempotent_account_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(64))
    #: ``drawer``, ``folder`` or ``upload``.
    kind: Mapped[str] = mapped_column(String(16))
    #: SHA-256 of what the request asked for: the same key with another request is refused.
    request: Mapped[str] = mapped_column(String(64))
    #: What it made: the drawer's or folder's id, the upload's id; ``entry`` once an upload became an entry.
    target: Mapped[str] = mapped_column(String(64), default="")
    entry: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Bytes of an upload that arrived: its ``HEAD`` says "all there" with them, also after the file was deleted. None
    #: before it arrived, and in a row of before 0.2.1.
    length: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, index=True)


class ApiKey(Base):
    """An API key of the shared module schluessel (``services/schluessel_store.py``): a program (a script, a widget)
    reads drawers and puts files in as its account, never more. Only the SHA-256 of the whole key is stored, with its
    first characters to tell keys apart. A table of its own beside ``api_tokens``: the tokens of paired devices (the
    module geraete, later) are no keys of this module and must never be listed or revoked as ones."""

    __tablename__ = "api_keys"
    #: A number once used is never handed out again: a revoked key's id never names a new one.
    __table_args__: ClassVar[dict[str, Any]] = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    #: ``read``, ``upload`` (reads too) or ``write``.
    right: Mapped[str] = mapped_column(String(16), default="read")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    prefix: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: The operator blocked the key: it answers like none until the operator unblocks it.
    blocked_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)


def new_uuid() -> str:
    import uuid

    return str(uuid.uuid4())
