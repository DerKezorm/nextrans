"""What lies in a drawer (TRANS-3, TRANS-4): folders and files, their names, moving and deleting them.

Names are unique in their folder without regard to case. Something new that meets a name already there keeps both:
the new one gets " (2)", then " (3)" (TRANS-3 EC-1, EC-8, EC-9), also when two people finish at the same moment
(EC-6: the unique index decides, the second takes the next number). Renaming onto a name already there is refused
(TRANS-4 EC-8); moving onto one numbers the moved entry (EC-9).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..errors import error
from ..models import Account
from ..models_drawers import FILE, FOLDER, Entry
from . import backup_hooks, blobs, live
from .drawers import ENTRY_NAME_MAX, clean_name, fold, person

#: How many numbers a name tries before it gives up (nobody puts a thousand "Foto.jpg" into one folder).
MAX_NUMBER = 10000


def numbered(name: str, number: int, *, kind: str) -> str:
    """ "Foto.jpg" as the second: "Foto (2).jpg"; a folder or a name without an extension: "Fotos (2)"."""
    if number <= 1:
        return name
    if kind == FILE:
        dot = name.rfind(".")
        if dot > 0:
            return f"{name[:dot]} ({number}){name[dot:]}"
    return f"{name} ({number})"


def _taken(db: Session, drawer_id: int, parent_id: int | None) -> set[str]:
    return set(db.scalars(select(Entry.name_fold).where(Entry.drawer_id == drawer_id,
                                                        Entry.parent_key == (parent_id or 0))))


#: Called with every file once it is in (TRANS-8: "Neu" and the bundled mail, ``services/news.py``).
FILE_IN: list[Any] = []


def insert(db: Session, entry: Entry) -> Entry:
    """Adds ``entry`` under the first free number of its name and commits; answers it."""
    wanted = entry.name
    entry.parent_key = entry.parent_id or 0
    taken = _taken(db, entry.drawer_id, entry.parent_id)
    number = 1
    while number <= MAX_NUMBER:
        name = numbered(wanted, number, kind=entry.kind)
        number += 1
        if fold(name) in taken or len(name) > ENTRY_NAME_MAX:
            continue
        entry.name, entry.name_fold = name, fold(name)
        db.add(entry)
        live.touch_drawer(db, entry.drawer_id)
        try:
            db.commit()
        except IntegrityError:
            # Somebody else took the name a moment ago (EC-6): the next number.
            db.rollback()
            taken = _taken(db, entry.drawer_id, entry.parent_id)
            continue
        if entry.kind == FILE:
            for listener in FILE_IN:
                listener(db, entry)
        return entry
    raise error("name_taken_entry", "This name is already taken here.", 409)


def folder_of(db: Session, drawer_id: int, folder_id: int | None) -> Entry | None:
    """The folder ``folder_id`` of the drawer (None: the top); "not found" for anything else."""
    if folder_id is None:
        return None
    found = db.get(Entry, folder_id)
    if found is None or found.drawer_id != drawer_id or found.kind != FOLDER:
        raise error("folder_gone", "The folder is no longer there.", 404)
    return found


def new_folder(db: Session, drawer_id: int, parent_id: int | None, name: object, account: Account) -> Entry:
    folder_of(db, drawer_id, parent_id)
    text = clean_name(name, limit=ENTRY_NAME_MAX)
    return insert(db, Entry(drawer_id=drawer_id, parent_id=parent_id, kind=FOLDER, name=text, added_by=account.id))


# --- The tree ---------------------------------------------------------------------------------------------------------


def all_of(db: Session, drawer_id: int) -> list[Entry]:
    return list(db.scalars(select(Entry).where(Entry.drawer_id == drawer_id).order_by(Entry.id)))


def tree_view(db: Session, drawer_id: int) -> list[dict[str, Any]]:
    """Every entry of the drawer, flat, with who put it in: the page builds folders, sizes, search and order from it
    (2,000 photos are one answer, not 2,000 questions; TRANS-4 EC-1)."""
    return rows_view(db, all_of(db, drawer_id))


def rows_view(db: Session, rows: list[Entry]) -> list[dict[str, Any]]:
    """These entries as ``tree_view`` gives them (a part of a drawer: what changed since an anchor, SRV-7)."""
    people = {row.id: row for row in db.scalars(select(Account).where(
        Account.id.in_({row.added_by for row in rows if row.added_by is not None})))}
    return [{
        "id": row.id,
        "parent_id": row.parent_id,
        "kind": row.kind,
        "name": row.name,
        "size": row.size,
        "created_at": row.created_at.isoformat(),
        # None: the account is gone for good ("von gelöschtem Konto"); "gone" in it: deleted, within its 30 days.
        "added_by": person(people.get(row.added_by)) if row.added_by is not None else None,
        "missing": row.missing,
        # Goes into the addresses of its pictures (``blobs.stamp``).
        "stamp": blobs.stamp(row.blob),
        # Dropped by a guest through the mailbox (TRANS-11 AC-5): "von <Name> über Briefkasten".
        "via_mailbox": row.via_mailbox,
        "guest_name": row.guest_name,
    } for row in rows]


def _children(rows: Iterable[Entry]) -> dict[int, list[Entry]]:
    found: dict[int, list[Entry]] = {}
    for row in rows:
        found.setdefault(row.parent_key, []).append(row)
    return found


def below(db: Session, drawer_id: int, ids: Iterable[int]) -> list[Entry]:
    """The entries ``ids`` of the drawer and everything inside them; an id of another drawer is "not found"."""
    rows = all_of(db, drawer_id)
    by_id = {row.id: row for row in rows}
    children = _children(rows)
    picked: dict[int, Entry] = {}
    stack = []
    for entry_id in ids:
        if entry_id not in by_id:
            raise error("not_found", "Not found.", 404)
        stack.append(by_id[entry_id])
    while stack:
        row = stack.pop()
        if row.id in picked:
            continue
        picked[row.id] = row
        if row.kind == FOLDER:
            stack.extend(children.get(row.id, []))
    return list(picked.values())


# --- Changing ---------------------------------------------------------------------------------------------------------


def entry_of(db: Session, drawer_id: int, entry_id: int) -> Entry:
    found = db.get(Entry, entry_id)
    if found is None or found.drawer_id != drawer_id:
        raise error("not_found", "Not found.", 404)
    return found


def rename(db: Session, entry: Entry, name: object) -> Entry:
    text = clean_name(name, limit=ENTRY_NAME_MAX)
    if text == entry.name:
        return entry
    taken = _taken(db, entry.drawer_id, entry.parent_id) - {entry.name_fold}
    if fold(text) in taken:
        raise error("name_taken_entry", "This name is already taken here.", 409)
    entry.name, entry.name_fold = text, fold(text)
    live.touch_drawer(db, entry.drawer_id)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise error("name_taken_entry", "This name is already taken here.", 409) from exc
    return entry


def move(db: Session, drawer_id: int, ids: list[int], target_id: int | None) -> int:
    """Into another folder of the same drawer (TRANS-4 AC-11); never a folder into itself or below itself (EC-5).
    A name already taken there gets a number (EC-9). Answers how many moved."""
    target = folder_of(db, drawer_id, target_id)
    rows = [entry_of(db, drawer_id, entry_id) for entry_id in dict.fromkeys(ids)]
    if target is not None:
        inside = {row.id for row in below(db, drawer_id, [row.id for row in rows if row.kind == FOLDER])}
        if target.id in inside:
            raise error("move_into_itself", "A folder cannot go into itself.", 409)
    moved = 0
    for row in rows:
        if row.parent_id == target_id:
            continue
        _place(db, drawer_id, row.id, target_id)
        moved += 1
    return moved


def _place(db: Session, drawer_id: int, entry_id: int, target_id: int | None) -> None:
    """One entry into ``target_id`` under the first free number of its name."""
    for _attempt in range(5):
        row = entry_of(db, drawer_id, entry_id)
        taken = _taken(db, drawer_id, target_id)
        number = 1
        name = row.name
        while fold(name) in taken or len(name) > ENTRY_NAME_MAX:
            number += 1
            if number > MAX_NUMBER:
                raise error("name_taken_entry", "This name is already taken here.", 409)
            name = numbered(row.name, number, kind=row.kind)
        row.parent_id, row.parent_key, row.name, row.name_fold = target_id, target_id or 0, name, fold(name)
        live.touch_drawer(db, drawer_id)
        try:
            db.commit()
            return
        except IntegrityError:
            # Somebody took the name a moment ago: look again.
            db.rollback()
    raise error("name_taken_entry", "This name is already taken here.", 409)


def remove(db: Session, drawer_id: int, ids: list[int]) -> int:
    """Gone for good, for everybody (TRANS-4 AC-5); a download in progress runs to its end (EC-2)."""
    rows = below(db, drawer_id, ids)
    gone = [row.blob for row in rows if row.blob]
    db.execute(delete(Entry).where(Entry.id.in_([row.id for row in rows])))
    live.touch_drawer(db, drawer_id)
    db.commit()
    blobs.discard(gone)
    return len(rows)


# --- After a restore --------------------------------------------------------------------------------------------------


@backup_hooks.after_restore_step
def _mark_missing(connection: sqlite3.Connection, files: Path) -> None:
    """A backup holds no file (TRANS-1 AC-5): an entry whose file is not on this server stays and says "Datei fehlt"
    (TRANS-1 EC-1, TRANS-4 EC-6); one whose file is there again counts again."""
    try:
        rows = connection.execute("SELECT id, blob, size FROM entries WHERE kind = 'file'").fetchall()
    except sqlite3.DatabaseError:
        return
    for entry_id, blob, size in rows:
        # An empty file has no bytes to miss: it is there with its row (TRANS-4).
        there = (not blob and not size) or (bool(blob) and (files / "blobs" / str(blob)[:2] / str(blob)).is_file())
        connection.execute("UPDATE entries SET missing = ? WHERE id = ?", (0 if there else 1, entry_id))


@backup_hooks.keep_out
def _no_uploads(copy: sqlite3.Connection) -> None:
    """A file on its way in is no part of a backup: its bytes are not in it, so the row would lead nowhere."""
    copy.execute("DELETE FROM uploads")

