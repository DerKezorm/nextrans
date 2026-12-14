"""What one account sees of a drawer: its head (name, look, expiry, "Neu", who else has it, link and mailbox) and its
entries with "Neu" and who picked them up. ``GET /api/drawers/{id}`` answers both at once; the changes since an anchor
(SRV-7, ``services/changes.py``) answer the head and only the entries that changed."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Account
from ..models_drawers import EDIT, FILE, OWNER, Drawer, Entry
from . import drawers, entries, expiry, guest_links, mailboxes, news, pickups


def head(db: Session, drawer: Drawer, level: str, account_id: int,
         tree: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The drawer as the head of its page shows it. ``tree`` (all its entries, ``entries.tree_view``) is marked with
    ``new``; without it the counts come from the database."""
    owner = db.get(Account, drawer.owner_id)
    if tree is not None:
        files = [row for row in tree if row["kind"] == FILE]
        contents = (len(files), sum(row["size"] for row in files if not row["missing"]))
        fresh = news.summary(db, account_id, drawer.id, tree)
    else:
        contents = drawers.contents_of(db, drawer.id)
        unseen = list(db.scalars(select(Entry).where(Entry.id.in_(news.new_ids(db, account_id, drawer.id)))))
        fresh = news.summary(db, account_id, drawer.id, entries.rows_view(db, unseen))
    shared = expiry.people(db, drawer.id) if level == OWNER else []
    return {
        **drawers.view(drawer, level, owner, contents),
        # What is new for the one asking (TRANS-8 AC-1, AC-6): the bar with how many and from whom (``None``: a deleted
        # account). ``new`` is the count, as in the list of the sidebar.
        "new": fresh["count"],
        "new_by": fresh["people"],
        # Who else has it, for its owner only (the people it is shared with see only the owner and
        # their own level): the head ("Ben kann bearbeiten") and the sentence of "Verlängern" (TRANS-6 AC-2).
        "people": [person["name"] for person in shared] if level == OWNER else [],
        "access": shared if level == OWNER else [],
        # Whether a link for guests exists, for the owner only: the people it is shared with see nothing (TRANS-7).
        "guest_link": expiry.has_guest_link(db, drawer.id) if level == OWNER else False,
        # The head's line "Link für Gäste aktiv · 1 von 3 Abholungen" (TRANS-10 AC-9), for the owner only (EC-16).
        "guest_link_state": guest_links.state(db, drawer.id) if level == OWNER else None,
        "mailbox_state": mailboxes.state(db, drawer.id) if level == OWNER else None,
    }


def mark(db: Session, drawer_id: int, level: str, account_id: int, rows: list[dict[str, Any]], *,
         whole: bool) -> list[dict[str, Any]]:
    """Entries of ``rows_view`` with "Neu" for the one asking and, for the owner and "Bearbeiten" only, who picked them
    up (TRANS-9 AC-5, AC-6; never for "Lesen", AC-7). ``whole``: ``rows`` are all of the drawer."""
    fresh = news.new_ids(db, account_id, drawer_id)
    for row in rows:
        row["new"] = row["id"] in fresh
    if level in (OWNER, EDIT):
        picked = pickups.column(db, drawer_id, None if whole else [row["id"] for row in rows])
        for row in rows:
            row["picked"] = picked.get(row["id"], {"people": [], "guests": 0, "zip": False})
    return rows


def one(db: Session, drawer: Drawer, level: str, account_id: int) -> dict[str, Any]:
    """``GET /api/drawers/{id}``: the head, every entry, the limits and, for the owner, the room it takes."""
    tree = entries.tree_view(db, drawer.id)
    found = head(db, drawer, level, account_id, tree)
    mark(db, drawer.id, level, account_id, tree, whole=True)
    return {
        **found,
        "entries": tree,
        "limits": drawers.limits_view(drawers.limits(db), db),
        # The owner's room (TRANS-3 AC-8): what the line under the drop zone and the check before uploading need; for
        # the owner only, the people it is shared with never learn how much the owner keeps (TRANS-7). The server
        # checks their uploads all the same.
        "room_used": drawers.room_used(db, drawer.owner_id) if level == OWNER else None,
    }
