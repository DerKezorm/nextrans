"""Who picked up what (TRANS-9), and the bundled mail about first pickups.

* **What counts** (AC-4, EC-1, EC-4): only a download that arrived completely, a file alone or in a ZIP; the routes of
  ``routers/downloads.py`` call ``by_account`` once their last byte went out. A preview never counts (TRANS-5 AC-7),
  nor a download that broke off. A folder that came as a ZIP carries a row of its own (AC-6).
* **Who counts** (EC-3, EC-12): never the owner of the drawer, never whoever put the file in. One row per account and
  file with the last time (EC-13); a guest over the link gets one row per visit (``by_guest``, called by TRANS-10).
* **What stays** (EC-14, EC-15): rows outlive the end of a share; an account gone for good leaves its rows without a
  name ("gelöschtes Konto"). Rows go with their file (EC-10) and come back with a backup, as they are in the database.
* **The mail** (AC-3, EC-5, EC-6, EC-17): the first pickup of a file opens a window of 15 minutes for its drawer (as
  TRANS-8 does for new files); when it ends, the owner gets one mail with the files picked up for the first time, if
  the switch "Jemand hat etwas abgeholt" is on. A later pickup of the same file makes no new mail. A window that ended
  while the server was off mails when it is on again, as long as the drawer is there.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from ..models import Account, utcnow
from ..models_drawers import FILE, FOLDER, Drawer, Entry, GuestVisit, Pickup, PickupBundle, PickupNotice
from ..security import account_out
from ..vendor import nexpost
from . import cleanup, device_push, drawers, entries, live, notices, settings_service, texts
from .post_store import PostStore

logger = logging.getLogger("nextrans.pickups")

#: The window of the bundled mail (AC-3), as for new files (TRANS-8).
WINDOW = timedelta(minutes=15)
#: The most lines the mail lists; then "und n weitere" (AC-3).
MOST_LINES = 20


# --- Recording --------------------------------------------------------------------------------------------------------


def _first_pickups(db: Session, entry_ids: list[int]) -> set[int]:
    """Of these files, those nobody picked up before."""
    if not entry_ids:
        return set()
    before = set(db.scalars(select(Pickup.entry_id).where(Pickup.entry_id.in_(entry_ids))))
    return set(entry_ids) - before


def _notice(db: Session, drawer_id: int, entry_ids: Iterable[int], account_id: int | None, guest: bool,
            now: datetime) -> None:
    """The files picked up for the first time join their drawer's open window, or open the next one."""
    ids = sorted(set(entry_ids))
    if not ids:
        return
    bundle = db.scalar(select(PickupBundle).where(PickupBundle.drawer_id == drawer_id,
                                                  PickupBundle.opened_at > now - WINDOW)
                       .order_by(PickupBundle.opened_at.desc()).limit(1))
    if bundle is None:
        bundle = PickupBundle(drawer_id=drawer_id, opened_at=now)
        db.add(bundle)
        db.flush()
    for entry_id in ids:
        # Two downloads finishing at the same moment (EC-8): the first notice stays, the second is no new one.
        db.execute(insert(PickupNotice).values(bundle_id=bundle.id, entry_id=entry_id, account_id=account_id,
                                               guest=guest).on_conflict_do_nothing(index_elements=["entry_id"]))


def _record(db: Session, drawer: Drawer, files: list[Entry], folders: list[Entry], *, account_id: int | None,
            visit_id: int | None) -> int:
    now = utcnow()
    guest = visit_id is not None
    first = _first_pickups(db, [row.id for row in files])
    target = ["entry_id", "visit_id"] if guest else ["entry_id", "account_id"]
    for row, as_zip in [(row, False) for row in files] + [(row, True) for row in folders]:
        values = {"drawer_id": drawer.id, "entry_id": row.id, "account_id": None if guest else account_id,
                  "guest": guest, "visit_id": visit_id, "as_zip": as_zip, "at": now}
        db.execute(insert(Pickup).values(**values).on_conflict_do_update(
            index_elements=target, set_={"at": now, "as_zip": as_zip}))
    _notice(db, drawer.id, first, None if guest else account_id, guest, now)
    if files or folders:
        live.touch_drawer(db, drawer.id)
    db.commit()
    return len(files) + len(folders)


def _alive(db: Session, drawer_id: int, file_ids: Iterable[int], folder_ids: Iterable[int]) -> tuple[
        Drawer | None, list[Entry], list[Entry]]:
    """The drawer and those of the entries still in it: a file deleted while it was downloaded leaves no pickup
    behind (EC-10), and a drawer that ran out meanwhile takes none."""
    drawer = db.get(Drawer, drawer_id)
    if drawer is None or drawers.is_expired(drawer):
        return None, [], []
    wanted = set(file_ids) | set(folder_ids)
    if not wanted:
        return drawer, [], []
    rows = {row.id: row for row in db.scalars(select(Entry).where(Entry.drawer_id == drawer_id,
                                                                  Entry.id.in_(wanted)))}
    files = [rows[key] for key in dict.fromkeys(file_ids) if key in rows and rows[key].kind == FILE]
    folders = [rows[key] for key in dict.fromkeys(folder_ids) if key in rows and rows[key].kind == FOLDER]
    return drawer, files, folders


def by_account(drawer_id: int, account_id: int, file_ids: Iterable[int], folder_ids: Iterable[int] = ()) -> int:
    """A download of the account arrived completely: its files, and the folders that came as a ZIP. The owner of the
    drawer and whoever put an entry in do not count (EC-3, EC-12). Answers how many rows it wrote."""
    from ..db import SessionLocal

    with SessionLocal() as db:
        drawer, files, folders = _alive(db, drawer_id, file_ids, folder_ids)
        if drawer is None or drawer.owner_id == account_id:
            return 0
        files = [row for row in files if row.added_by != account_id]
        folders = [row for row in folders if row.added_by != account_id]
        return _record(db, drawer, files, folders, account_id=account_id, visit_id=None)


def by_guest(db: Session, visit: GuestVisit, file_ids: Iterable[int], folder_ids: Iterable[int] = ()) -> int:
    """A download of a guest over the link arrived completely (TRANS-10 calls this): "Gast über Link", one row per
    visit (AC-2, EC-13). The visit counts as one pickup of the link from its first complete file on."""
    drawer, files, folders = _alive(db, visit.drawer_id, file_ids, folder_ids)
    if drawer is None or not (files or folders):
        return 0
    if visit.counted_at is None:
        visit.counted_at = utcnow()
    return _record(db, drawer, files, folders, account_id=None, visit_id=visit.id)


# --- What the page shows ----------------------------------------------------------------------------------------------


def _people(db: Session, rows: Iterable[Pickup]) -> dict[int, Account]:
    ids = {row.account_id for row in rows if row.account_id is not None}
    if not ids:
        return {}
    return {account.id: account for account in db.scalars(select(Account).where(Account.id.in_(ids)))}


def _who(row: Pickup, people: dict[int, Account]) -> dict[str, Any] | None:
    """The person of a row as the page names it; None for a guest or an account gone for good."""
    if row.guest or row.account_id is None:
        return None
    return drawers.person(people.get(row.account_id))


def column(db: Session, drawer_id: int, entry_ids: Iterable[int] | None = None) -> dict[int, dict[str, Any]]:
    """The column "Abgeholt" (AC-5, AC-6): per entry the accounts that picked it up, the last first (None: a deleted
    account), and how many guest visits did. Only for the owner and "Bearbeiten" (AC-7). With ``entry_ids`` only for
    those (what changed since an anchor, SRV-7)."""
    asked = select(Pickup).where(Pickup.drawer_id == drawer_id)
    if entry_ids is not None:
        asked = asked.where(Pickup.entry_id.in_(list(entry_ids)))
    rows = list(db.scalars(asked.order_by(Pickup.at.desc(), Pickup.id.desc())))
    people = _people(db, rows)
    found: dict[int, dict[str, Any]] = {}
    for row in rows:
        item = found.setdefault(row.entry_id, {"people": [], "guests": 0, "zip": False})
        if row.as_zip:
            item["zip"] = True
        if row.guest:
            item["guests"] += 1
        else:
            item["people"].append(_who(row, people))
    return found


def listing(db: Session, entry: Entry) -> list[dict[str, Any]]:
    """"Wer hat abgeholt …" (AC-1, EC-13): every row of the entry, the last first; a guest per visit."""
    rows = list(db.scalars(select(Pickup).where(Pickup.entry_id == entry.id).order_by(Pickup.at.desc(),
                                                                                       Pickup.id.desc())))
    people = _people(db, rows)
    return [{"who": _who(row, people), "guest": row.guest, "at": row.at.isoformat(), "zip": row.as_zip}
            for row in rows]


# --- The bundled mail -------------------------------------------------------------------------------------------------


def _name_of(db: Session, notice: PickupNotice, words: dict[str, str]) -> str:
    if notice.guest:
        return words["guest"]
    account = db.get(Account, notice.account_id) if notice.account_id is not None else None
    if account is None or account.deleted_at is not None:
        return words["gone"]
    return " ".join(str(drawers.person(account)["name"]).split())  # type: ignore[index]


def _lines(db: Session, drawer_id: int, picked: list[tuple[Entry, str]], language: str,
           words: dict[str, str]) -> list[str]:
    """One line per file at the top with who took it; files in a folder as one line per folder at the top with how
    many of them and who (as the mail of TRANS-8 does)."""
    tree = {row.id: row for row in entries.all_of(db, drawer_id)}

    def top(row: Entry) -> Entry:
        while row.parent_id is not None and row.parent_id in tree:
            row = tree[row.parent_id]
        return row

    order: list[tuple[str, int]] = []
    folders: dict[int, list[tuple[Entry, str]]] = {}
    for row, who in picked:
        head = top(row)
        if head.kind == FOLDER:
            if head.id not in folders:
                folders[head.id] = []
                order.append(("folder", head.id))
            folders[head.id].append((row, who))
        else:
            order.append(("file", row.id))
    by_id = {row.id: (row, who) for row, who in picked}
    lines: list[str] = []
    for kind, key in order:
        if kind == "file":
            row, who = by_id[key]
            lines.append(texts.fill(words["file"], name=" ".join(row.name.split()), who=who))
        else:
            inside = folders[key]
            names = list(dict.fromkeys(who for _row, who in inside))
            count = texts.fill(words["files_one" if len(inside) == 1 else "files_other"], count=len(inside))
            lines.append(texts.fill(words["folder"], name=" ".join(tree[key].name.split()), files=count,
                                    who=_together(names, words)))
    return lines


def _together(names: list[str], words: dict[str, str]) -> str:
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return texts.fill(words["two"], first=names[0], second=names[1])
    return texts.fill(words["people"], count=len(names))


def _mail(db: Session, store: PostStore, drawer: Drawer, owner: Account, notices_: list[PickupNotice]) -> bool:
    to = nexpost.app_letters.recipient(store, owner.id)
    if to is None or not store.mail_settings().host:
        # No mail server (EC-6): nothing waits to go out later, when one is set up long after.
        return False
    language = texts.language_of(to.language)
    words = texts.words(language)["pickups"]
    picked: list[tuple[Entry, str]] = []
    for notice in notices_:
        row = db.get(Entry, notice.entry_id)
        if row is not None:
            picked.append((row, _name_of(db, notice, words)))
    if not picked:
        return False
    who_list = list(dict.fromkeys(who for _row, who in picked))
    who = _together(who_list, words)
    many = len(who_list) > 1
    count = texts.fill(words["files_one" if len(picked) == 1 else "files_other"], count=len(picked))
    name = " ".join(drawer.name.split())
    lines = _lines(db, drawer.id, picked, language, words)
    shown = lines[:MOST_LINES]
    rest = len(lines) - len(shown)
    if rest:
        shown.append(texts.fill(words["more"], count=rest))
    where = texts.zone(notices.zone_name(owner))
    # A drawer that stays has no moment to name, and no notice of its contents running out (TRANS-14 AC-21).
    ends = texts.fill(words["expiry"], day=texts.day(drawer.expires_at, language, where),
                      time=texts.time_of_day(drawer.expires_at, where)) if drawer.expires_at is not None else ""
    sentence = texts.fill(words["text_many" if many else "text_one"], who=who, files=count)
    public = settings_service.public_url(db)
    link = f"{public}/d/{drawer.id}" if public else ""
    listed = "".join(f'<li style="margin:0 0 4px 0">{html.escape(line)}</li>' for line in shown)
    body = (f'<ul style="margin:0 0 14px 0;padding-left:20px">{listed}</ul>'
            + (f'<p style="margin:0 0 14px 0">{html.escape(ends)}</p>' if ends else ""))
    footer = words["footer"]
    plain = "\n\n".join([sentence, "\n".join(f"- {line}" for line in shown), *([ends] if ends else []),
                         *([f"{words['action']}:\n{link}"] if link else []), footer]) + "\n"
    letter = nexpost.app_letters.write(
        to, kind="pickups",
        subject=texts.fill(words["subject_many" if many else "subject_one"], who=who, files=count, name=name),
        language=language, heading=texts.fill(words["heading"], name=name), paragraphs=[sentence], body_html=body,
        text=plain, link=link, action=words["action"] if link else "", footer=footer,
    )
    nexpost.outbox.queue(store, letter)
    return True


def send_due(db: Session, now: datetime | None = None) -> int:
    """Every window that has ended: one mail to the drawer's owner, then the window goes."""
    moment = now or utcnow()
    store = PostStore(db)
    sent = 0
    for bundle in list(db.scalars(select(PickupBundle).where(PickupBundle.opened_at <= moment - WINDOW)
                                  .order_by(PickupBundle.opened_at))):
        drawer = db.get(Drawer, bundle.drawer_id)
        if drawer is not None and not drawers.is_expired(drawer, moment):
            owner = db.get(Account, drawer.owner_id)
            waiting = list(db.scalars(select(PickupNotice).where(PickupNotice.bundle_id == bundle.id)
                                      .order_by(PickupNotice.id)))
            if waiting and owner is not None and not account_out(owner):
                # The devices hear of it whatever the mail's tick says (nextrans-ios SRV-3).
                device_push.picked_up(db, drawer, owner, waiting)
                if notices.wants(owner, "picked_up"):
                    try:
                        if _mail(db, store, drawer, owner, waiting):
                            sent += 1
                    except (nexpost.MailError, ValueError) as exc:
                        logger.warning("Pickup mail not queued drawer=%s reason=%s", drawer.id, type(exc).__name__)
        db.delete(bundle)
        db.commit()
    return sent


def run() -> None:
    from ..db import SessionLocal

    with SessionLocal() as db:
        send_due(db)


cleanup.register("pickups", run, every=cleanup.TICK_SECONDS)
