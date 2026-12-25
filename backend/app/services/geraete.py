"""nextrans's paired devices through the shared module geraete (``app/vendor/nexgeraete``): the app's ``AppConfig`` and
the ``Store`` over ``api_tokens`` (the frame's table for paired devices, taken over: the frame never made a row, so
there is no older form), ``app_pairings``, ``app_codes``, ``app_gone_siblings`` (nextrans-ios, SRV-1) and
``widget_push`` (geraete 0.2.0).

**Keys** begin with ``trd_``; only the SHA-256 of the whole key is kept. A device acts as its account on nextrans's own
member routes under ``/api`` (drawers, uploads, downloads, sharing …, ``deps.require_account``), never with more, and
never on the account's security, its keys or the operator's pages (``deps.DEVICE_OPEN``, ``browser_only``).

**Two switches** of the operator under Server › Verbindungen (``schluessel``): ``app_enabled`` ("iPhone-App
erlauben") and ``app_pairing_allowed`` ("Neue Geräte verbinden"), both on from the start.

**Push.** Five kinds of nextrans's own, the same as the notices by mail (TRANSIOS-15): new files in shared drawers, a
drawer runs out tomorrow, somebody picked something up, something is in the mailbox, somebody shared something with
you. Only defined here; sending them comes with SRV-3.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import SessionLocal, note
from ..models import OPERATOR, TOKEN_DEVICE, Account, ApiToken, AppCode, AppGoneSibling, AppPairing, WidgetPush
from ..vendor import nexgeraete
from ..vendor.nexgeraete import (
    VIA_ICLOUD,
    ConnectCode,
    Device,
    DeviceChange,
    Holder,
    NewDevice,
    NewPairing,
    Pairing,
    PushKind,
    PushState,
    WidgetTicket,
)
from . import cleanup, settings_service

logger = logging.getLogger("nextrans.devices")

#: The start of a device key.
KEY_PREFIX = "trd_"
#: The operator's switches, under nextrans's settings (the same names ``schluessel_store.SWITCH_KEYS`` gives them).
SETTINGS = {nexgeraete.SWITCH_APP: "app_enabled", nexgeraete.SWITCH_PAIRING: "app_pairing_allowed"}
#: Used pairings and codes are kept a day, then they go at the next new one.
KEEP_USED = timedelta(days=1)

NEW_FILES = "new_files"
EXPIRING = "expiring"
PICKED_UP = "picked_up"
MAILBOX = "mailbox"
SHARED = "shared"

#: The five kinds, in the order and words of the notices by mail (Settings › My account › Notices), on and off from
#: the start as those are (TRANSIOS-15 AC-3, AC-18).
KINDS = (
    PushKind(
        id=NEW_FILES,
        title={"de": "Neue Dateien in geteilten Schubladen", "en": "New files in shared drawers"},
        hint={"de": "Gebündelt: mehrere Dateien kurz hintereinander kommen in einer Mail.",
              "en": "Bundled: several files in a short time come in one mail."},
    ),
    PushKind(
        id=EXPIRING,
        title={"de": "Eine Schublade läuft morgen ab", "en": "A drawer runs out tomorrow"},
        hint={"de": "Einen Tag vorher, für eigene Schubladen.", "en": "A day before, for your own drawers."},
    ),
    PushKind(
        id=PICKED_UP,
        title={"de": "Jemand hat etwas abgeholt", "en": "Somebody picked something up"},
        hint={"de": "Auch Gäste über einen Link.", "en": "Guests through a link too."},
        default_on=False,
    ),
    PushKind(
        id=MAILBOX,
        title={"de": "Etwas ist im Briefkasten", "en": "Something is in the mailbox"},
        hint={"de": "Gebündelt wie neue Dateien.", "en": "Bundled like new files."},
    ),
    PushKind(
        id=SHARED,
        title={"de": "Wenn jemand etwas mit dir teilt", "en": "When somebody shares something with you"},
        hint={"de": "Eine Mail mit dem Namen, deinem Recht und einem Knopf dorthin.",
              "en": "A mail with the name, your right and a button to it."},
    ),
)


class Hooks:
    """What the module's routes post to the relay with and what time they see. In production the relay itself and the
    clock; the contract tests put their recorder here and move the clock on (``tests/nexgeraete_adapter.py``)."""

    send: Callable[[str, dict[str, Any]], int] | None = None
    offset: timedelta = timedelta(0)
    #: Who else hears of every new device before the mail (the contract tests).
    listeners: ClassVar[list[Callable[[Holder, Device], None]]] = []


def send(url: str, body: dict[str, Any]) -> int:
    return (Hooks.send or nexgeraete.push.post)(url, body)


def clock() -> datetime:
    from .. import clock as app_clock

    return app_clock.now().astimezone(UTC) + Hooks.offset


def relay_url() -> str:
    """The relay's address (``NEXTRANS_PUSH_RELAY``); empty: the operator wants nothing to go out."""
    return get_settings().push_relay.strip().rstrip("/")


def server_id() -> str:
    """A fixed mark of this server that every notification names, so that the app finds the account it belongs to: a
    keyed hash, nothing to learn from it."""
    secret = get_settings().resolved_secret_key().encode("utf-8")
    return hmac.new(secret, b"nextrans-server-id", hashlib.sha256).hexdigest()[:16]


#: Where the pairing card sends somebody who has no app yet.
APP_STORE_URL = "https://apps.apple.com/app/nextrans/id6845507000"


CONFIG = nexgeraete.AppConfig(
    app="nextrans",
    scheme="nextrans",
    token_prefix=KEY_PREFIX,
    form=nexgeraete.FORM_NEX,
    app_store_url=APP_STORE_URL,
    relay_url=relay_url,
    push_info="nextrans-push-v1",
    kinds=KINDS,
    legacy_kinds=(),
    server_id=server_id,
)


def _kinds(raw: Any) -> dict[str, bool]:
    return {str(key): bool(value) for key, value in raw.items()} if isinstance(raw, dict) else {}


def _aware(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def device_of(row: ApiToken) -> Device:
    push = None
    if row.push_ticket and row.push_key:
        understands = tuple(row.push_understands) if isinstance(row.push_understands, list) else None
        push = PushState(row.push_ticket, row.push_key, understands)
    return Device(
        id=row.id,
        account_id=row.account_id,
        name=row.name,
        kind=row.device_kind or "ios",
        model=row.model,
        system=row.system,
        app_version=row.app_version,
        via=row.via,
        created_at=_aware(row.created_at),
        last_seen_at=_aware(row.last_used_at),
        push=push,
        kinds=_kinds(row.push_kinds),
    )


def describe(row: ApiToken) -> str:
    """The device in one line for the account module's lists: "Kims iPhone (iPhone 16 Pro)"."""
    return nexgeraete.describe(device_of(row))


def _pairing(row: AppPairing | None) -> Pairing | None:
    if row is None:
        return None
    return Pairing(id=row.id, account_id=row.account_id, secret_hash=row.secret_hash, code_hash=row.code_hash,
                   created_at=_aware(row.created_at), expires_at=_aware(row.expires_at), used_at=_aware(row.used_at),
                   device_id=row.device_id)


def _alive() -> Any:
    """The rows that are devices: kind ``device`` and not blocked (``blocked_at`` is left from the frame)."""
    return (ApiToken.kind == TOKEN_DEVICE) & ApiToken.blocked_at.is_(None)


class GeraeteStore:
    """The module's ``Store`` over nextrans's tables and settings. One session, one transaction per request."""

    def __init__(self, db: Session) -> None:
        self.db = db
        #: The use of the device could not be noted (``touch``); lasts until the module's ``commit`` right after it.
        self._not_noted = False

    # --- Devices ------------------------------------------------------------------------------------------------

    def _row(self, device_id: Any) -> ApiToken | None:
        text = str(device_id)
        if not (text.isascii() and text.isdigit() and len(text) <= 18):
            return None
        row = self.db.get(ApiToken, int(text))
        return row if row is not None and row.kind == TOKEN_DEVICE and row.blocked_at is None else None

    def devices_of(self, account_id: Any) -> list[Device]:
        if not str(account_id).isdigit():
            return []
        rows = self.db.scalars(select(ApiToken).where(ApiToken.account_id == int(account_id), _alive())
                               .order_by(ApiToken.created_at.desc(), ApiToken.id.desc()))
        return [device_of(row) for row in rows]

    def device(self, device_id: Any) -> Device | None:
        row = self._row(device_id)
        return device_of(row) if row is not None else None

    def device_by_hash(self, token_hash: str) -> Device | None:
        row = self.db.scalar(select(ApiToken).where(ApiToken.token_hash == token_hash, _alive()))
        return device_of(row) if row is not None else None

    def add_device(self, new: NewDevice) -> Device:
        row = ApiToken(account_id=int(new.account_id), kind=TOKEN_DEVICE, name=new.name[: CONFIG.name_max],
                       token_hash=new.token_hash, prefix=KEY_PREFIX, created_at=new.created_at,
                       device_kind=new.kind, model=new.model, system=new.system, app_version=new.app_version,
                       via=new.via)
        self.db.add(row)
        self.db.flush()
        return device_of(row)

    def change_device(self, device_id: Any, change: DeviceChange) -> Device:
        row = self._row(device_id)
        if row is None:
            raise nexgeraete.DeviceRefused("not_found")
        if self._not_noted:
            # The module puts down a new model or version together with the use: that waits for the next one too.
            return device_of(row)
        for name in ("name", "model", "system", "app_version"):
            value = getattr(change, name)
            if value is not None:
                setattr(row, name, value)
        self.db.flush()
        return device_of(row)

    def remove_device(self, device_id: Any) -> None:
        """A device that came in over iCloud leaves the moment it was made in ``app_gone_siblings`` (G33), for the
        limit of new devices per hour."""
        row = self._row(device_id)
        if row is None:
            return
        if row.via == VIA_ICLOUD and row.created_at is not None:
            self.db.execute(delete(AppGoneSibling).where(AppGoneSibling.created_at < clock() - timedelta(hours=1)))
            self.db.add(AppGoneSibling(account_id=row.account_id, created_at=row.created_at))
        self.db.execute(delete(ApiToken).where(ApiToken.id == row.id))
        self.db.flush()

    def sibling_times(self, account_id: Any, since: datetime) -> list[datetime]:
        """When each device of the account that came in over iCloud at or after ``since`` was made, the disconnected
        ones included (G33)."""
        if not str(account_id).isdigit():
            return []
        living = self.db.scalars(select(ApiToken.created_at).where(
            ApiToken.account_id == int(account_id), _alive(), ApiToken.via == VIA_ICLOUD,
            ApiToken.created_at >= since))
        gone = self.db.scalars(select(AppGoneSibling.created_at).where(
            AppGoneSibling.account_id == int(account_id), AppGoneSibling.created_at >= since))
        return [moment for moment in (_aware(found) for found in [*living, *gone]) if moment is not None]

    def touch(self, device_id: Any, when: datetime) -> None:
        """Only a note (``db.note``): the device reads on while another writer holds the database."""
        if str(device_id).isdigit():
            self._not_noted = not note(self.db, lambda: self.db.execute(
                update(ApiToken).where(ApiToken.id == int(device_id)).values(last_used_at=when)))

    def idle_devices(self, before: datetime) -> list[Device]:
        rows = self.db.scalars(select(ApiToken).where(_alive(), (
            ((ApiToken.last_used_at.is_not(None)) & (ApiToken.last_used_at < before))
            | ((ApiToken.last_used_at.is_(None)) & (ApiToken.created_at < before))
        )))
        return [device_of(row) for row in rows]

    def set_push(self, device_id: Any, state: PushState | None) -> None:
        row = self._row(device_id)
        if row is None:
            return
        row.push_ticket = state.ticket if state else None
        row.push_key = state.key if state else None
        row.push_understands = list(state.understands) if state and state.understands is not None else None
        self.db.flush()

    def set_kinds(self, device_id: Any, kinds: dict[str, bool]) -> None:
        row = self._row(device_id)
        if row is not None:
            row.push_kinds = dict(kinds)
            self.db.flush()

    # --- The tickets of the widgets (``WidgetStore``, ``services/widget_push.py``); they go with their device ------

    def widget_tickets(self, account_id: Any) -> list[WidgetTicket]:
        rows = self.db.execute(select(WidgetPush.device_id, WidgetPush.account_id, WidgetPush.ticket, WidgetPush.shown)
                               .where(WidgetPush.account_id == int(account_id)).order_by(WidgetPush.device_id))
        return [WidgetTicket(*row) for row in rows]

    def widget_accounts(self) -> list[Any]:
        return list(self.db.scalars(select(WidgetPush.account_id).distinct()))

    def put_widget_ticket(self, new: WidgetTicket) -> None:
        self.drop_widget_ticket(new.device_id)
        self.db.add(WidgetPush(device_id=int(new.device_id), account_id=int(new.account_id), ticket=new.ticket,
                               shown=new.shown))
        self.db.flush()

    def drop_widget_ticket(self, device_id: Any, ticket: str | None = None) -> None:
        only = [WidgetPush.device_id == int(device_id)]
        if ticket is not None:
            only.append(WidgetPush.ticket == ticket)
        self.db.execute(delete(WidgetPush).where(*only))

    def keep_widget_shown(self, device_id: Any, ticket: str, shown: str) -> None:
        self.db.execute(update(WidgetPush).where(WidgetPush.device_id == int(device_id), WidgetPush.ticket == ticket)
                        .values(shown=shown))

    # --- Accounts -----------------------------------------------------------------------------------------------

    def holder(self, account_id: Any) -> Holder | None:
        """``None`` only when the account is gone for good; blocked or deleted within its 30 days it is ``out``. A
        device has no session: it waits for a second factor the operator asks for (``totp.factor_missing``), as an
        API key does."""
        from ..security import account_out
        from . import totp

        if not str(account_id).isdigit():
            return None
        row = self.db.get(Account, int(account_id))
        if row is None:
            return None
        language = row.language or row.browser_language or "en"
        return Holder(
            id=row.id,
            name=row.display_name or row.name,
            login=row.name,
            email=row.email or "",
            avatar="",
            operator=row.role == OPERATOR,
            out=account_out(row),
            language=language[:2].lower(),
            factor_owed=totp.factor_missing(self.db, row),
        )

    def operators(self) -> list[Any]:
        return list(self.db.scalars(select(Account.id).where(
            Account.role == OPERATOR, Account.blocked_at.is_(None), Account.deleted_at.is_(None))))

    # --- Pairings and one-time codes ----------------------------------------------------------------------------

    def add_pairing(self, new: NewPairing) -> Pairing:
        row = AppPairing(id=new.id, account_id=int(new.account_id), secret_hash=new.secret_hash,
                         code_hash=new.code_hash, created_at=new.created_at, expires_at=new.expires_at)
        self.db.add(row)
        self.db.flush()
        return _pairing(row)  # type: ignore[return-value]

    def pairing(self, pairing_id: str) -> Pairing | None:
        return _pairing(self.db.get(AppPairing, pairing_id[:32]))

    def pairing_by_code(self, code_hash: str) -> Pairing | None:
        return _pairing(self.db.scalars(select(AppPairing).where(AppPairing.code_hash == code_hash)
                                        .order_by(AppPairing.created_at.desc())).first())

    def open_pairings(self, account_id: Any, now: datetime) -> list[Pairing]:
        rows = self.db.scalars(select(AppPairing).where(
            AppPairing.account_id == int(account_id), AppPairing.used_at.is_(None), AppPairing.expires_at > now))
        return [found for row in rows if (found := _pairing(row)) is not None]

    def use_pairing(self, pairing_id: str, device_id: Any, when: datetime) -> bool:
        """One conditional UPDATE: of two pickups at the same moment exactly one hits."""
        hit = self.db.execute(
            update(AppPairing)
            .where(AppPairing.id == pairing_id, AppPairing.used_at.is_(None), AppPairing.expires_at > when)
            .values(used_at=when, device_id=int(device_id) if device_id is not None else None)
        ).rowcount  # type: ignore[attr-defined]
        return bool(hit)

    def remove_pairing(self, pairing_id: str) -> None:
        self.db.execute(delete(AppPairing).where(AppPairing.id == pairing_id))

    def add_connect_code(self, new: ConnectCode) -> None:
        # Old pairings and codes go once a day has passed; nobody can use them any more.
        self.db.execute(delete(AppCode).where(AppCode.expires_at < new.created_at - KEEP_USED))
        self.db.execute(delete(AppPairing).where(AppPairing.expires_at < new.created_at - KEEP_USED))
        self.db.add(AppCode(code_hash=new.code_hash, account_id=int(new.account_id), state=new.state,
                            challenge=new.challenge, created_at=new.created_at, expires_at=new.expires_at))
        self.db.flush()

    def take_connect_code(self, code_hash: str, when: datetime) -> ConnectCode | None:
        hit = self.db.execute(
            update(AppCode)
            .where(AppCode.code_hash == code_hash, AppCode.used_at.is_(None), AppCode.expires_at > when)
            .values(used_at=when)
        ).rowcount  # type: ignore[attr-defined]
        if not hit:
            return None
        row = self.db.get(AppCode, code_hash)
        if row is None:
            return None
        return ConnectCode(code_hash=row.code_hash, account_id=row.account_id, state=row.state,
                           challenge=row.challenge, created_at=_aware(row.created_at),
                           expires_at=_aware(row.expires_at))

    # --- Switches and the transaction ---------------------------------------------------------------------------

    def switch(self, name: str) -> bool:
        setting = SETTINGS.get(name)
        return bool(settings_service.get(self.db, setting)) if setting else False

    def commit(self) -> None:
        self._not_noted = False
        self.db.commit()

    def rollback(self) -> None:
        self.db.rollback()


def store() -> Iterator[GeraeteStore]:
    """The dependency of the module's routes: one session per request."""
    with SessionLocal() as db:
        yield GeraeteStore(db)


def authenticate(db: Session, token: str, client: str | None = None) -> nexgeraete.Caller:
    """A device's key on nextrans's own routes (``deps.require_account``): its device and account, or the module's
    refusal (``device_disconnected``, ``account_blocked``, ``second_factor_required``, ``app_disabled`` …)."""
    return nexgeraete.devices.authenticate(GeraeteStore(db), CONFIG, token,
                                           client=nexgeraete.devices.client_of(client), now=clock())


def disconnect_all(db: Session, account_id: int) -> int:
    """Every paired device of the account goes ("sign out everywhere else", a new password)."""
    return nexgeraete.devices.disconnect_all(GeraeteStore(db), CONFIG, account_id)


def sweep() -> int:
    """The daily run (G27): devices unused for 365 days are disconnected."""
    with SessionLocal() as db:
        gone = nexgeraete.devices.sweep(GeraeteStore(db), CONFIG, clock())
    if gone:
        logger.info("Devices unused for a year disconnected count=%s", gone)
    return gone


def update_wanted() -> bool:
    """``updates.devices_want`` (G56, U24): whether a device of an operator understands and wants "a new version is
    out". Only then, and only with the update check allowed, does the background look at most once a day."""
    with SessionLocal() as db:
        return nexgeraete.notices.update_wanted(GeraeteStore(db), CONFIG)


def newer(version: str, current: str, url: str) -> int:
    """``updates.on_devices``: operators whose app understands it hear "nextrans <version> is out" on their devices,
    once per version (G56). Gives how many devices took it."""
    with SessionLocal() as db:
        told = nexgeraete.notices.newer(GeraeteStore(db), CONFIG, version, current, url, send=send)
    return told.sent


def on_paired(holder: Holder, device: Device) -> None:
    """After a new device (G29, G50): the mail "Neue Anmeldung", as after a sign-in from a new browser, to a confirmed
    address and unless the person switched these mails off (``new_sign_in_mail``); the device's name and model in
    place of the browser (``nexgeraete.notices.letter``). Only put into the outbox here: a slow mail server never
    holds the pairing up (the outbox goes out in the minute round)."""
    for listener in list(Hooks.listeners):
        listener(holder, device)
    try:
        _mail_paired(int(holder.id), device)
    except Exception:
        logger.exception("Mail about a new device failed")


def _mail_paired(account_id: int, device: Device) -> None:
    from ..security import account_out
    from ..vendor import nexpost
    from ..vendor.nexkonten import sessions as konten_sessions
    from . import kontenpost, mailer, notices
    from .konten_store import KontenStore
    from .post_store import PostStore

    with SessionLocal() as db:
        row = db.get(Account, account_id)
        if row is None or account_out(row) or not mailer.configured(db):
            return
        konto = KontenStore(db).get_account(row.id)
        mail = konten_sessions.new_sign_in(konto, known=False, wanted=bool(row.new_sign_in_mail)) if konto else None
        if mail is None:
            return
        public = settings_service.public_url(db)
        try:
            letter = nexgeraete.notices.letter(
                nexpost.letters, mail, device, language=mailer.mail_language(db, row.id),
                link=f"{public}{kontenpost.SECURITY_PAGE}" if public else "",
                time_zone=notices.zone_name(row) or None)
        except (nexpost.MailError, ValueError) as exc:
            logger.warning("Mail about a new device not queued reason=%s", type(exc).__name__)
            return
        if letter is None:
            return
        nexpost.outbox.queue(PostStore(db), letter)
        db.commit()
        logger.info("Mail about a new device queued name=%s", row.name)


__all__ = [
    "CONFIG",
    "KEY_PREFIX",
    "KINDS",
    "SETTINGS",
    "GeraeteStore",
    "Hooks",
    "authenticate",
    "clock",
    "describe",
    "device_of",
    "disconnect_all",
    "newer",
    "on_paired",
    "send",
    "store",
    "sweep",
    "update_wanted",
]


def _daily_sweep() -> None:
    sweep()


cleanup.register("devices", _daily_sweep, every=24 * 3600)
