"""The widgets of the iPhone and iPad app follow without the app being opened: WidgetKit's own push (iOS 26), through
the shared module geraete (``nexgeraete.WidgetPushes``: when, how often and to whom one goes; the ticket of a device
at ``PUT /api/app/1/widgets/push``). nextrans's own part is here: what its two widgets draw of an account
(``picture``) and that every change is heard of. The rows are ``GeraeteStore``'s (``models.WidgetPush``).

**Every way a drawer changes is heard**, on the session itself (``_flushed``, ``_statement``): whatever writes a drawer,
an entry, a share, a "Neu" or a person. ``live.touch_drawer`` alone would not do: it leaves out what the page that
made the change shows by itself (a new drawer) and a person's new name. What a restored backup brings is told at the
start after it (``WIDGETS.catch_up``).

**Everybody with a widget is noted at every change**: who sees the drawer is not worked out here. ``picture`` decides in
the end, so nobody hears of what their widgets do not show.

**An upload of many files is a few pushes**: the module waits for 20 seconds of calm, two minutes at most, and then
five minutes before the next one to the same account. The pieces of a file on its way change nothing a widget shows.

**An end that merely comes closer is no change**: the time left is worked out on the device, whose timeline knows every
moment it reads otherwise. A drawer whose end has come is gone from the server, with its files; that is one.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any

from sqlalchemy import case, event, func, inspect, select
from sqlalchemy.orm import ORMExecuteState, Session

from .. import acting
from ..models import Account, utcnow
from ..models_drawers import EDIT, FILE, READ, Drawer, DrawerShare, Entry, Unseen
from ..vendor import nexgeraete
from . import blobs, drawers, geraete, notices, texts

logger = logging.getLogger("nextrans.widget_push")

#: Lines the widget "Zuletzt abgelegt" draws at most (the medium one), and "Läuft bald ab".
RECENT_LINES = 3
EXPIRY_LINES = 4
#: Up to where they count (under the app lock, and "heute"): the page of files the app keeps, and the drawers it hands
#: its widget.
COUNTED_FILES = 50
COUNTED_DRAWERS = 6


def _visible(db: Session, account_id: int) -> dict[int, Drawer]:
    """The drawers the account sees, as its list has them (``recent.seen_drawers``), but without tidying them up: a
    look for the widgets writes nothing."""
    now = utcnow()
    found = {drawer.id: drawer
             for drawer in db.scalars(select(Drawer).where(Drawer.owner_id == account_id, drawers.alive(now)))}
    for drawer in db.scalars(select(Drawer).join(DrawerShare, DrawerShare.drawer_id == Drawer.id).where(
            DrawerShare.account_id == account_id, DrawerShare.level.in_((READ, EDIT)), drawers.alive(now))):
        found.setdefault(drawer.id, drawer)
    return found


def _recent(db: Session, account_id: int, seen: dict[int, Drawer]) -> dict[str, Any]:
    """"Zuletzt abgelegt": the newest files with name, picture, "Neu" and drawer, how many there are (the number under
    the app lock), and how many came on the latest day anything did. That day instead of today, so that midnight
    alone changes nothing (the device counts "heute" down by itself)."""
    there = (Entry.drawer_id.in_(list(seen)), Entry.kind == FILE, Entry.missing.is_(False))
    rows = list(db.scalars(select(Entry).where(*there).order_by(Entry.created_at.desc(), Entry.id.desc())
                           .limit(RECENT_LINES)))
    if not rows:
        return {"files": [], "count": 0, "day": []}
    fresh = set(db.scalars(select(Unseen.entry_id).where(Unseen.account_id == account_id,
                                                         Unseen.entry_id.in_([row.id for row in rows]))))
    zone = texts.zone(notices.zone_name(db.get(Account, account_id)))
    midnight = rows[0].created_at.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    that_day = func.sum(case((Entry.created_at >= midnight, 1), else_=0))
    count, day = db.execute(select(func.count(), that_day).select_from(Entry).where(*there)).one()
    files = []
    for row in rows:
        drawer = seen[row.drawer_id]
        files.append([row.id, row.name, blobs.stamp(row.blob), row.id in fresh,
                      drawer.id, drawer.name, drawer.color, drawer.icon])
    return {"files": files, "count": min(int(count), COUNTED_FILES),
            "day": [midnight.date().isoformat(), min(int(day), COUNTED_FILES)]}


def _expiring(db: Session, account_id: int, seen: dict[int, Drawer]) -> dict[str, Any]:
    """"Läuft bald ab": the drawers that run out, the next first, with their end and, for a shared one, whose it is."""
    ending = sorted((drawer for drawer in seen.values() if drawer.expires_at is not None),
                    key=lambda drawer: (drawer.expires_at, drawer.id))
    shown = ending[:EXPIRY_LINES]
    owners = {row.id: row.display_name or row.name for row in db.scalars(select(Account).where(
        Account.id.in_({drawer.owner_id for drawer in shown} - {account_id})))}
    return {"drawers": [[drawer.id, drawer.name, drawer.color, drawer.icon, drawer.expires_at.isoformat(),
                         owners.get(drawer.owner_id, "")] for drawer in shown if drawer.expires_at is not None],
            "count": min(len(ending), COUNTED_DRAWERS)}


def picture(store: geraete.GeraeteStore, account_id: Any) -> dict[str, Any]:
    """What the two widgets of this account draw, and nothing else: not a folder, a size, who put a file in, a pickup,
    a link or a mailbox. The time a drawer has left is not in here, only its end."""
    me = int(account_id)
    seen = _visible(store.db, me)
    return {"recent": _recent(store.db, me, seen), "expiring": _expiring(store.db, me, seen)}


#: The one of this server: its routes come with ``routers/geraete.py``, ``main`` starts its beat.
WIDGETS = nexgeraete.WidgetPushes(geraete.CONFIG, contextmanager(geraete.store), picture, send=geraete.send)


def changed(device_id: Any = None) -> None:
    """Something changed on this server, made on this paired device (``None``: a browser, a guest, the server)."""
    if not WIDGETS.config.relay():
        return
    from ..db import SessionLocal

    with SessionLocal() as db:
        accounts = geraete.GeraeteStore(db).widget_accounts()
    WIDGETS.note(accounts, device_id)


# --- Every change is heard --------------------------------------------------------------------------------------------

_KEY = "widgets_changed"
_WATCHED = (Drawer, Entry, DrawerShare, Unseen)
_TABLES = frozenset(model.__tablename__ for model in (*_WATCHED, Account))
#: Of a person the widgets draw the name; a deleted one's drawers go.
_PERSON = ("name", "display_name", "deleted_at")


def _drawn(session: Session, row: Any) -> bool:
    if isinstance(row, _WATCHED):
        return True
    if not isinstance(row, Account):
        return False
    # An account row is written at every visit (``last_seen_at``): that is no change.
    return row in session.deleted or any(inspect(row).attrs[name].history.has_changes() for name in _PERSON)


@event.listens_for(Session, "after_flush")
def _flushed(session: Session, _context: Any) -> None:
    if _KEY not in session.info and any(
            _drawn(session, row) for rows in (session.new, session.dirty, session.deleted) for row in rows):
        session.info[_KEY] = True


@event.listens_for(Session, "do_orm_execute")
def _statement(state: ORMExecuteState) -> None:
    """A change of many rows at once goes past the objects of the session."""
    if state.is_insert or state.is_update or state.is_delete:
        table = getattr(state.statement, "table", None)
        if getattr(table, "name", None) in _TABLES:
            state.session.info[_KEY] = True


@event.listens_for(Session, "after_commit")
def _committed(session: Session) -> None:
    if session.info.pop(_KEY, None):
        try:
            changed(acting.device_id())
        except Exception:  # the change is saved; a widget never undoes it
            logger.exception("Noting a change for the widgets failed")


@event.listens_for(Session, "after_rollback")
def _rolled_back(session: Session) -> None:
    session.info.pop(_KEY, None)


__all__ = ["WIDGETS", "changed", "picture"]
