"""What is new for whom, and the bundled mail about it (TRANS-8).

* **"Neu"** (AC-1, AC-5): when a file is in (finished; an upload under way or given up never counts, EC-4), every
  account that sees the drawer, its owner included, gets a row in ``unseen_files``, except the one who put it in.
  The row goes when the account downloads the file or a ZIP with it, or marks the drawer seen (AC-2, AC-6, EC-3:
  everywhere at once, it is one row); with the file (EC-1), the drawer (EC-5) or the account's access (EC-5).
* **The window** (AC-3, EC-10): the first new file of a drawer opens a window of 15 minutes (``drawer_bundles``);
  every new file until its end joins it, a later one opens the next. When it ends, each person gets one mail for the
  drawer with the files of the window still unseen (EC-2), if the switch "Neue Dateien in geteilten Schubladen" is
  on (AC-4) — the owner as well when an editor put them in (AC-10, its own footer). Nothing left, no mail.
* **Late** (EC-9): the round runs every minute and once right at the start, so a window that ended while the server
  was off mails when it is on again, as long as the drawer is there. A drawer past its moment mails nothing.
* **Without a mail server** (EC-6) the letters wait in the outbox like every other; "Neu" stays in the app.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..db import note
from ..models import Account, utcnow
from ..models_drawers import FILE, FOLDER, Drawer, DrawerBundle, DrawerShare, Entry, Unseen
from ..security import account_out
from ..vendor import nexpost
from . import cleanup, device_push, drawers, entries, live, notices, settings_service, sharing, texts
from .post_store import PostStore

logger = logging.getLogger("nextrans.news")

#: The window of the bundled mail (AC-3).
WINDOW = timedelta(minutes=15)
#: The most lines the mail lists; then "und n weitere" (AC-7).
MOST_LINES = 20


# --- "Neu" ------------------------------------------------------------------------------------------------------------


def viewers(db: Session, drawer_id: int) -> set[int]:
    """Every account that sees the drawer: its owner and the people it is shared with (not deleted ones)."""
    owner = db.scalar(select(Drawer.owner_id).where(Drawer.id == drawer_id))
    shared = set(db.scalars(select(DrawerShare.account_id).join(Account, Account.id == DrawerShare.account_id)
                            .where(DrawerShare.drawer_id == drawer_id, Account.deleted_at.is_(None))))
    return ({owner} if owner is not None else set()) | shared


def _bundle(db: Session, drawer_id: int, now: datetime) -> DrawerBundle:
    """The window the file joins: the drawer's open one, else a new one from now."""
    found = db.scalar(select(DrawerBundle).where(DrawerBundle.drawer_id == drawer_id,
                                                 DrawerBundle.opened_at > now - WINDOW)
                      .order_by(DrawerBundle.opened_at.desc()).limit(1))
    if found is None:
        found = DrawerBundle(drawer_id=drawer_id, opened_at=now)
        db.add(found)
        db.flush()
    return found


def file_in(db: Session, entry: Entry) -> None:
    """A file just finished going in: new for everybody else who sees the drawer, and part of its window."""
    if entry.kind != FILE:
        return
    others = viewers(db, entry.drawer_id) - {entry.added_by}
    # Dropped by a guest into the mailbox (TRANS-11 AC-5): new for the owner as well, who hears of it in the mail
    # "Etwas ist im Briefkasten" (AC-9) instead of this one; the people it is shared with as for any new file.
    owner = db.scalar(select(Drawer.owner_id).where(Drawer.id == entry.drawer_id)) if entry.via_mailbox else None
    if owner in others:
        db.add(Unseen(account_id=owner, entry_id=entry.id, drawer_id=entry.drawer_id, bundle_id=None))
        others = others - {owner}
    if others:
        bundle = _bundle(db, entry.drawer_id, utcnow())
        db.add_all(Unseen(account_id=account_id, entry_id=entry.id, drawer_id=entry.drawer_id, bundle_id=bundle.id)
                   for account_id in sorted(others))
    live.touch_drawer(db, entry.drawer_id)
    db.commit()


def seen(db: Session, account_id: int, entry_ids: Iterable[int]) -> None:
    """The account saw these files (downloaded them, alone or in a ZIP): no longer new for it, on every page of it.
    Only a note (``db.note``): while another writer holds the database the file opens all the same and stays new until
    the next time. When none of them is new, nothing is written at all."""
    ids = list(set(entry_ids))
    if not ids:
        return
    mine = (Unseen.account_id == account_id, Unseen.entry_id.in_(ids))
    if db.scalar(select(Unseen.entry_id).where(*mine).limit(1)) is None:
        return
    if note(db, lambda: db.execute(delete(Unseen).where(*mine))):
        live.touch_accounts(db, {account_id})
        db.commit()


def all_seen(db: Session, account_id: int, drawer_id: int) -> None:
    """"Alle als gesehen markieren" (AC-6)."""
    db.execute(delete(Unseen).where(Unseen.account_id == account_id, Unseen.drawer_id == drawer_id))
    live.touch_accounts(db, {account_id})
    db.commit()


def new_ids(db: Session, account_id: int, drawer_id: int) -> set[int]:
    return set(db.scalars(select(Unseen.entry_id).where(Unseen.account_id == account_id,
                                                         Unseen.drawer_id == drawer_id)))


def counts(db: Session, account_id: int) -> dict[int, int]:
    """New files per drawer, for the sidebar."""
    return {int(drawer_id): int(count) for drawer_id, count in db.execute(
        select(Unseen.drawer_id, func.count()).where(Unseen.account_id == account_id).group_by(Unseen.drawer_id))}


def summary(db: Session, account_id: int, drawer_id: int, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The bar (AC-6): how many files are new and who put them in, in the order they came (None: a deleted account).
    Marks each row of ``tree_view`` with ``new``."""
    fresh = new_ids(db, account_id, drawer_id)
    people: list[dict[str, Any] | None] = []
    for row in sorted((row for row in rows if row["id"] in fresh), key=lambda row: row["id"]):
        who = row["added_by"]
        if row.get("via_mailbox"):
            # A guest through the mailbox (TRANS-11 AC-5): by the name the guest gave, "" for none.
            guest = {"id": 0, "name": row.get("guest_name", ""), "avatar": None, "gone": False, "mailbox": True}
            if all(known is None or not known.get("mailbox") or known["name"] != guest["name"] for known in people):
                people.append(guest)
        elif who is None:
            if None not in people:
                people.append(None)
        elif all(known is None or known.get("mailbox") or known["id"] != who["id"] for known in people):
            people.append(who)
    for row in rows:
        row["new"] = row["id"] in fresh
    return {"count": len(fresh), "people": people}


def _share_changed(db: Session, drawer_id: int, account_id: int, level: str | None) -> None:
    """A share taken back or left: nothing in the drawer is new for that person any more, and no mail tells of it
    (EC-5). Both sides' pages hear of it (TRANS-7 AC-3, AC-5, EC-1)."""
    if level is None:
        db.execute(delete(Unseen).where(Unseen.drawer_id == drawer_id, Unseen.account_id == account_id))
    live.touch_drawer(db, drawer_id)
    live.touch_accounts(db, {account_id})


# --- The bundled mail -------------------------------------------------------------------------------------------------


def _who(names: list[str], words: dict[str, str]) -> str:
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return texts.fill(words["two"], first=names[0], second=names[1])
    return texts.fill(words["people"], count=len(names))


def _files(count: int, words: dict[str, str]) -> str:
    return texts.fill(words["files_one" if count == 1 else "files_other"], count=count)


def _lines(db: Session, drawer_id: int, files: list[Entry], language: str, words: dict[str, str]) -> list[str]:
    """One line per file at the top with its size, one per folder at the top with how many of the new files lie in it
    (AC-7: "<Ordner> (Ordner, <n> Dateien)")."""
    tree = {row.id: row for row in entries.all_of(db, drawer_id)}

    def top(row: Entry) -> Entry:
        while row.parent_id is not None and row.parent_id in tree:
            row = tree[row.parent_id]
        return row

    lines: list[str] = []
    folders: dict[int, list[Entry]] = {}
    order: list[tuple[str, int]] = []
    for row in files:
        head = top(row)
        if head.kind == FOLDER:
            if head.id not in folders:
                folders[head.id] = []
                order.append(("folder", head.id))
            folders[head.id].append(row)
        else:
            order.append(("file", row.id))
    by_id = {row.id: row for row in files}
    for kind, key in order:
        if kind == "file":
            row = by_id[key]
            lines.append(texts.fill(words["file"], name=" ".join(row.name.split()),
                                    size=texts.size(row.size, language)))
        else:
            lines.append(texts.fill(words["folder"], name=" ".join(tree[key].name.split()),
                                    files=_files(len(folders[key]), words)))
    return lines


def _mail(db: Session, store: PostStore, drawer: Drawer, account: Account, files: list[Entry]) -> bool:
    to = nexpost.app_letters.recipient(store, account.id)
    if to is None:
        return False
    language = texts.language_of(to.language)
    words = texts.words(language)["news"]
    adders: list[str] = []
    for row in files:
        if row.via_mailbox:
            name = texts.fill(words["mailbox"], name=row.guest_name) if row.guest_name else words["mailbox_guest"]
        elif row.added_by is not None:
            name = drawers.person(db.get(Account, row.added_by))["name"]
        else:
            name = words["gone"]
        if name not in adders:
            adders.append(name)
    who, count = _who(adders, words), _files(len(files), words)
    many = len(adders) > 1
    name = " ".join(drawer.name.split())
    lines = _lines(db, drawer.id, files, language, words)
    shown = lines[:MOST_LINES]
    rest = len(lines) - len(shown)
    if rest:
        shown.append(texts.fill(words["more"], count=rest))
    where = texts.zone(notices.zone_name(account))
    # A drawer that stays has no moment to name, and no notice of its contents running out (TRANS-14 AC-21).
    ends = texts.fill(words["expiry"], day=texts.day(drawer.expires_at, language, where),
                      time=texts.time_of_day(drawer.expires_at, where)) if drawer.expires_at is not None else ""
    owner = db.get(Account, drawer.owner_id)
    footer = (texts.fill(words["footer_shared"], owner=drawers.person(owner)["name"] if owner else words["gone"])
              if account.id != drawer.owner_id else words["footer_own"])
    sentence = texts.fill(words["text_many" if many else "text_one"], who=who, files=count)
    public = settings_service.public_url(db)
    link = f"{public}/d/{drawer.id}" if public else ""
    listed = "".join(f'<li style="margin:0 0 4px 0">{html.escape(line)}</li>' for line in shown)
    body = (f'<ul style="margin:0 0 14px 0;padding-left:20px">{listed}</ul>'
            + (f'<p style="margin:0 0 14px 0">{html.escape(ends)}</p>' if ends else ""))
    plain = "\n\n".join([sentence, "\n".join(f"- {line}" for line in shown), *([ends] if ends else []),
                         *([f"{words['action']}:\n{link}"] if link else []), footer]) + "\n"
    letter = nexpost.app_letters.write(
        to, kind="news", subject=texts.fill(words["subject_many" if many else "subject_one"], who=who, files=count,
                                            name=name),
        language=language, heading=texts.fill(words["heading"], name=name), paragraphs=[sentence], body_html=body,
        text=plain, link=link, action=words["action"] if link else "", footer=footer,
    )
    nexpost.outbox.queue(store, letter)
    return True


def send_due(db: Session, now: datetime | None = None) -> int:
    """Every window that has ended: one mail per person and drawer, then the window goes (its files stay new)."""
    moment = now or utcnow()
    store = PostStore(db)
    sent = 0
    for bundle in list(db.scalars(select(DrawerBundle).where(DrawerBundle.opened_at <= moment - WINDOW)
                                  .order_by(DrawerBundle.opened_at))):
        drawer = db.get(Drawer, bundle.drawer_id)
        if drawer is not None and not drawers.is_expired(drawer, moment):
            rows = db.execute(select(Unseen.account_id, Entry).join(Entry, Entry.id == Unseen.entry_id)
                              .where(Unseen.bundle_id == bundle.id).order_by(Entry.id)).all()
            per_account: dict[int, list[Entry]] = {}
            for account_id, entry in rows:
                per_account.setdefault(int(account_id), []).append(entry)
            for account_id, files in per_account.items():
                account = db.get(Account, account_id)
                if account is None or account_out(account):
                    continue
                # The devices hear of it whatever the mail's tick says (nextrans-ios SRV-3).
                device_push.new_files(db, drawer, account, files)
                if not notices.wants(account, "new_files"):
                    continue
                try:
                    if _mail(db, store, drawer, account, files):
                        sent += 1
                except (nexpost.MailError, ValueError) as exc:
                    logger.warning("News mail not queued drawer=%s reason=%s", drawer.id, type(exc).__name__)
        db.delete(bundle)
        db.commit()
    return sent


def run() -> None:
    from ..db import SessionLocal

    with SessionLocal() as db:
        send_due(db)


def install() -> None:
    entries.FILE_IN.append(file_in)
    sharing.SHARE_LISTENERS.append(_share_changed)


install()
cleanup.register("news", run, every=cleanup.TICK_SECONDS)
