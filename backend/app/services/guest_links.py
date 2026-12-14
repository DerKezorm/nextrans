"""The link for guests (TRANS-10): one per drawer, for the whole drawer, as long as the drawer lasts (AC-8).

The link itself is the shared module teilen's (``nexteilen.guest``: making it, its address, revoking, finding it by
its token), kept in ``guest_links`` through ``TeilenStore``. Beside it nextrans keeps what the module does not have
yet: a password and a limit of pickups. Only the owner makes, changes and revokes it (EC-16); the module's own dialog
never offers it (``TeilenStore(guests=False)``), the routes of ``routers/guest_links.py`` do.

A **visit** is one tab of a guest (EC-18): the tab keeps a random key, reloading keeps it, a new tab or a later return
brings none and starts a new visit. A visit counts as one pickup of the link once a first file of it arrived
completely (AC-9, EC-19, ``pickups.by_guest``), however many follow (EC-7). With the limit reached, a visit that has
not counted yet sees "aufgebraucht" (AC-4); one that has goes on.

**A place under the limit.** A visit that has not counted yet and starts a download takes one of the places still
free under the limit for as long as it downloads (``take_place``): counted visits and visits downloading right now
together never pass the limit, so four visits at once with a limit of one bring exactly one file out; the others hear
"aufgebraucht", or "gerade belegt" while the one place is taken. A download that breaks off frees its place at once;
one that stops moving frees it after ``PLACE_IDLE``. The places live in this process only (one worker).

**Who counts.** Every complete download counts, whoever asks for it: the user agent decides nothing (a preview robot
of a messenger fetches only the page, and opening the page never counts, EC-4).
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import clock
from ..errors import error
from ..models import Account, utcnow
from ..models_drawers import OWNER, Drawer, DrawerLink, GuestVisit
from ..security import hash_password
from ..vendor import nexteilen
from . import account_cleanup, cleanup, drawers, expiry, guests, live, sharing

logger = logging.getLogger("nextrans.guest_links")

#: A visit that never picked anything up is forgotten after this long (its tab is long closed).
VISIT_KEEP_DAYS = 7
#: "Höchstens N-mal abholen": the largest N the dialog takes.
LIMIT_MAX = 100_000

#: A download of a visit that moved nothing for this long gives its place under the limit free.
PLACE_IDLE = timedelta(minutes=5)

#: Making the link and the first visit of a tab, one at a time: two clicks, two windows (EC-15).
_making = threading.Lock()
#: Per link the visits downloading right now that have not counted yet: visit id -> [downloads, last step].
_places: dict[int, dict[int, list]] = {}
_places_lock = threading.Lock()


def _share_error(exc: nexteilen.ShareError) -> HTTPException:
    return error(exc.code, exc.message, exc.status)


def row_of(db: Session, drawer_id: int) -> DrawerLink | None:
    return db.scalar(select(DrawerLink).where(DrawerLink.drawer_id == drawer_id))


def picked(db: Session, link: DrawerLink) -> int:
    """How many visits of this link picked something up."""
    return int(db.scalar(select(func.count(GuestVisit.id)).where(GuestVisit.link_id == link.id,
                                                                  GuestVisit.counted_at.is_not(None))) or 0)


def used_up(db: Session, link: DrawerLink, count: int | None = None) -> bool:
    if link.pickup_limit is None:
        return False
    return (picked(db, link) if count is None else count) >= link.pickup_limit


def _address(db: Session, request: Request, link: DrawerLink) -> str | None:
    token = sharing.TeilenStore(db).unseal(link.sealed)
    return f"{guests.base(db, request).rstrip('/')}/g/{token}" if token else None


def state(db: Session, drawer_id: int) -> dict[str, Any] | None:
    """The line in the head of the drawer (AC-9): "Link für Gäste aktiv · 1 von 3 Abholungen"."""
    link = row_of(db, drawer_id)
    if link is None:
        return None
    count = picked(db, link)
    return {"limit": link.pickup_limit, "picked": count, "used_up": used_up(db, link, count),
            "allowed": guests.allowed(db)}


def owner_view(db: Session, request: Request, drawer: Drawer) -> dict[str, Any]:
    """The part "Link für Gäste" of the share dialog (AC-1, AC-11, AC-14)."""
    link = row_of(db, drawer.id)
    shown = None
    if link is not None:
        count = picked(db, link)
        url = _address(db, request, link)
        shown = {"url": url, "readable": url is not None, "password": bool(link.password_hash),
                 "limit": link.pickup_limit, "picked": count, "used_up": used_up(db, link, count),
                 # Its own time in a drawer that stays (TRANS-14 AC-15); None: as long as the drawer.
                 "until": link.until.isoformat() if link.until is not None else None}
    return {"allowed": guests.allowed(db), "https": guests.https_ok(db, request), "link": shown}


def _owned(db: Session, drawer_id: int, account: Account) -> Drawer:
    drawer, _level = drawers.reach(db, drawer_id, account.id, OWNER)
    return drawer


def create(db: Session, request: Request, account: Account, drawer_id: int) -> None:
    """"Link erstellen": the drawer's link, or the one it has (a second click, a second window: EC-15)."""
    drawer = _owned(db, drawer_id, account)
    guests.may_make(db, request)
    store = sharing.TeilenStore(db, guests=True)
    with _making:
        try:
            nexteilen.guest.set_link(store, sharing.viewer_of(account), sharing.KIND, drawer_id, None)
            db.flush()
            link = row_of(db, drawer_id)
            if link is not None and drawers.stays(drawer) and link.until is None:
                # In a drawer that stays the link holds 30 days from now (TRANS-14 AC-15).
                from . import content

                link.until = content.guest_until(db, drawer)
            live.touch_drawer(db, drawer_id)
            db.commit()
        except nexteilen.ShareError as exc:
            db.rollback()
            raise _share_error(exc) from exc
        except IntegrityError:
            db.rollback()
    logger.info("Link for guests made drawer=%s", drawer_id)


def extend(db: Session, account: Account, drawer_id: int, days: object) -> None:
    """"Verlängern" of the link of a drawer that stays (TRANS-14 AC-15): ``days`` from now, owner only (EC-9)."""
    from . import content

    drawer = _owned(db, drawer_id, account)
    content.extend_guest(db, drawer, row_of(db, drawer_id), days)


def lapse(db: Session, link: DrawerLink) -> None:
    """The link's own time came (TRANS-14 AC-17): it goes like a revoked one, and its address says "abgelaufen"."""
    from . import content

    drawer_id = link.drawer_id
    content.remember_lapsed(db, link.token_hash)
    db.delete(link)
    live.touch_drawer(db, drawer_id)
    db.commit()
    logger.info("Link for guests ran out drawer=%s", drawer_id)


def revoke(db: Session, account: Account, drawer_id: int) -> None:
    """"Link widerrufen" (AC-5): the address stops at once; a new link gets a new one (EC-6)."""
    _owned(db, drawer_id, account)
    store = sharing.TeilenStore(db, guests=True)
    try:
        nexteilen.guest.revoke(store, sharing.viewer_of(account), sharing.KIND, drawer_id)
    except nexteilen.ShareError as exc:
        db.rollback()
        raise _share_error(exc) from exc
    live.touch_drawer(db, drawer_id)
    db.commit()
    logger.info("Link for guests revoked drawer=%s", drawer_id)


_UNSET: Any = object()


def change(db: Session, account: Account, drawer_id: int, *, password: Any = _UNSET, limit: Any = _UNSET) -> None:
    """"Mit Passwort" and "Höchstens N-mal abholen", at once (AC-13): None takes it away. An empty password or a limit
    that is no whole number from 1 is refused (EC-12)."""
    _owned(db, drawer_id, account)
    link = row_of(db, drawer_id)
    if link is None:
        raise error("not_found", "Not found.", 404)
    if password is not _UNSET:
        if password is None:
            link.password_hash, link.password_mark = "", ""
        else:
            if not isinstance(password, str) or not password.strip() or len(password) > guests.PASSWORD_MAX:
                raise error("invalid_input", "The input is not valid.", 422, fields=["password"])
            link.password_hash, link.password_mark = hash_password(password), guests.new_mark()
    if limit is not _UNSET:
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or not
                                  1 <= limit <= LIMIT_MAX):
            raise error("invalid_input", "The input is not valid.", 422, fields=["limit"])
        link.pickup_limit = limit
    live.touch_drawer(db, drawer_id)
    db.commit()


# --- The guest's side -------------------------------------------------------------------------------------------------


@dataclass
class Opened:
    drawer: Drawer
    link: DrawerLink
    owner: Account


def find(db: Session, token: str) -> Opened:
    """The drawer behind a guest's address while the link holds; otherwise "abgelaufen" (EC-2) or "gilt nicht mehr"
    (EC-5, AC-5, AC-11), never with the drawer's name."""
    found = nexteilen.guest.find(sharing.TeilenStore(db, guests=True), token) if token else None
    if found is None:
        hashed = guests.token_hash(token) if token and len(token) <= 100 else ""
        row = db.scalar(select(DrawerLink).where(DrawerLink.token_hash == hashed)) if hashed else None
        drawer = db.get(Drawer, row.drawer_id) if row is not None else None
        if drawer is not None and drawers.is_expired(drawer) and guests.allowed(db):
            raise guests.expired()
        raise guests.gone(db, token)
    thing, _link = found
    drawer = db.get(Drawer, thing.id)
    link = row_of(db, thing.id)
    owner = db.get(Account, drawer.owner_id) if drawer is not None else None
    if drawer is None or link is None or owner is None:
        raise guests.gone(db, token)
    if drawers.stays(drawer):
        from . import content

        if content.is_over(link):
            # Its own time came this minute, before the round (TRANS-14 AC-17).
            lapse(db, link)
            raise guests.expired()
        content.sweep_drawer(db, drawer)
    return Opened(drawer=drawer, link=link, owner=owner)


def _passed(visit: GuestVisit, link: DrawerLink) -> bool:
    return not link.password_hash or visit.pass_mark == link.password_mark


def visit_of(db: Session, opened: Opened, key: str) -> GuestVisit | None:
    """The tab's visit of this link, while it may see the page (the password it gave still the link's)."""
    if not key:
        return None
    visit = db.scalar(select(GuestVisit).where(GuestVisit.key == guests.key_hash(key)))
    if visit is None or visit.link_id != opened.link.id or not _passed(visit, opened.link):
        return None
    return visit


def visit_by_ticket(db: Session, opened: Opened, raw: object) -> GuestVisit | None:
    """The visit a ticket of an address names (``guests.ticket``), on the same terms as by its key."""
    visit_id = guests.ticket_visit(raw)
    visit = db.get(GuestVisit, visit_id) if visit_id is not None else None
    if visit is None or visit.link_id != opened.link.id or not _passed(visit, opened.link):
        return None
    return visit


def _used_up(db: Session, opened: Opened) -> HTTPException:
    return error("guest_used_up", "This link was used up.", 410, name=opened.drawer.name,
                 owner=drawers.person(opened.owner), limit=opened.link.pickup_limit)


def visit(db: Session, request: Request, opened: Opened, key: str, password: object) -> tuple[GuestVisit, str]:
    """Opening the page (AC-2 to AC-4): the tab's visit and its key. Without the password, or with a wrong one, 401;
    with the limit reached and nothing picked up in this visit yet, 410 ``guest_used_up``."""
    link = opened.link
    found = db.scalar(select(GuestVisit).where(GuestVisit.key == guests.key_hash(key))) if key else None
    if found is not None and found.link_id != link.id:
        found, key = None, ""
    if link.password_hash and (found is None or not _passed(found, link)):
        if password is None or password == "":
            raise error("guest_password", "This link has a password.", 401, owner=drawers.person(opened.owner))
        guests.check_password(request, "link", link.id, link.password_hash, password)
    if (found is None or found.counted_at is None) and used_up(db, link):
        raise _used_up(db, opened)
    with _making:
        if found is None:
            key = guests.new_key()
            found = GuestVisit(drawer_id=opened.drawer.id, key=guests.key_hash(key), link_id=link.id)
            db.add(found)
        found.pass_mark = link.password_mark
        db.commit()
    return found, key


def may_download(db: Session, opened: Opened, found: GuestVisit | None) -> GuestVisit:
    """The visit a download belongs to: one that has the page; with the limit reached, only one that counted already
    (EC-7)."""
    if found is None:
        raise error("guest_visit", "Open the page of the link first.", 403)
    if found.counted_at is None and used_up(db, opened.link):
        raise _used_up(db, opened)
    return found


@dataclass
class Place:
    """A visit's place under the limit while one of its downloads runs; ``link_id`` None: it needs none."""

    link_id: int | None
    visit_id: int
    _left: bool = field(default=False, repr=False)

    def step(self) -> None:
        if self.link_id is None:
            return
        with _places_lock:
            held = _places.get(self.link_id, {}).get(self.visit_id)
            if held is not None:
                held[1] = clock.now()

    def leave(self) -> None:
        if self.link_id is None or self._left:
            return
        self._left = True
        with _places_lock:
            held = _places.get(self.link_id, {})
            mine = held.get(self.visit_id)
            if mine is not None:
                mine[0] -= 1
                if mine[0] <= 0:
                    del held[self.visit_id]
            if not held:
                _places.pop(self.link_id, None)


def _busy(db: Session, opened: Opened) -> HTTPException:
    return error("guest_busy", "Someone is downloading over this link right now.", 409,
                 limit=opened.link.pickup_limit)


def _held(link_id: int, now: datetime) -> dict[int, list]:
    held = _places.setdefault(link_id, {})
    for visit_id in [key for key, (_count, at) in held.items() if now - at > PLACE_IDLE]:
        del held[visit_id]
    return held


def _check_place(db: Session, opened: Opened, visit: GuestVisit, *, take: bool) -> Place:
    link = opened.link
    if visit.counted_at is not None or link.pickup_limit is None:
        return Place(None, visit.id)
    now = clock.now()
    with _places_lock:
        held = _held(link.id, now)
        if visit.id not in held:
            count = picked(db, link)
            if count >= link.pickup_limit:
                raise _used_up(db, opened)
            if count + len(held) >= link.pickup_limit:
                raise _busy(db, opened)
            if not take:
                return Place(None, visit.id)
            held[visit.id] = [0, now]
        if not take:
            return Place(None, visit.id)
        held[visit.id][0] += 1
        held[visit.id][1] = now
    return Place(link.id, visit.id)


def take_place(db: Session, opened: Opened, visit: GuestVisit) -> Place:
    """A download of the visit starts: a place under the limit for a visit that has not counted yet (410
    ``guest_used_up`` when the limit is reached, 409 ``guest_busy`` while the places left are taken by others)."""
    return _check_place(db, opened, visit, take=True)


def may_start(db: Session, opened: Opened, visit: GuestVisit) -> None:
    """What ``take_place`` would answer now, without taking anything: for the page before it starts a download."""
    _check_place(db, opened, visit, take=False)


def forget_places() -> None:
    with _places_lock:
        _places.clear()


def picked_up(visit_id: int, files: list[int], folders: list[int]) -> None:
    """A download of a guest arrived completely: the visit's pickup."""
    from ..db import SessionLocal
    from . import pickups

    with SessionLocal() as db:
        found = db.get(GuestVisit, visit_id)
        if found is None:
            return
        pickups.by_guest(db, found, files, folders)


def view(db: Session, opened: Opened, visit: GuestVisit) -> dict[str, Any]:
    """What the page shows (AC-2, EC-3): never who put what in, never a pickup of anybody."""
    from . import entries

    drawer, link = opened.drawer, opened.link
    rows = [{key: row[key] for key in ("id", "parent_id", "kind", "name", "size", "created_at", "missing", "stamp")}
            for row in entries.tree_view(db, drawer.id)]
    count = picked(db, link)
    return {
        "name": drawer.name,
        "owner": drawers.person(opened.owner),
        # "Abholbar bis": in a drawer that stays the link's own time, never that of the contents (TRANS-14 AC-18).
        "expires_at": (link.until or drawer.expires_at or utcnow()).isoformat(),
        "limit": link.pickup_limit,
        "picked": count,
        "counted": visit.counted_at is not None,
        "entries": rows,
    }


# --- What else asks -------------------------------------------------------------------------------------------------


def _has_link(db: Session, drawer_id: int) -> bool:
    return row_of(db, drawer_id) is not None


def _tokens(db: Session, drawer_id: int) -> list[str]:
    link = row_of(db, drawer_id)
    return [link.token_hash] if link is not None else []


def _counts(db: Session, account_id: int) -> account_cleanup.Counts:
    now = utcnow()
    found = db.scalar(select(func.count(DrawerLink.id)).join(Drawer, Drawer.id == DrawerLink.drawer_id)
                      .where(Drawer.owner_id == account_id, drawers.alive(now)))
    return account_cleanup.Counts(guest_links=int(found or 0))


def sweep_visits() -> None:
    """Visits that never picked anything up go after a week: their tab is long closed."""
    from datetime import timedelta

    from ..db import SessionLocal

    with SessionLocal() as db:
        db.execute(delete(GuestVisit).where(GuestVisit.counted_at.is_(None),
                                            GuestVisit.started_at < utcnow() - timedelta(days=VISIT_KEEP_DAYS)))
        db.commit()


def install() -> None:
    expiry.GUEST_LINK_CHECKS.append(_has_link)
    guests.TOKEN_SOURCES.append(_tokens)
    account_cleanup.register_counter(_counts)


install()
cleanup.register("guest-visits", sweep_visits, every=6 * 3600)
