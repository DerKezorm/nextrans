"""The tables of the drawers: a drawer, what lies in it, what is still on its way in, and who else may see it.

The files themselves lie under ``<data_dir>/files`` (``services/blobs.py``), named by a random id, never by their
name; the tree of folders and the names are rows here. A backup packs these rows and never a file (TRANS-1 AC-5).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, ForeignKey, Index, Integer, String, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base, UtcDateTime, utcnow

#: The kinds of an entry.
FOLDER = "folder"
FILE = "file"

#: The levels of access to a drawer, lowest first (the names of the shared module ``teilen``). The owner is no level
#: of a share but stands above both.
READ = "read"
EDIT = "edit"
OWNER = "owner"
LEVELS = (READ, EDIT, OWNER)


class Drawer(Base):
    """A handover for a time: one owner, a name, a look, and the moment everything in it is gone (TRANS-2); or a drawer
    that stays while each file in it goes a number of days after it came (TRANS-14, ``content_days``)."""

    __tablename__ = "drawers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    #: A key of the twelve colours (``honey`` …), an own ``#rrggbb``, or "" for none.
    color: Mapped[str] = mapped_column(String(16), default="", server_default="")
    #: A symbol of the kit's catalogue (lucide name), "" for the drawer's own.
    icon: Mapped[str] = mapped_column(String(48), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    #: To the minute, as the dialog named it (TRANS-6 AC-8); after it nobody reaches the drawer any more. None for a
    #: drawer that stays (TRANS-14): its contents run out instead.
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True, index=True)
    #: A drawer that stays (TRANS-14): every file goes this many days after it came, a folder when it is empty and as
    #: old. None for a drawer that runs out as a whole.
    content_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: When the expiry was last set: made or extended (TRANS-6). A drawer set to last a day gets no "Läuft morgen ab"
    #: (EC-1); None for a drawer of before, which counts from ``created_at``.
    expiry_set_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: The expiry the mail "Läuft morgen ab" went out for (its ISO moment), "" before; extending makes a new one due.
    notice_for: Mapped[str] = mapped_column(String(40), default="", server_default="")
    #: The same for the notification "läuft morgen ab" on the owner's devices (nextrans-ios SRV-3): it goes whether the
    #: mail does or not, and once per expiry.
    push_notice_for: Mapped[str] = mapped_column(String(40), default="", server_default="")
    #: The stamp of the change clock when the drawer or anything the lists show of it last changed (SRV-7); set by the
    #: database itself (``change_triggers.py``), never by the app.
    seq: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class DrawerShare(Base):
    """Another account's access to a drawer: ``read`` or ``edit`` (the levels of the module ``teilen``). Made by the
    dialog "Teilen" (TRANS-7); until then the table stays empty and "MIT MIR GETEILT" with it."""

    __tablename__ = "drawer_shares"
    __table_args__ = (UniqueConstraint("drawer_id", "account_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drawer_id: Mapped[int] = mapped_column(ForeignKey("drawers.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    level: Mapped[str] = mapped_column(String(8), default=READ)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    #: The change clock when the share was made or its level changed (SRV-7): the drawer is new to that person then, and
    #: comes with all its contents. Set by the database (``change_triggers.py``).
    seq: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Entry(Base):
    """A folder or a file in a drawer. Names are unique in their folder without regard to case (TRANS-3 EC-9):
    ``name_fold`` is the name folded, ``parent_key`` the folder's id or 0 at the top (SQLite lets NULLs repeat in a
    unique index)."""

    __tablename__ = "entries"
    __table_args__ = (
        UniqueConstraint("drawer_id", "parent_key", "name_fold", name="uq_entries_name"),
        Index("ix_entries_drawer_parent", "drawer_id", "parent_key"),
        # "Zuletzt abgelegt" (SRV-5): the newest first over all drawers one sees.
        Index("ix_entries_created", "created_at"),
        # What changed since an anchor (SRV-7).
        Index("ix_entries_seq", "seq"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drawer_id: Mapped[int] = mapped_column(ForeignKey("drawers.id", ondelete="CASCADE"))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), nullable=True)
    parent_key: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(8))
    name: Mapped[str] = mapped_column(String(255))
    name_fold: Mapped[str] = mapped_column(String(255))
    #: Bytes of a file; 0 for a folder.
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    #: The file's name on disk (``services/blobs.py``); "" for a folder.
    blob: Mapped[str] = mapped_column(String(40), default="", server_default="")
    #: Who put it in; None once that account is gone for good ("von gelöschtem Konto", TRANS-4 EC-7).
    added_by: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    #: The file is not on this server (a backup brought the row back without it, TRANS-1 EC-1): "Datei fehlt".
    missing: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    #: A guest dropped it through the drawer's mailbox (TRANS-11 AC-5): "von <Name> über Briefkasten"; ``added_by``
    #: stays None then. ``guest_name`` what the guest typed into "Dein Name (freiwillig)", "" for none.
    via_mailbox: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    guest_name: Mapped[str] = mapped_column(String(100), default="", server_default="")
    #: The mailbox and the guest (one browser) it came through, while both are open: what the mailbox holds (its
    #: limit, AC-1) and what the guest sees and may remove (AC-3, AC-8). Emptied when the mailbox closes.
    mailbox_id: Mapped[int | None] = mapped_column(ForeignKey("mailboxes.id", ondelete="SET NULL"), nullable=True,
                                                   index=True)
    mailbox_guest_id: Mapped[int | None] = mapped_column(ForeignKey("mailbox_guests.id", ondelete="SET NULL"),
                                                         nullable=True, index=True)
    #: The change clock when the entry, its "Neu" for anybody or its pickups last changed (SRV-7). Set by the database
    #: (``change_triggers.py``).
    seq: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Upload(Base):
    """A file on its way in (TRANS-3): the tus upload behind ``/api/uploads/<id>``. Its bytes so far lie in a part
    file; the offset is that file's length, so a restart of the server loses nothing that arrived. Finished, it becomes
    an ``Entry`` and the row goes."""

    __tablename__ = "uploads"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    drawer_id: Mapped[int] = mapped_column(ForeignKey("drawers.id", ondelete="CASCADE"), index=True)
    #: The folder it goes into; None at the top. A folder deleted meanwhile ends the upload (TRANS-3 EC-10).
    folder_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    name: Mapped[str] = mapped_column(String(255))
    length: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    #: The last bytes that came, or the last question how far it came; an upload quiet for a day is given up
    #: (``services/uploads.sweep``), one of a paired device after a week (SRV-8).
    touched_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    #: Started by a paired device (the iPhone app): it may wait for hours in the background between two pieces.
    by_device: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class ExpiredDrawer(Base):
    """What is left of a drawer that ran out (TRANS-6 AC-7): only what the page "abgelaufen" says to those who had it,
    never a file or a name of an entry. Its id is the drawer's (an old link still names it); it goes after
    ``services/expiry.KEEP_EXPIRED_DAYS``."""

    __tablename__ = "expired_drawers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=True,
                                                 index=True)
    name: Mapped[str] = mapped_column(String(200))
    expired_at: Mapped[datetime] = mapped_column(UtcDateTime)
    #: The entries at its top and the bytes of its files, as its head said them.
    entries: Mapped[int] = mapped_column(Integer, default=0)
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    #: Who it was shared with: ``[{"id": 2, "name": "Anna"}]``; and whether it had a link for guests.
    people: Mapped[list] = mapped_column(JSON, default=list)
    guest_link: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    gone_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class DrawerBundle(Base):
    """The window of 15 minutes for the mail "Neues in „…“" (TRANS-8 AC-3): it opens with the first new file of a
    drawer; every new file until ``opened_at`` + 15 minutes joins it. When it ends, each person gets one mail with
    the files of it still unseen, and the row goes (``services/news.py``)."""

    __tablename__ = "drawer_bundles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drawer_id: Mapped[int] = mapped_column(ForeignKey("drawers.id", ondelete="CASCADE"), index=True)
    opened_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, index=True)


class Unseen(Base):
    """A file somebody else put in that this account has not opened, downloaded or marked seen yet: "Neu" (TRANS-8
    AC-1). It goes when the account sees it (AC-2, AC-6), with the file, the drawer or the account's access (EC-1,
    EC-5); ``bundle_id`` names the window whose mail still has to tell of it."""

    __tablename__ = "unseen_files"
    __table_args__ = (UniqueConstraint("account_id", "entry_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), index=True)
    drawer_id: Mapped[int] = mapped_column(ForeignKey("drawers.id", ondelete="CASCADE"), index=True)
    bundle_id: Mapped[int | None] = mapped_column(ForeignKey("drawer_bundles.id", ondelete="SET NULL"), nullable=True,
                                                  index=True)


class GuestVisit(Base):
    """A visit of a guest over the drawer's link for guests (TRANS-10): one browser tab, from opening the page until
    it closes (reloading stays the same visit, a new tab or a later return is a new one). The guest page of TRANS-10
    makes the rows and keeps ``key`` in the tab; here it is only the form a pickup by a guest hangs on (TRANS-9 AC-2,
    EC-13: "Gast über Link", one line per visit)."""

    __tablename__ = "guest_visits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drawer_id: Mapped[int] = mapped_column(ForeignKey("drawers.id", ondelete="CASCADE"), index=True)
    #: The visit's secret, as the tab keeps it.
    key: Mapped[str] = mapped_column(String(64), unique=True)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    #: When a first file of this visit arrived completely: from then on the visit used up one pickup of the link
    #: (TRANS-10), however many files follow. None before.
    counted_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: The link it came over (a revoked link takes its visits' access with it; their pickups stay).
    link_id: Mapped[int | None] = mapped_column(ForeignKey("guest_links.id", ondelete="SET NULL"), nullable=True,
                                                index=True)
    #: The mark of the link's password the visit gave (``DrawerLink.password_mark``); "" before any.
    pass_mark: Mapped[str] = mapped_column(String(32), default="", server_default="")


class Pickup(Base):
    """Somebody downloaded a file completely, alone or in a ZIP (TRANS-9 AC-1, AC-4, EC-1): one row per file and
    account with the last time (EC-13), one per file and guest visit. A folder carries a row with ``as_zip`` when it
    came as a ZIP (AC-6). The owner and whoever put a file in never pick it up (EC-3, EC-12). The rows stay when the
    share ends; an account gone for good leaves its rows without a name ("gelöschtes Konto", EC-14). They go with the
    file (EC-10) and come back with a backup (EC-15)."""

    __tablename__ = "pickups"
    __table_args__ = (
        UniqueConstraint("entry_id", "account_id", name="uq_pickups_account"),
        UniqueConstraint("entry_id", "visit_id", name="uq_pickups_visit"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drawer_id: Mapped[int] = mapped_column(ForeignKey("drawers.id", ondelete="CASCADE"), index=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), index=True)
    #: The account that picked it up; None for a guest, or once the account is gone for good.
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True,
                                                   index=True)
    #: A guest over the link ("Gast über Link"); ``visit_id`` names the visit while it is kept.
    guest: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    visit_id: Mapped[int | None] = mapped_column(ForeignKey("guest_visits.id", ondelete="SET NULL"), nullable=True)
    #: A folder that came as a ZIP ("✓ Nora (als ZIP)", AC-6).
    as_zip: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class Delivery(Base):
    """How much of a file went out to one account or one guest visit so far, as one piece from its first byte
    (TRANS-9 EC-1): a download that broke off and goes on with a range adds to it, and once it reaches the end of the
    file the file counts as picked up and the row goes. A range that starts beyond it (``bytes=-1``) adds nothing."""

    __tablename__ = "deliveries"
    __table_args__ = (
        UniqueConstraint("entry_id", "account_id", name="uq_deliveries_account"),
        UniqueConstraint("entry_id", "visit_id", name="uq_deliveries_visit"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=True)
    visit_id: Mapped[int | None] = mapped_column(ForeignKey("guest_visits.id", ondelete="CASCADE"), nullable=True)
    #: Bytes from the first on that went out without a gap.
    upto: Mapped[int] = mapped_column(BigInteger, default=0)
    at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class PickupBundle(Base):
    """The window of 15 minutes for the mail about first pickups (TRANS-9 AC-3), as ``DrawerBundle`` for new files: it
    opens with the first file of a drawer picked up for the first time; when it ends, its owner gets one mail."""

    __tablename__ = "pickup_bundles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drawer_id: Mapped[int] = mapped_column(ForeignKey("drawers.id", ondelete="CASCADE"), index=True)
    opened_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, index=True)


class PickupNotice(Base):
    """A file picked up for the first time, waiting in its window for the mail (AC-3). Only the first pickup of a
    file makes one (EC-5); it goes with the file (EC-10) or when the window's mail went."""

    __tablename__ = "pickup_notices"
    __table_args__ = (UniqueConstraint("entry_id", name="uq_pickup_notices_entry"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bundle_id: Mapped[int] = mapped_column(ForeignKey("pickup_bundles.id", ondelete="CASCADE"), index=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"))
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    guest: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class DrawerLink(Base):
    """The drawer's one link for guests (TRANS-10 AC-8): what the shared module teilen keeps of it (the hash of the
    token, the token sealed with the server's key, since when, by whom) and what nextrans adds beside it: a password
    (hashed like an account's, ``password_mark`` changes with every new one) and a limit of pickups. It lasts as long
    as the drawer, or in a drawer that stays until its own ``until`` (TRANS-14); revoked or lapsed, the row goes and a
    new link gets a new address (EC-6)."""

    __tablename__ = "guest_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drawer_id: Mapped[int] = mapped_column(ForeignKey("drawers.id", ondelete="CASCADE"), unique=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    sealed: Mapped[str] = mapped_column(String(400))
    since: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    by_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255), default="", server_default="")
    #: Changes with every password set; a visit that gave an older one asks again (AC-13). "" without a password.
    password_mark: Mapped[str] = mapped_column(String(32), default="", server_default="")
    #: "Höchstens N-mal abholen"; None for no limit.
    pickup_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: In a drawer that stays (TRANS-14 AC-15): the moment the link stops holding, to the minute; None in a drawer that
    #: runs out, where the link lasts as long as the drawer.
    until: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)


class Mailbox(Base):
    """The drawer's one mailbox (TRANS-11 AC-7): an address through which guests drop files, up to ``limit_bytes`` in
    all, optionally behind a password. Closed, the row goes; what came stays in the drawer (AC-6), a new mailbox gets
    a new address (EC-13)."""

    __tablename__ = "mailboxes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drawer_id: Mapped[int] = mapped_column(ForeignKey("drawers.id", ondelete="CASCADE"), unique=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    sealed: Mapped[str] = mapped_column(String(400))
    since: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    by_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    limit_bytes: Mapped[int] = mapped_column(BigInteger)
    password_hash: Mapped[str] = mapped_column(String(255), default="", server_default="")
    password_mark: Mapped[str] = mapped_column(String(32), default="", server_default="")
    #: In a drawer that stays (TRANS-14 AC-16): the moment the mailbox closes by itself; None in a drawer that runs out.
    until: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)


class MailboxGuest(Base):
    """One browser that dropped into a mailbox (TRANS-11 AC-3, EC-4): its key lives in the browser's own storage; it
    sees and removes only what it dropped, until the mailbox closes or the drawer runs out."""

    __tablename__ = "mailbox_guests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mailbox_id: Mapped[int] = mapped_column(ForeignKey("mailboxes.id", ondelete="CASCADE"), index=True)
    #: The hash of the browser's key.
    key: Mapped[str] = mapped_column(String(64), unique=True)
    pass_mark: Mapped[str] = mapped_column(String(32), default="", server_default="")
    started_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class MailboxUpload(Base):
    """A file on its way in through a mailbox: its ``Upload`` (counted in the room of the drawer's owner, AC-10, and
    in what the mailbox holds from its first byte, EC-14), the mailbox, the guest and the name the guest gave."""

    __tablename__ = "mailbox_uploads"

    upload_id: Mapped[str] = mapped_column(ForeignKey("uploads.id", ondelete="CASCADE"), primary_key=True)
    mailbox_id: Mapped[int] = mapped_column(ForeignKey("mailboxes.id", ondelete="CASCADE"), index=True)
    guest_id: Mapped[int] = mapped_column(ForeignKey("mailbox_guests.id", ondelete="CASCADE"), index=True)
    guest_name: Mapped[str] = mapped_column(String(100), default="", server_default="")


class MailboxBundle(Base):
    """The window of 15 minutes for the owner's mail "Etwas ist im Briefkasten" (TRANS-11 AC-9), as for new files."""

    __tablename__ = "mailbox_bundles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drawer_id: Mapped[int] = mapped_column(ForeignKey("drawers.id", ondelete="CASCADE"), index=True)
    opened_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, index=True)


class MailboxNotice(Base):
    """What the window's mail tells: a file that came (``in``), or one that no longer fitted (``full``, AC-4)."""

    __tablename__ = "mailbox_notices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bundle_id: Mapped[int] = mapped_column(ForeignKey("mailbox_bundles.id", ondelete="CASCADE"), index=True)
    entry_id: Mapped[int | None] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), nullable=True)
    kind: Mapped[str] = mapped_column(String(8))
    name: Mapped[str] = mapped_column(String(255), default="")
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    guest_name: Mapped[str] = mapped_column(String(100), default="", server_default="")


class ExpiredGuestToken(Base):
    """The address of a link or mailbox of a drawer that ran out, by its hash: its page says "abgelaufen" (TRANS-10
    EC-2, TRANS-11 EC-2) as long as the drawer's note is kept, never its name."""

    __tablename__ = "expired_guest_tokens"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    expired_id: Mapped[int] = mapped_column(ForeignKey("expired_drawers.id", ondelete="CASCADE"), index=True)


class LapsedGuestToken(Base):
    """The address of a link or mailbox whose own time in a drawer that stays ran out (TRANS-14 AC-17): its page says
    "abgelaufen" like one of a drawer that ran out, never a name. Kept as long as the note of a drawer that ran out."""

    __tablename__ = "lapsed_guest_tokens"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    lapsed_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, index=True)


class ChangeClock(Base):
    """The clock of changes (SRV-7), one row: ``seq`` counts every change of a drawer, an entry, a share and what the
    lists show of them, ``epoch`` names this run of the count (a restored backup starts a new one, so no anchor of
    before matches), ``floor`` is the highest stamp of a tombstone already cleared away: an anchor below it may miss a
    deletion and has to load anew."""

    __tablename__ = "change_clock"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    epoch: Mapped[str] = mapped_column(String(32), default="", server_default="")
    seq: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    floor: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ChangeGone(Base):
    """A tombstone (SRV-7): an entry deleted (``kind`` entry, for everybody who sees its drawer), or a drawer gone for
    one account (``kind`` drawer: deleted, ran out, or no longer shared with it). Written by the database
    (``change_triggers.py``); ``at`` is set by the round that clears them after ``services/changes.KEEP_DAYS``."""

    __tablename__ = "change_gone"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(8))
    object_id: Mapped[int] = mapped_column(Integer)
    drawer_id: Mapped[int] = mapped_column(Integer)
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    #: For a drawer: ``deleted``, ``expired`` or ``unshared``.
    reason: Mapped[str] = mapped_column(String(16), default="", server_default="")
    at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)


def _never_again(base: type[Base]) -> list[str]:
    """Every table here with a number of its own counts on and never hands out a number again (``AUTOINCREMENT``).

    Without it SQLite gives the highest number once more after the highest row went: a drawer that ran out and a new
    one would share an id, the old link ``/d/<id>`` would open the new drawer instead of "abgelaufen", and a picture
    the browser kept for ``/entries/<id>/thumb`` would show for another file (TRANS-5, TRANS-6). Answers the tables,
    for ``db.init_db`` to rebuild those of an older database.
    """
    names = []
    for table in base.metadata.tables.values():
        if table.name not in _OWN_TABLES:
            continue
        keys = list(table.primary_key.columns)
        if len(keys) == 1 and isinstance(keys[0].type, Integer) and keys[0].autoincrement is not False:
            table.dialect_options["sqlite"]["autoincrement"] = True
            names.append(table.name)
    return names


_OWN_TABLES = {cls.__tablename__ for cls in Base.__subclasses__() if cls.__module__ == __name__}
NEVER_AGAIN = _never_again(Base)
