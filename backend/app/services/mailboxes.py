"""The mailbox (TRANS-11): an address through which people without an account put files into a drawer.

- **One per drawer** (AC-7), made, changed and closed by the owner only (EC-19); it lasts as long as the drawer.
  Closed, its address stops at once and what came stays (AC-6, EC-11); opened again, it gets a new address (EC-13).
  Addresses, passwords and their brake are those of the link for guests (``services/guests.py``).
- **A guest is a browser** (AC-3, AC-8, EC-4): its key lives in the browser's own storage, the server keeps its hash
  in ``mailbox_guests``. It sees and removes only what it put in, as long as the mailbox is open; another browser
  sees nothing of it.
- **The limit** (AC-1, AC-4, EC-1, EC-14): what the mailbox holds is its files in the drawer plus the whole length of
  its files on their way. A file that would go past the limit is refused before a byte arrives; one lock makes two
  guests at the same moment take turns, so together they never pass it. The owner deleting files or raising the limit
  makes room again (AC-13); lowering it below what lies there only stops new files (EC-10).
- **The room of the drawer's owner** (AC-10, EC-9): a guest's file on its way is an upload of the owner's, so it takes
  the owner's room from its first byte; the owner's room full looks to the guest like the mailbox full.
- **Where things land** (AC-14, EC-7, EC-8): at the top of the drawer, folders with what is in them, empty ones and
  empty files too; a name already there gets " (2)", as everywhere.
- **The owner hears of it** (AC-4, AC-9) in one mail per window of 15 minutes, with what came and what did not fit,
  if the switch "Etwas ist im Briefkasten" is on. In the drawer the files are new for the owner and marked
  "von <Name> über Briefkasten" (AC-5).
"""

from __future__ import annotations

import html
import logging
import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from .. import private
from ..errors import error
from ..models import Account, utcnow
from ..models_drawers import (
    FILE,
    FOLDER,
    OWNER,
    Drawer,
    Entry,
    Mailbox,
    MailboxBundle,
    MailboxGuest,
    MailboxNotice,
    MailboxUpload,
    Upload,
)
from ..security import account_out, hash_password
from ..vendor import nexpost
from . import (
    account_cleanup,
    cleanup,
    device_push,
    drawers,
    entries,
    guests,
    live,
    notices,
    settings_service,
    sharing,
    texts,
    uploads,
)
from .drawers import ENTRY_NAME_MAX, GIB, clean_name
from .post_store import PostStore

logger = logging.getLogger("nextrans.mailboxes")

#: The largest limit the dialog takes (1 PB: more than any disk).
LIMIT_MAX = 1024**5
#: The longest name a guest gives ("Dein Name (freiwillig)").
NAME_MAX = 100
#: Folders without a file of their own a guest may have made: folders take no room, so without a bound a guest could
#: fill the owner's list with them, also as a chain of folders in folders. A file put into one frees it again.
EMPTY_FOLDERS_MAX = 200
#: The window of the bundled mail (AC-9), as for new files (TRANS-8).
WINDOW = timedelta(minutes=15)
#: The most lines the mail lists; then "und n weitere".
MOST_LINES = 20

#: Making a mailbox, and every file that starts into one: what a mailbox holds is checked and taken in one go (EC-14).
_lock = threading.Lock()


def row_of(db: Session, drawer_id: int) -> Mailbox | None:
    return db.scalar(select(Mailbox).where(Mailbox.drawer_id == drawer_id))


def suggestion(db: Session) -> int:
    """The limit a new mailbox starts with: the server's "Briefkasten, Vorschlag" (TRANS-12, 5 GB from the start)."""
    found = settings_service.get(db, "mailbox_suggest_gb")
    return (found if isinstance(found, int) and found > 0 else 5) * GIB


def used(db: Session, box: Mailbox) -> int:
    """What the mailbox holds: its files in the drawer and the whole length of its files on their way."""
    there = db.scalar(select(func.coalesce(func.sum(Entry.size), 0)).where(
        Entry.mailbox_id == box.id, Entry.kind == FILE, Entry.missing.is_(False)))
    coming = db.scalar(select(func.coalesce(func.sum(Upload.length), 0))
                       .join(MailboxUpload, MailboxUpload.upload_id == Upload.id)
                       .where(MailboxUpload.mailbox_id == box.id))
    return int(there or 0) + int(coming or 0)


def _address(db: Session, request: Request, box: Mailbox) -> str | None:
    token = sharing.TeilenStore(db).unseal(box.sealed)
    return f"{guests.base(db, request).rstrip('/')}/b/{token}" if token else None


def owner_view(db: Session, request: Request, drawer: Drawer) -> dict[str, Any]:
    """The part "Briefkasten" of the share dialog and its own dialog (AC-1, AC-12, AC-15)."""
    box = row_of(db, drawer.id)
    shown = None
    if box is not None:
        url = _address(db, request, box)
        shown = {"url": url, "readable": url is not None, "limit": box.limit_bytes, "used": used(db, box),
                 "password": bool(box.password_hash),
                 # Its own time in a drawer that stays (TRANS-14 AC-16); None: as long as the drawer.
                 "until": box.until.isoformat() if box.until is not None else None}
    return {"allowed": guests.allowed(db), "https": guests.https_ok(db, request), "suggest": suggestion(db),
            "box": shown}


def state(db: Session, drawer_id: int) -> dict[str, Any] | None:
    box = row_of(db, drawer_id)
    return None if box is None else {"limit": box.limit_bytes, "used": used(db, box), "allowed": guests.allowed(db)}


def _owned(db: Session, drawer_id: int, account: Account) -> Drawer:
    drawer, _level = drawers.reach(db, drawer_id, account.id, OWNER)
    return drawer


def _clean_limit(raw: object) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= LIMIT_MAX:
        raise error("invalid_input", "The input is not valid.", 422, fields=["limit"])
    return raw


def create(db: Session, request: Request, account: Account, drawer_id: int) -> None:
    """"Briefkasten öffnen": the drawer's mailbox, or the one it has (AC-7), with the server's suggestion."""
    drawer = _owned(db, drawer_id, account)
    guests.may_make(db, request)
    with _lock:
        if row_of(db, drawer_id) is not None:
            return
        token = guests.new_token()
        until = None
        if drawers.stays(drawer):
            # In a drawer that stays the mailbox is open 30 days from now (TRANS-14 AC-16).
            from . import content

            until = content.guest_until(db, drawer)
        db.add(Mailbox(drawer_id=drawer_id, token_hash=guests.token_hash(token),
                       sealed=sharing.TeilenStore(db).seal(token), by_id=account.id, limit_bytes=suggestion(db),
                       until=until))
        live.touch_drawer(db, drawer_id)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return
    logger.info("Mailbox opened drawer=%s", drawer_id)


_UNSET: Any = object()


def change(db: Session, account: Account, drawer_id: int, *, password: Any = _UNSET, limit: Any = _UNSET) -> None:
    """"Höchstens so viel insgesamt" and "Mit Passwort", at once (AC-13, EC-10)."""
    _owned(db, drawer_id, account)
    box = row_of(db, drawer_id)
    if box is None:
        raise error("not_found", "Not found.", 404)
    if password is not _UNSET:
        if password is None:
            box.password_hash, box.password_mark = "", ""
        else:
            if not isinstance(password, str) or not password.strip() or len(password) > guests.PASSWORD_MAX:
                raise error("invalid_input", "The input is not valid.", 422, fields=["password"])
            box.password_hash, box.password_mark = hash_password(password), guests.new_mark()
    if limit is not _UNSET:
        box.limit_bytes = _clean_limit(limit)
    live.touch_drawer(db, drawer_id)
    db.commit()


def _shut(db: Session, box: Mailbox) -> list[str]:
    """The mailbox goes; what came stays in the drawer, no longer anybody's but the owner's (AC-6, EC-11)."""
    coming = list(db.scalars(select(MailboxUpload.upload_id).where(MailboxUpload.mailbox_id == box.id)))
    if coming:
        db.execute(delete(Upload).where(Upload.id.in_(coming)))
    db.execute(update(Entry).where(Entry.mailbox_id == box.id).values(mailbox_id=None, mailbox_guest_id=None))
    db.execute(delete(MailboxUpload).where(MailboxUpload.mailbox_id == box.id))
    db.execute(delete(MailboxGuest).where(MailboxGuest.mailbox_id == box.id))
    db.delete(box)
    return coming


def extend(db: Session, account: Account, drawer_id: int, days: object) -> None:
    """"Verlängern" of the mailbox of a drawer that stays (TRANS-14 AC-16): ``days`` from now, owner only (EC-9)."""
    from . import content

    drawer = _owned(db, drawer_id, account)
    content.extend_guest(db, drawer, row_of(db, drawer_id), days)


def lapse(db: Session, box: Mailbox) -> None:
    """The mailbox's own time came (TRANS-14 AC-17, EC-23): it closes like "Briefkasten schließen", what is on its way
    ends, what came stays with its own time, and its address says "abgelaufen"."""
    from . import content

    drawer_id = box.drawer_id
    with _lock:
        content.remember_lapsed(db, box.token_hash)
        coming = _shut(db, box)
        live.touch_drawer(db, drawer_id)
        db.commit()
    uploads.drop_parts(coming)
    logger.info("Mailbox ran out drawer=%s", drawer_id)


def close(db: Session, account: Account, drawer_id: int) -> None:
    """"Briefkasten schließen": the address takes nothing more at once, files on their way end (AC-6, EC-11)."""
    _owned(db, drawer_id, account)
    box = row_of(db, drawer_id)
    if box is None:
        return
    with _lock:
        coming = _shut(db, box)
        live.touch_drawer(db, drawer_id)
        db.commit()
    uploads.drop_parts(coming)
    logger.info("Mailbox closed drawer=%s", drawer_id)


# --- The guest's side -------------------------------------------------------------------------------------------------


@dataclass
class Opened:
    drawer: Drawer
    box: Mailbox
    owner: Account


def find(db: Session, token: str) -> Opened:
    """The mailbox behind a guest's address while it takes things; otherwise "abgelaufen" (EC-2) or "gilt nicht
    mehr" (EC-12, AC-12), never with the drawer's name."""
    hashed = guests.token_hash(token) if token and len(token) <= 100 else ""
    box = db.scalar(select(Mailbox).where(Mailbox.token_hash == hashed)) if hashed else None
    drawer = db.get(Drawer, box.drawer_id) if box is not None else None
    owner = db.get(Account, drawer.owner_id) if drawer is not None else None
    if box is None or drawer is None or owner is None or owner.deleted_at is not None or not guests.allowed(db):
        raise guests.gone(db, token)
    if drawers.is_expired(drawer):
        raise guests.expired()
    if drawers.stays(drawer):
        from . import content

        if content.is_over(box):
            # Its own time came this minute, before the round (TRANS-14 AC-17).
            lapse(db, box)
            raise guests.expired()
        content.sweep_drawer(db, drawer)
    return Opened(drawer=drawer, box=box, owner=owner)


def _passed(guest: MailboxGuest, box: Mailbox) -> bool:
    return not box.password_hash or guest.pass_mark == box.password_mark


def guest_of(db: Session, opened: Opened, key: str) -> MailboxGuest:
    """The browser of this key, while it may use the mailbox (the password it gave still the mailbox's)."""
    found = db.scalar(select(MailboxGuest).where(MailboxGuest.key == guests.key_hash(key))) if key else None
    if found is None or found.mailbox_id != opened.box.id or not _passed(found, opened.box):
        raise error("guest_visit", "Open the page of the mailbox first.", 403)
    return found


def visit(db: Session, request: Request, opened: Opened, key: str, password: object) -> tuple[MailboxGuest, str]:
    """Opening the page: the browser's guest and its key (EC-4); with a password first the password (EC-3)."""
    box = opened.box
    found = db.scalar(select(MailboxGuest).where(MailboxGuest.key == guests.key_hash(key))) if key else None
    if found is not None and found.mailbox_id != box.id:
        found, key = None, ""
    if box.password_hash and (found is None or not _passed(found, box)):
        if password is None or password == "":
            raise error("guest_password", "This mailbox has a password.", 401, owner=drawers.person(opened.owner))
        guests.check_password(request, "box", box.id, box.password_hash, password)
    with _lock:
        if found is None:
            key = guests.new_key()
            found = MailboxGuest(mailbox_id=box.id, key=guests.key_hash(key))
            db.add(found)
        found.pass_mark = box.password_mark
        db.commit()
    return found, key


def _mine(db: Session, opened: Opened, guest: MailboxGuest) -> list[dict[str, Any]]:
    """"VON DIR HINEINGELEGT" (AC-3): what this browser put in and is still there, the top of it (a folder with what
    is in it), in the order it came. Never anything of anybody else (EC-14)."""
    rows = list(db.scalars(select(Entry).where(Entry.drawer_id == opened.drawer.id,
                                               Entry.mailbox_guest_id == guest.id).order_by(Entry.id)))
    ids = {row.id for row in rows}
    children: dict[int, list[Entry]] = {}
    for row in rows:
        if row.parent_id is not None:
            children.setdefault(row.parent_id, []).append(row)

    def files_below(row: Entry) -> list[Entry]:
        found: list[Entry] = []
        for child in children.get(row.id, []):
            found.extend([child] if child.kind == FILE else files_below(child))
        return found

    shown = []
    for row in rows:
        if row.parent_id in ids:
            continue
        files = [row] if row.kind == FILE else files_below(row)
        shown.append({"id": row.id, "kind": row.kind, "name": row.name, "files": len(files),
                      "size": sum(item.size for item in files)})
    return shown


def view(db: Session, opened: Opened, guest: MailboxGuest) -> dict[str, Any]:
    """What the guest's page shows (AC-2, AC-3): never the rest of the drawer."""
    box = opened.box
    taken = used(db, box)
    return {
        "name": opened.drawer.name,
        "owner": drawers.person(opened.owner),
        # "offen bis": in a drawer that stays the mailbox's own time (TRANS-14 AC-18).
        "expires_at": (opened.box.until or opened.drawer.expires_at or utcnow()).isoformat(),
        "limit": box.limit_bytes,
        "free": max(0, box.limit_bytes - taken),
        "largest_file": drawers.limits(db).largest_file,
        "mine": _mine(db, opened, guest),
    }


def _clean_guest_name(raw: object) -> str:
    """"Dein Name (freiwillig)": trimmed, one line, at most 100 characters; only spaces is no name (EC-5)."""
    if not isinstance(raw, str):
        return ""
    return " ".join(raw.split())[:NAME_MAX]


def _own_folder(db: Session, opened: Opened, guest: MailboxGuest, folder_id: int | None) -> None:
    """A guest puts things at the top (AC-14) or into a folder it made itself, nowhere else."""
    if folder_id is None:
        return
    row = db.get(Entry, folder_id)
    if row is None or row.drawer_id != opened.drawer.id or row.kind != FOLDER or row.mailbox_guest_id != guest.id:
        raise error("folder_gone", "The folder is no longer there.", 404)


def _marks(opened: Opened, guest: MailboxGuest, guest_name: str) -> dict[str, Any]:
    return {"added_by": None, "via_mailbox": True, "guest_name": guest_name, "mailbox_id": opened.box.id,
            "mailbox_guest_id": guest.id}


def _empty_folders(db: Session, guest: MailboxGuest) -> int:
    """The guest's folders without a file of their own (folders in them do not count as content)."""
    child = aliased(Entry)
    return int(db.scalar(select(func.count(Entry.id)).where(
        Entry.mailbox_guest_id == guest.id, Entry.kind == FOLDER,
        ~select(child.id).where(child.parent_id == Entry.id, child.kind == FILE).exists())) or 0)


def make_folder(db: Session, opened: Opened, guest: MailboxGuest, parent_id: int | None, name: object,
                guest_name: object) -> Entry:
    """A folder the guest drops, with its place in what it drops (AC-14, EC-7, EC-8)."""
    _own_folder(db, opened, guest, parent_id)
    text = clean_name(name, limit=ENTRY_NAME_MAX)
    with _lock:
        if _empty_folders(db, guest) >= EMPTY_FOLDERS_MAX:
            raise error("mailbox_folders", "Too many empty folders.", 422, maximum=EMPTY_FOLDERS_MAX)
        return entries.insert(db, Entry(drawer_id=opened.drawer.id, parent_id=parent_id, kind=FOLDER, name=text,
                                        size=0, blob="", **_marks(opened, guest, _clean_guest_name(guest_name))))


def _full(db: Session, opened: Opened, name: str, length: int, guest_name: str) -> HTTPException:
    """The file does not fit (AC-4, EC-1, EC-9): the owner hears of it in the window's mail; the guest is told the
    mailbox's limit, never the owner's room."""
    note(db, opened.drawer.id, "full", None, name, length, guest_name)
    db.commit()
    return error("mailbox_full", "The mailbox is full.", 413, limit=opened.box.limit_bytes,
                 owner=drawers.person(opened.owner))


def start_upload(db: Session, opened: Opened, guest: MailboxGuest, *, folder_id: int | None, name: object,
                 length: int, guest_name: object) -> tuple[Upload | None, Entry | None]:
    """A file the guest drops: refused before a byte arrives when it is larger than allowed (AC-11), does not fit
    into the mailbox or the owner's room (AC-4, EC-1, EC-9) or the server (TRANS-3 EC-4); an empty file is there at
    once (EC-8)."""
    _own_folder(db, opened, guest, folder_id)
    text = clean_name(name, limit=ENTRY_NAME_MAX)
    who = _clean_guest_name(guest_name)
    found = drawers.limits(db)
    if length > found.largest_file:
        raise error("file_too_large", "The file is larger than allowed.", 413, maximum=found.largest_file)
    with _lock, uploads.ROOM_LOCK:
        db.commit()
        db.refresh(opened.box)
        if used(db, opened.box) + length > opened.box.limit_bytes:
            raise _full(db, opened, text, length, who)
        if found.room is not None and drawers.room_used(db, opened.drawer.owner_id) + length > found.room:
            raise _full(db, opened, text, length, who)
        if not uploads.server_has_room(db, length):
            raise error("server_full", "There is no room left on the server.", 507)
        if length == 0:
            return None, _arrived(db, opened, entries.insert(db, Entry(
                drawer_id=opened.drawer.id, parent_id=folder_id, kind=FILE, name=text, size=0, blob="",
                **_marks(opened, guest, who))))
        row = Upload(id=secrets.token_urlsafe(18), account_id=opened.drawer.owner_id, drawer_id=opened.drawer.id,
                     folder_id=folder_id, name=text, length=length)
        private.new_file(uploads.part_of(row.id))
        db.add(row)
        db.flush()
        db.add(MailboxUpload(upload_id=row.id, mailbox_id=opened.box.id, guest_id=guest.id, guest_name=who))
        db.commit()
    return row, None


def own_upload(db: Session, opened: Opened, guest: MailboxGuest, upload_id: str) -> tuple[Upload, MailboxUpload]:
    """The guest's file on its way, while it may still arrive: the mailbox open (``find``), the drawer there, the
    folder there (EC-11); otherwise it ends here, nothing half stays."""
    link = db.get(MailboxUpload, upload_id)
    row = db.get(Upload, upload_id)
    if link is None or row is None or link.mailbox_id != opened.box.id or link.guest_id != guest.id:
        raise error("not_found", "Not found.", 404)
    try:
        _own_folder(db, opened, guest, row.folder_id)
    except HTTPException:
        uploads.abandon(db, upload_id)
        raise
    return row, link


def finish(db: Session, opened: Opened, guest: MailboxGuest, upload_id: str) -> Entry:
    row, link = own_upload(db, opened, guest, upload_id)
    entry = uploads.finish(db, row, checked=True, **_marks(opened, guest, link.guest_name))
    return _arrived(db, opened, entry)


def _arrived(db: Session, opened: Opened, entry: Entry) -> Entry:
    note(db, opened.drawer.id, "in", entry.id, entry.name, entry.size, entry.guest_name)
    db.commit()
    return entry


def remove(db: Session, opened: Opened, guest: MailboxGuest, entry_id: int) -> None:
    """"Entfernen" (AC-8): only what this browser put in, with everything in it."""
    row = db.get(Entry, entry_id)
    if row is None or row.drawer_id != opened.drawer.id or row.mailbox_guest_id != guest.id:
        raise error("not_found", "Not found.", 404)
    rows = entries.below(db, opened.drawer.id, [entry_id])
    if any(item.mailbox_guest_id != guest.id for item in rows):
        # The owner moved something of somebody else's into it: that is the owner's to delete.
        raise error("not_found", "Not found.", 404)
    entries.remove(db, opened.drawer.id, [entry_id])


# --- The mail to the owner (AC-4, AC-9) -------------------------------------------------------------------------------


def note(db: Session, drawer_id: int, kind: str, entry_id: int | None, name: str, size: int, guest_name: str) -> None:
    """A file that came, or one that did not fit, joins the drawer's open window, or opens the next one."""
    now = utcnow()
    bundle = db.scalar(select(MailboxBundle).where(MailboxBundle.drawer_id == drawer_id,
                                                   MailboxBundle.opened_at > now - WINDOW)
                       .order_by(MailboxBundle.opened_at.desc()).limit(1))
    if bundle is None:
        bundle = MailboxBundle(drawer_id=drawer_id, opened_at=now)
        db.add(bundle)
        db.flush()
    db.add(MailboxNotice(bundle_id=bundle.id, entry_id=entry_id, kind=kind, name=name[:255], size=size,
                         guest_name=guest_name))


def _lines(notes: list[MailboxNotice], language: str, words: dict[str, str]) -> list[str]:
    lines = []
    for row in notes:
        who = row.guest_name or words["guest"]
        name = " ".join(row.name.split())
        size = texts.size(row.size, language)
        lines.append(texts.fill(words["full" if row.kind == "full" else "file"], name=name, size=size, who=who))
    return lines


def _mail(db: Session, store: PostStore, drawer: Drawer, owner: Account, notes: list[MailboxNotice]) -> bool:
    to = nexpost.app_letters.recipient(store, owner.id)
    if to is None:
        return False
    language = texts.language_of(to.language)
    words = texts.words(language)["mailbox"]
    came = [row for row in notes if row.kind == "in"]
    full = any(row.kind == "full" for row in notes)
    name = " ".join(drawer.name.split())
    files = texts.fill(words["files_one" if len(came) == 1 else "files_other"], count=len(came))
    sentence = texts.fill(words["text"], files=files) if came else words["text_none"]
    lines = _lines(notes, language, words)
    shown = lines[:MOST_LINES]
    if len(lines) > len(shown):
        shown.append(texts.fill(words["more"], count=len(lines) - len(shown)))
    paragraphs = [sentence]
    if full:
        paragraphs.append(words["full_text"])
    public = settings_service.public_url(db)
    link = f"{public}/d/{drawer.id}" if public else ""
    listed = "".join(f'<li style="margin:0 0 4px 0">{html.escape(line)}</li>' for line in shown)
    body = f'<ul style="margin:0 0 14px 0;padding-left:20px">{listed}</ul>'
    plain = "\n\n".join([*paragraphs, "\n".join(f"- {line}" for line in shown),
                         *([f"{words['action']}:\n{link}"] if link else []), words["footer"]]) + "\n"
    subject = texts.fill(words["subject" if came else "subject_full"], files=files, name=name)
    letter = nexpost.app_letters.write(
        to, kind="mailbox", subject=subject, language=language, heading=texts.fill(words["heading"], name=name),
        paragraphs=paragraphs, body_html=body, text=plain, link=link, action=words["action"] if link else "",
        footer=words["footer"],
    )
    nexpost.outbox.queue(store, letter)
    return True


def send_due(db: Session, now: datetime | None = None) -> int:
    """Every window that has ended: one mail to the owner, if the switch is on; then the window goes."""
    moment = now or utcnow()
    store = PostStore(db)
    sent = 0
    for bundle in list(db.scalars(select(MailboxBundle).where(MailboxBundle.opened_at <= moment - WINDOW)
                                  .order_by(MailboxBundle.opened_at))):
        drawer = db.get(Drawer, bundle.drawer_id)
        owner = db.get(Account, drawer.owner_id) if drawer is not None else None
        if (drawer is not None and owner is not None and not drawers.is_expired(drawer, moment)
                and not account_out(owner)):
            notes = list(db.scalars(select(MailboxNotice).where(MailboxNotice.bundle_id == bundle.id)
                                    .order_by(MailboxNotice.id)))
            # A file the owner or the guest removed meanwhile is not told of.
            notes = [row for row in notes if row.kind == "full" or (row.entry_id is not None and
                                                                     db.get(Entry, row.entry_id) is not None)]
            if notes:
                # The devices hear of it whatever the mail's tick says (nextrans-ios SRV-3).
                device_push.mailbox(db, drawer, owner, notes)
            if notes and notices.wants(owner, "mailbox"):
                try:
                    if _mail(db, store, drawer, owner, notes):
                        sent += 1
                except (nexpost.MailError, ValueError) as exc:
                    logger.warning("Mailbox mail not queued drawer=%s reason=%s", drawer.id, type(exc).__name__)
        db.execute(delete(MailboxNotice).where(MailboxNotice.bundle_id == bundle.id))
        db.delete(bundle)
        db.commit()
    return sent


def run() -> None:
    from ..db import SessionLocal

    with SessionLocal() as db:
        send_due(db)


# --- What else asks -------------------------------------------------------------------------------------------------


def _tokens(db: Session, drawer_id: int) -> list[str]:
    box = row_of(db, drawer_id)
    return [box.token_hash] if box is not None else []


def _counts(db: Session, account_id: int) -> account_cleanup.Counts:
    found = db.scalar(select(func.count(Mailbox.id)).join(Drawer, Drawer.id == Mailbox.drawer_id)
                      .where(Drawer.owner_id == account_id, drawers.alive(utcnow())))
    return account_cleanup.Counts(guest_links=int(found or 0))


def install() -> None:
    guests.TOKEN_SOURCES.append(_tokens)
    account_cleanup.register_counter(_counts)


install()
cleanup.register("mailboxes", run, every=cleanup.TICK_SECONDS)
