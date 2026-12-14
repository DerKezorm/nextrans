"""Sharing a drawer with other accounts of the server (TRANS-7), over the shared module teilen (``vendor/nexteilen``).

- **The thing** is a drawer (kind ``drawer``) with its owner; the levels are the module's ``read`` ("Lesen") and
  ``edit`` ("Bearbeiten"). Only the owner shares: no level of a share may (no ``manage``, AC-4, "Weiter teilen durch
  Bearbeiter: nie"). ``drawer_shares`` holds who has it; the module brings the dialog's routes, the people with their
  pictures (never their addresses) and the mail "X hat „Y“ mit dir geteilt".
- **No accepting** (AC-3): a share counts the moment it is saved; the drawer stands in the person's "Mit mir geteilt".
- **The mail** goes to a new person only when the owner left "Neuen Personen eine Mail schicken" on in the dialog
  (the page sends ``X-Nextrans-Share-Mail: off`` otherwise) and the person's own switch "Wenn jemand etwas mit dir
  teilt" under My account › Notices is on (AC-10, ``notices.shared``). Without a mail server the share holds all the
  same (EC-9). Only a new share mails; a changed level, a share taken back or a person leaving send nothing.
- **A drawer that ran out, or whose owner is deleted,** is no thing any more (EC-12, EC-2); a blocked owner's drawers
  stay shared until their moment (EC-14).
- **The link for guests** (TRANS-10) is the module's: its token (192 random bits), its hash to find it, the token
  sealed with the server's key so that the owner copies the same address again, revoking and making anew. Its row is
  nextrans's ``guest_links`` (``DrawerLink``), where the password and the limit of pickups stand beside it
  (``services/guests.py``). The module's own dialog never shows it: a drawer offers it only to a store made with
  ``guests=True`` (the app's routes, ``routers/guests.py``), because the link here has no day of its own and comes
  with a password and a limit the module's dialog does not know. The mailbox (TRANS-11) is nextrans's alone.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import tzinfo
from typing import Any

from fastapi import Request
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..models import Account, utcnow
from ..models_drawers import EDIT, READ, Drawer, DrawerLink, DrawerShare, GuestVisit
from ..security import account_out
from ..vendor import nexpost, nexteilen
from . import drawers, notices, settings_service, texts

logger = logging.getLogger("nextrans.sharing")

KIND = "drawer"
#: Where the button of the mail leads: the drawer's page.
LINK = "/d/{id}"
#: The header with which the page says that the owner switched "Neuen Personen eine Mail schicken" off (AC-1, AC-3).
MAIL_HEADER = "X-Nextrans-Share-Mail"


def configure() -> None:
    nexteilen.configure(nexteilen.AppConfig(
        app_name="nextrans",
        kinds=(nexteilen.Kind(
            KIND,
            levels=(nexteilen.READ, nexteilen.EDIT),
            guest=True,
            phrase={"de": "die Schublade „{name}“", "en": "the drawer “{name}”", "fr": "le tiroir « {name} »"},
        ),),
        guest_path=lambda kind, token: f"/g/{token}",
    ))


def _id(thing_id: Any) -> int | None:
    text = str(thing_id)
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 18 else None


class TeilenStore:
    """``nexteilen.Store`` inside one session. ``mail`` false: the owner switched the mail to new people off in the
    dialog (the request's ``X-Nextrans-Share-Mail``). ``guests`` true: a drawer offers its link for guests (the app's
    own routes of TRANS-10); false, the module's dialog and routes leave the link out."""

    def __init__(self, db: Session, *, base: str = "", mail: bool = True, guests: bool = False) -> None:
        self.db = db
        self.base = base
        self.mail = mail
        self.guests = guests
        self._post: Any = None

    # --- Things and shares --------------------------------------------------------------------------------------

    def _drawer(self, kind: str, thing_id: Any) -> Drawer | None:
        found = _id(thing_id) if kind == KIND else None
        drawer = self.db.get(Drawer, found) if found is not None else None
        if drawer is None or drawers.is_expired(drawer):
            return None
        owner = self.db.get(Account, drawer.owner_id)
        # A deleted owner's drawers are gone at once (EC-2); a blocked owner's stay shared (EC-14).
        if owner is None or owner.deleted_at is not None:
            return None
        return drawer

    def thing(self, kind: str, thing_id: Any) -> nexteilen.Thing | None:
        drawer = self._drawer(kind, thing_id)
        if drawer is None:
            return None
        return nexteilen.Thing(kind=KIND, id=drawer.id, name=drawer.name, owner=drawer.owner_id,
                               link=LINK.format(id=drawer.id), guest=self.guests)

    def shares(self, kind: str, thing_id: Any) -> list[nexteilen.Share]:
        drawer = self._drawer(kind, thing_id)
        if drawer is None:
            return []
        rows = self.db.scalars(select(DrawerShare).join(Account, Account.id == DrawerShare.account_id)
                               .where(DrawerShare.drawer_id == drawer.id, Account.deleted_at.is_(None))
                               .order_by(DrawerShare.created_at, DrawerShare.id))
        return [nexteilen.Share(account=row.account_id, level=row.level, since=row.created_at) for row in rows
                if row.level in (READ, EDIT)]

    def set_share(self, kind: str, thing_id: Any, account: Any, level: str, change: nexteilen.Change) -> None:
        drawer = self._drawer(kind, thing_id)
        person = _id(account)
        if drawer is None or person is None:
            return
        row = self.db.scalar(select(DrawerShare).where(DrawerShare.drawer_id == drawer.id,
                                                       DrawerShare.account_id == person))
        if row is None:
            self.db.add(DrawerShare(drawer_id=drawer.id, account_id=person, level=level))
            # A new share: the person's devices hear of it once it is saved (nextrans-ios SRV-3), whatever the mail.
            from . import device_push

            device_push.share_made(self.db, drawer.id, person, level, change.by)
        else:
            # "Lesen" counts at once (EC-11): an upload under way ends at its next piece (TRANS-3 EC-10).
            row.level = level
        for listener in SHARE_LISTENERS:
            listener(self.db, drawer.id, person, level)
        logger.info("Drawer shared id=%s with=%s level=%s", drawer.id, person, level)

    def remove_share(self, kind: str, thing_id: Any, account: Any, change: nexteilen.Change) -> None:
        drawer_id = _id(thing_id) if kind == KIND else None
        person = _id(account)
        if drawer_id is None or person is None:
            return
        row = self.db.scalar(select(DrawerShare).where(DrawerShare.drawer_id == drawer_id,
                                                       DrawerShare.account_id == person))
        if row is not None:
            # What the person put in stays (EC-3): the entries keep their ``added_by``.
            self.db.delete(row)
            for listener in SHARE_LISTENERS:
                listener(self.db, drawer_id, person, None)
            logger.info("Drawer share ended id=%s with=%s left=%s", drawer_id, person, change.left)

    # --- People -----------------------------------------------------------------------------------------------

    @staticmethod
    def _person(row: Account) -> nexteilen.Person:
        gone = account_out(row)
        picture = ""
        if row.avatar_at is not None and not gone:
            picture = f"/api/avatars/{row.id}?v={int(row.avatar_at.timestamp())}"
        return nexteilen.Person(id=row.id, name=row.display_name or row.name, picture=picture, blocked=gone)

    def people(self) -> list[nexteilen.Person]:
        return [self._person(row) for row in self.db.scalars(select(Account).where(Account.deleted_at.is_(None)))]

    def person(self, account: Any) -> nexteilen.Person | None:
        found = _id(account)
        row = self.db.get(Account, found) if found is not None else None
        return self._person(row) if row is not None and row.deleted_at is None else None

    def person_by_address(self, address: str) -> nexteilen.Person | None:
        rows = self.db.scalars(select(Account).where(func.lower(Account.email) == address.strip().lower(),
                                                     Account.deleted_at.is_(None))).all()
        return self._person(rows[0]) if len(rows) == 1 else None

    # --- The link for guests: TRANS-10 ------------------------------------------------------------------------

    def _link_row(self, kind: str, thing_id: Any) -> DrawerLink | None:
        found = _id(thing_id) if kind == KIND else None
        if found is None:
            return None
        return self.db.scalar(select(DrawerLink).where(DrawerLink.drawer_id == found))

    @staticmethod
    def _link(row: DrawerLink) -> nexteilen.GuestLink:
        # No day of its own (TRANS-10 AC-8): it holds as long as the drawer, which ``thing`` answers.
        return nexteilen.GuestLink(token_hash=row.token_hash, sealed=row.sealed, since=row.since, by=row.by_id)

    def guest_link(self, kind: str, thing_id: Any) -> nexteilen.GuestLink | None:
        row = self._link_row(kind, thing_id)
        return self._link(row) if row is not None else None

    def save_guest_link(self, kind: str, thing_id: Any, link: nexteilen.GuestLink) -> None:
        """The module's link, one per drawer. The same token again keeps the password and the limit; a new token
        (made anew after revoking, or a new address for one that cannot be read) is a new link with the same
        settings only when it replaces a row (``renew``)."""
        drawer_id = _id(thing_id) if kind == KIND else None
        if drawer_id is None:
            return
        row = self._link_row(kind, drawer_id)
        if row is None:
            self.db.add(DrawerLink(drawer_id=drawer_id, token_hash=link.token_hash, sealed=link.sealed,
                                   since=link.since or utcnow(), by_id=_id(link.by) if link.by is not None else None))
        else:
            row.token_hash, row.sealed = link.token_hash, link.sealed
        self.db.flush()

    def remove_guest_link(self, kind: str, thing_id: Any) -> None:
        row = self._link_row(kind, thing_id)
        if row is not None:
            self.db.execute(update(GuestVisit).where(GuestVisit.link_id == row.id).values(link_id=None))
            self.db.delete(row)
            self.db.flush()

    def guest_link_by_hash(self, token_hash: str) -> tuple[str, Any, nexteilen.GuestLink] | None:
        row = self.db.scalar(select(DrawerLink).where(DrawerLink.token_hash == token_hash))
        return (KIND, row.drawer_id, self._link(row)) if row is not None else None

    def guest_links_allowed(self) -> bool:
        return bool(settings_service.get(self.db, "guest_links"))

    def seal(self, text: str) -> str:
        from ..security import encrypt_secret

        return encrypt_secret(text, "guest-link")

    def unseal(self, sealed: str) -> str:
        from ..security import decrypt_secret

        try:
            return decrypt_secret(sealed, "guest-link") if sealed else ""
        except Exception:  # noqa: BLE001 - sealed with another server's key (a backup of another server)
            return ""

    def time_zone(self, account: Any) -> tzinfo:
        found = _id(account)
        return texts.zone(notices.zone_name(self.db.get(Account, found) if found is not None else None))

    def base_url(self) -> str:
        return self.base

    # --- Mail ---------------------------------------------------------------------------------------------------

    def share_mail(self, account: Any) -> bool:
        """The dialog's "Neuen Personen eine Mail schicken" and the person's own "Wenn jemand etwas mit dir teilt"
        (AC-3, AC-10): both on, or no mail; the share holds either way."""
        if not self.mail:
            return False
        found = _id(account)
        row = self.db.get(Account, found) if found is not None else None
        return row is None or notices.wants(row, "shared")

    def _post_store(self) -> Any:
        from .post_store import PostStore

        self._post = self._post or PostStore(self.db)
        return self._post

    def notify(self, account: Any) -> Any:
        found = _id(account)
        row = self.db.get(Account, found) if found is not None else None
        if account_out(row):
            return None
        return nexpost.app_letters.recipient(self._post_store(), account)

    def send(self, letter: Any) -> None:
        # Without a mail server (EC-9) the letter waits in the outbox like every other; the share holds all the same.
        nexpost.outbox.queue(self._post_store(), letter)

    def commit(self) -> None:
        self.db.commit()
        from . import device_push

        device_push.after_share(self.db)


#: Called inside the share's session with (db, drawer, account, level or None when it ended): TRANS-8 keeps "Neu"
#: and its bundles to the accounts that still see the drawer, the live channel tells the pages.
SHARE_LISTENERS: list[Any] = []


def base_of(request: Request, db: Session) -> str:
    """The public address of the installation, else the one of this request."""
    return settings_service.public_url(db) or str(request.base_url).rstrip("/")


def request_store(request: Request) -> Iterator[TeilenStore]:
    """The dependency of the module's routes: a store over a session of its own, with the server's address and the
    dialog's choice of the mail."""
    from ..db import SessionLocal

    mail = request.headers.get(MAIL_HEADER, "").strip().lower() != "off"
    with SessionLocal() as db:
        yield TeilenStore(db, base=base_of(request, db), mail=mail)


def viewer_of(account: Any) -> nexteilen.Viewer:
    return nexteilen.Viewer(id=account.id, operator=account.role == "operator", language=account.language or "")


# --- What the accounts side asks -------------------------------------------------------------------------------------


def _deleted(db: Session, account_id: int) -> None:
    """An account deleted by the operator takes its own drawers with it at once and for good (EC-2), with their
    shares, links for guests and mailboxes (TRANS-10 EC-5, TRANS-11 EC-12); what it put into other drawers stays there
    ("von gelöschtem Konto" once the account is gone for good)."""
    for drawer_id in list(db.scalars(select(Drawer.id).where(Drawer.owner_id == account_id))):
        drawers.remove(db, drawer_id, commit=False)
    db.commit()


_installed = False


def install() -> None:
    global _installed
    if _installed:
        return
    _installed = True
    from . import account_cleanup

    configure()
    account_cleanup.on_deleted(_deleted)
