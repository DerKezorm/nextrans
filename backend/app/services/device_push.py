"""Notifications on the paired iPhones and iPads (nextrans-ios SRV-3, SRV-11), over the shared module geraete
(``nexgeraete.push.tell``, relay ``push.nexapps.dev``, sealed with ``nextrans-push-v1``).

**Five kinds of nextrans's own** with the same triggers and bundles as the notices by mail, but whether the mail goes
or not: the person chooses them per device (the module's ``kinds``), never with the ticks of the mails.

* ``new_files`` (TRANS-8): when a window of 15 minutes of a drawer ends, each person who has unseen files of it, the
  owner as well when others put them in (``news.send_due``).
* ``expiring`` (TRANS-6): once per expiry, from 24 hours before, to the owner (``expiry.send_notices``); never for a
  drawer set to last a day or one that stays.
* ``picked_up`` (TRANS-9): when a window of first pickups of a drawer ends, to the owner (``pickups.send_due``).
* ``mailbox`` (TRANS-11): when a window of the mailbox ends, to the owner, "voll" in the same one
  (``mailboxes.send_due``).
* ``shared`` (module teilen): a new share, to the person it is with, right after it is saved (``sharing``). A changed
  level, a share taken back or left tells nothing, as with the mail.

``security`` and ``update`` are the module's own.

**Each device in its own language and time zone** (SRV-11): the app names them (``PUT /api/app/1/device/locale``,
kept in ``api_tokens.push_language`` and ``push_zone``); a device that named none gets the account's language (the one
its mails have) and the zone its browser named. The module's ``tell`` gives one message to every device of an account,
so the devices are put in groups by language and zone, and each group hears the message in its words through a view
of the store that names only its devices (``_Only``). Nothing else of ``tell`` changes: the account blocked, the app
switched off, a device that does not understand or did not choose a kind, a ticket gone (410) — all as the module does.

**The silent nudge** (``changed``): every committed change that touches an account (``live.CHANGE_LISTENERS``, the
same that wakes the open pages) notes the account; the minute round sends each noted account one silent push
(``quiet``, collapse ``changed``) at most once a minute, to the devices that name ``changed`` in their
``understands``. It wakes the app for the widget, "Zuletzt abgelegt" and the place in "Dateien", and shows nothing.
The module has no kind without a tick of its own, so ``changed`` is a kind only of a second ``AppConfig`` used for the
nudge (``QUIET_CONFIG``); the lists and cards of kinds never show it. The marks live in this process only: after a
restart the app asks anyway.

Every message carries the module's common form (``type``, ``title``, ``text``, ``account``, ``server``) and ids for the
tap: ``drawer``, ``name`` (of the drawer, for the short form under the app lock), ``count`` and, where it is one file,
``entry``. The relay sees only the ticket, the sealed message and the collapse key.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from ..models import TOKEN_DEVICE, Account, ApiToken, utcnow
from ..models_drawers import Drawer, Entry, MailboxNotice, PickupNotice
from ..vendor import nexgeraete
from ..vendor.nexgeraete import PushKind, push
from . import cleanup, geraete, live, notices, texts

logger = logging.getLogger("nextrans.device_push")

#: The silent nudge; a device gets it when it names this in ``understands``.
CHANGED = "changed"
#: A device hears the nudge at most this often.
QUIET_GAP = timedelta(minutes=1)
#: What the relay may fold together of the nudges to one device.
QUIET_COLLAPSE = "changed"

QUIET_KIND = PushKind(
    id=CHANGED,
    title={"de": "Stiller Anstoß bei Änderungen", "en": "Silent nudge on changes"},
)
#: The module's configuration with the nudge as one more kind, for sending it only (see above).
QUIET_CONFIG = dataclasses.replace(geraete.CONFIG, kinds=(*geraete.KINDS, QUIET_KIND))

#: A message in the words of one language and the time of one zone.
Build = Callable[[str, ZoneInfo], dict[str, Any]]


class _Only:
    """The store as the module sees it, but with only some devices of the account: one group of a language and zone."""

    def __init__(self, store: geraete.GeraeteStore, ids: set[int]) -> None:
        self._store = store
        self._ids = ids

    def devices_of(self, account_id: Any) -> list[nexgeraete.Device]:
        return [device for device in self._store.devices_of(account_id) if int(device.id) in self._ids]

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)


def language_of(db: Session, account: Account, said: str | None) -> str:
    """The device's language when it named one (``de`` or ``en``, any other English), else the account's."""
    if said:
        return texts.language_of(said)
    from . import mailer

    return texts.language_of(mailer.mail_language(db, account.id))


def zone_of(account: Account, said: str | None) -> ZoneInfo:
    """The device's zone when it named one, else the one the account's browser named, else the server's."""
    return texts.zone(said or notices.zone_name(account))


def groups(db: Session, account: Account) -> dict[tuple[str, str], set[int]]:
    """The account's devices that take notifications, by language and zone."""
    found: dict[tuple[str, str], set[int]] = {}
    rows = db.execute(select(ApiToken.id, ApiToken.push_language, ApiToken.push_zone).where(
        ApiToken.account_id == account.id, ApiToken.kind == TOKEN_DEVICE, ApiToken.blocked_at.is_(None),
        ApiToken.push_ticket.is_not(None)))
    for device_id, language, zone in rows:
        key = (language_of(db, account, language), zone_of(account, zone).key)
        found.setdefault(key, set()).add(int(device_id))
    return found


def tell(db: Session, account_id: int, kind: str, build: Build, *, quiet: bool = False, collapse: str = "",
         config: nexgeraete.AppConfig | None = None) -> nexgeraete.push.Told:
    """One message of ``kind`` to every device of the account that takes it, each in its language and zone."""
    total = nexgeraete.push.Told()
    account = db.get(Account, account_id)
    if account is None or not geraete.relay_url():
        return total
    store = geraete.GeraeteStore(db)
    for (language, zone), ids in groups(db, account).items():
        try:
            told = push.tell(_Only(store, ids), config or geraete.CONFIG, account_id, kind,
                             build(language, ZoneInfo(zone)), quiet=quiet, collapse=collapse, send=geraete.send)
        except Exception:
            logger.exception("A notification to devices failed kind=%s", kind)
            continue
        total.sent += told.sent
        total.gone += told.gone
        total.failed += told.failed
    return total


def _safely(kind: str, job: Callable[[], Any]) -> None:
    """A notification never keeps a mail or a round from going on."""
    try:
        job()
    except Exception:
        logger.exception("Notification not sent kind=%s", kind)


# --- The words --------------------------------------------------------------------------------------------------------


def _words(language: str) -> dict[str, str]:
    return texts.words(language)["push"]


def _plain(name: str) -> str:
    return " ".join(str(name).split())


def _files(count: int, words: dict[str, str]) -> str:
    return texts.fill(words["files_one" if count == 1 else "files_other"], count=count)


def _who(names: list[str], words: dict[str, str]) -> str:
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return texts.fill(words["two"], first=names[0], second=names[1])
    return texts.fill(words["people"], count=len(names))


def _person(db: Session, account_id: int | None, words: dict[str, str]) -> str:
    row = db.get(Account, account_id) if account_id is not None else None
    if row is None or row.deleted_at is not None:
        return words["gone"]
    return _plain(row.display_name or row.name)


def _message(kind: str, title: str, text: str, drawer: Drawer, **more: Any) -> dict[str, Any]:
    return push.message(kind, title, text, drawer=drawer.id, name=_plain(drawer.name), **more)


# --- The five kinds ---------------------------------------------------------------------------------------------------


def new_files(db: Session, drawer: Drawer, account: Account, files: list[Entry]) -> None:
    """"Neues in „<Schublade>“" – "<Name> hat <n> Dateien abgelegt." (TRANSIOS-15 AC-5, AC-17)."""

    def build(language: str, _zone: ZoneInfo) -> dict[str, Any]:
        words = _words(language)
        adders: list[str] = []
        for row in files:
            if row.via_mailbox:
                name = (texts.fill(words["new_files_mailbox"], name=_plain(row.guest_name)) if row.guest_name
                        else words["new_files_mailbox_guest"])
            else:
                name = _person(db, row.added_by, words)
            if name not in adders:
                adders.append(name)
        text = texts.fill(words["new_files_many" if len(adders) > 1 else "new_files_one"],
                          who=_who(adders, words), files=_files(len(files), words))
        return _message(geraete.NEW_FILES, texts.fill(words["new_files_title"], name=_plain(drawer.name)), text,
                        drawer, count=len(files))

    _safely(geraete.NEW_FILES, lambda: tell(db, account.id, geraete.NEW_FILES, build))


def expiring(db: Session, drawer: Drawer, owner: Account) -> None:
    """"„<Schublade>“ läuft morgen ab" – "Am <Tag> um <Uhrzeit>. …" in the device's zone (AC-6, EC-15)."""
    moment = drawer.expires_at
    if moment is None:
        return

    def build(language: str, zone: ZoneInfo) -> dict[str, Any]:
        words = _words(language)
        text = texts.fill(words["expiring_text"], day=texts.day(moment, language, zone),
                          time=texts.time_of_day(moment, zone))
        return _message(geraete.EXPIRING, texts.fill(words["expiring_title"], name=_plain(drawer.name)), text,
                        drawer, expires_at=moment.isoformat())

    _safely(geraete.EXPIRING, lambda: tell(db, owner.id, geraete.EXPIRING, build,
                                           collapse=f"expiring-{drawer.id}"))


def picked_up(db: Session, drawer: Drawer, owner: Account, waiting: list[PickupNotice]) -> None:
    """"Abgeholt aus „<Schublade>“" – "<Name> hat „<Datei>“ abgeholt." or "… <n> Dateien …" (AC-7, AC-22: with one
    file its ``entry``)."""
    files = [(notice, row) for notice in waiting if (row := db.get(Entry, notice.entry_id)) is not None]
    if not files:
        return

    def build(language: str, _zone: ZoneInfo) -> dict[str, Any]:
        words = _words(language)
        names = list(dict.fromkeys(
            words["picked_up_guest"] if notice.guest else _person(db, notice.account_id, words)
            for notice, _row in files))
        many = len(names) > 1
        who = _who(names, words)
        if len(files) == 1:
            text = texts.fill(words["picked_up_file_many" if many else "picked_up_file_one"], who=who,
                              file=_plain(files[0][1].name))
        else:
            text = texts.fill(words["picked_up_many" if many else "picked_up_one"], who=who,
                              files=_files(len(files), words))
        extra = {"entry": files[0][1].id} if len(files) == 1 else {}
        return _message(geraete.PICKED_UP, texts.fill(words["picked_up_title"], name=_plain(drawer.name)), text,
                        drawer, count=len(files), **extra)

    _safely(geraete.PICKED_UP, lambda: tell(db, owner.id, geraete.PICKED_UP, build))


def mailbox(db: Session, drawer: Drawer, owner: Account, notes: list[MailboxNotice]) -> None:
    """"Im Briefkasten von „<Schublade>“" – "<Name> hat <n> Dateien eingeworfen." and "Der Briefkasten ist voll." in
    the same one (AC-8)."""
    came = [row for row in notes if row.kind == "in"]
    full = any(row.kind == "full" for row in notes)
    if not came and not full:
        return

    def build(language: str, _zone: ZoneInfo) -> dict[str, Any]:
        words = _words(language)
        parts = []
        if came:
            names = list(dict.fromkeys(_plain(row.guest_name) or words["mailbox_guest"] for row in came))
            parts.append(texts.fill(words["mailbox_many" if len(names) > 1 else "mailbox_one"],
                                    who=_who(names, words), files=_files(len(came), words)))
        if full:
            parts.append(words["mailbox_full"])
        return _message(geraete.MAILBOX, texts.fill(words["mailbox_title"], name=_plain(drawer.name)),
                        " ".join(parts), drawer, count=len(came), full=full)

    _safely(geraete.MAILBOX, lambda: tell(db, owner.id, geraete.MAILBOX, build))


def shared(db: Session, drawer_id: int, account_id: int, level: str, by: int | None) -> None:
    """"<Name> hat „<Schublade>“ mit dir geteilt" – "Du kannst lesen." (AC-9)."""
    drawer = db.get(Drawer, drawer_id)
    if drawer is None:
        return
    sharer = by if by is not None else drawer.owner_id

    def build(language: str, _zone: ZoneInfo) -> dict[str, Any]:
        words = _words(language)
        title = texts.fill(words["shared_title"], who=_person(db, sharer, words), name=_plain(drawer.name))
        return _message(geraete.SHARED, title, words["shared_edit" if level == "edit" else "shared_read"], drawer,
                        level=level)

    _safely(geraete.SHARED, lambda: tell(db, account_id, geraete.SHARED, build))


#: Where a new share waits in its session until the share is saved (``TeilenStore.commit``).
_SHARED_KEY = "device_push_shared"


def share_made(db: Session, drawer_id: int, account_id: int, level: str, by: Any) -> None:
    """A new share: its notification goes once the session commits (``after_share``)."""
    by_id = int(by) if isinstance(by, int) or (isinstance(by, str) and by.isdigit()) else None
    db.info.setdefault(_SHARED_KEY, []).append((drawer_id, account_id, level, by_id))


def after_share(db: Session) -> None:
    """After the share's commit: the notifications of the new shares, in their own session (the request's is done)."""
    waiting = db.info.pop(_SHARED_KEY, None)
    if not waiting:
        return
    from ..db import SessionLocal

    with SessionLocal() as own:
        for drawer_id, account_id, level, by in waiting:
            shared(own, drawer_id, account_id, level, by)


@event.listens_for(Session, "after_rollback")
def _forget_share(session: Session) -> None:
    """A share rolled back tells nobody."""
    session.info.pop(_SHARED_KEY, None)


# --- The silent nudge -------------------------------------------------------------------------------------------------

_quiet_lock = threading.Lock()
#: Accounts with a change their devices have not heard of yet, since when.
_waiting: dict[int, datetime] = {}
#: When each account's devices last got a nudge.
_last: dict[int, datetime] = {}


def note(account_ids: Iterable[int]) -> None:
    """A committed change touched these accounts (``live.CHANGE_LISTENERS``)."""
    now = utcnow()
    with _quiet_lock:
        for account_id in account_ids:
            _waiting.setdefault(int(account_id), now)


def send_quiet(now: datetime | None = None) -> int:
    """One nudge to each noted account whose devices heard none within ``QUIET_GAP``; the rest wait for a later
    round. Gives how many devices took one."""
    moment = now or utcnow()
    with _quiet_lock:
        due = [account_id for account_id in _waiting
               if account_id not in _last or moment - _last[account_id] >= QUIET_GAP]
        for account_id in due:
            del _waiting[account_id]
            _last[account_id] = moment
        for account_id, sent_at in list(_last.items()):
            if moment - sent_at > QUIET_GAP and account_id not in _waiting:
                del _last[account_id]
    if not due or not geraete.relay_url():
        return 0
    from ..db import SessionLocal

    sent = 0
    with SessionLocal() as db:
        for account_id in due:
            told = tell(db, account_id, CHANGED, lambda _language, _zone: push.message(CHANGED, "", ""),
                        quiet=True, collapse=QUIET_COLLAPSE, config=QUIET_CONFIG)
            sent += told.sent
    return sent


def forget() -> None:
    """For the tests."""
    with _quiet_lock:
        _waiting.clear()
        _last.clear()


def _quiet_round() -> None:
    send_quiet()


def install() -> None:
    live.CHANGE_LISTENERS.append(note)


install()
cleanup.register("quiet_push", _quiet_round, every=cleanup.TICK_SECONDS)
