"""Telling open pages that something changed (TRANS-8 AC-9, EC-3: new files, "Neu", the count and the bar show
without a reload).

The same way as nextime (its ``services/live.py``; no shared module has one): a change to a drawer notes the accounts
that see it on the database session; once the session commits, every open page of those accounts hears "changed"
over its stream (``routers/live.py``, Server-Sent Events) and asks again. Nothing about the change travels, only that
there was one. A rolled-back change tells nobody.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from ..models_drawers import Drawer, DrawerShare

logger = logging.getLogger("nextrans.live")

_KEY = "live_accounts"
#: Who else hears which accounts a committed change touched (nextrans-ios SRV-3: the silent nudge to their devices).
#: Called after the commit with the set of account ids; it must be quick and never fail the commit.
CHANGE_LISTENERS: list[Callable[[set[int]], None]] = []
_lock = threading.Lock()
#: Per account the queues of its open pages, each with the loop it lives in.
_listeners: dict[int, set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[str]]]] = {}


def subscribe(account_id: int) -> tuple[asyncio.AbstractEventLoop, asyncio.Queue[str]]:
    entry = (asyncio.get_running_loop(), asyncio.Queue(maxsize=8))
    with _lock:
        _listeners.setdefault(account_id, set()).add(entry)
    return entry


def unsubscribe(account_id: int, entry: tuple[asyncio.AbstractEventLoop, asyncio.Queue[str]]) -> None:
    with _lock:
        found = _listeners.get(account_id)
        if found is not None:
            found.discard(entry)
            if not found:
                _listeners.pop(account_id, None)


def listening(account_id: int) -> int:
    with _lock:
        return len(_listeners.get(account_id, ()))


def _put(queue: asyncio.Queue[str], message: str) -> None:
    if not queue.full():
        queue.put_nowait(message)


def notify(account_ids: set[int], message: str = "changed") -> None:
    with _lock:
        targets = [entry for account_id in account_ids for entry in _listeners.get(account_id, ())]
    for loop, queue in targets:
        try:
            loop.call_soon_threadsafe(_put, queue, message)
        except RuntimeError:  # the loop of a page that went away
            continue


def touch_accounts(db: Session, account_ids: set[int]) -> None:
    """These accounts hear of a change once ``db`` commits."""
    db.info.setdefault(_KEY, set()).update(account_ids)


def touch_drawer(db: Session, drawer_id: int) -> None:
    """Everybody who sees this drawer (its owner and the accounts it is shared with) hears of the change."""
    owner = db.scalar(select(Drawer.owner_id).where(Drawer.id == drawer_id))
    shared = set(db.scalars(select(DrawerShare.account_id).where(DrawerShare.drawer_id == drawer_id)))
    touch_accounts(db, ({owner} if owner is not None else set()) | shared)


@event.listens_for(Session, "after_commit")
def _after_commit(session: Session) -> None:
    accounts = session.info.pop(_KEY, None)
    if accounts:
        notify(set(accounts))
        for listener in CHANGE_LISTENERS:
            try:
                listener(set(accounts))
            except Exception:
                logger.exception("A listener of changes failed")


@event.listens_for(Session, "after_rollback")
def _after_rollback(session: Session) -> None:
    session.info.pop(_KEY, None)


def forget() -> None:
    """For the tests."""
    with _lock:
        _listeners.clear()
