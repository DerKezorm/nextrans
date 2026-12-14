"""The clock of changes (SRV-7): triggers of the database that stamp every change the lists of the app show.

Every change moves the clock (``change_clock``) on and stamps what changed, inside the transaction that changes it:
a drawer, an entry, a share, "Neu" and pickups of an entry, the link and the mailbox of a drawer, the name and
picture of a person. Deletions leave tombstones (``change_gone``). The database does it itself, so no way of changing
a row (the ORM, a bulk delete, a cascade of a foreign key, a step after a restore) can forget it. SQLite lets one
transaction write at a time, so the stamps come committed in their order: whoever reads the clock and then the rows
above an anchor misses nothing (``services/changes.py``).

The statements are fixed text without any value from outside.
"""

# ruff: noqa: S608

from __future__ import annotations

#: Makes the clock if it is not there yet (a fresh database, the tests empty every table) and moves it on. Not with
#: ``INSERT OR IGNORE``: inside a trigger the conflict clause of the statement that fired it wins (an upsert of the
#: pickups would turn the ignore into an abort).
_TICK = ("INSERT INTO change_clock (id, epoch, seq, floor) SELECT 1, lower(hex(randomblob(8))), 0, 0 "
         "WHERE NOT EXISTS (SELECT 1 FROM change_clock WHERE id = 1); "
         "UPDATE change_clock SET seq = seq + 1 WHERE id = 1;")
_NOW = "(SELECT seq FROM change_clock WHERE id = 1)"


def _stamp_drawer(drawer: str) -> str:
    return f"UPDATE drawers SET seq = {_NOW} WHERE id = {drawer};"


def _stamp_entry(entry: str) -> str:
    return (f"UPDATE entries SET seq = {_NOW} WHERE id = {entry}; "
            f"UPDATE drawers SET seq = {_NOW} WHERE id = (SELECT drawer_id FROM entries WHERE id = {entry});")


def _trigger(name: str, when: str, body: str) -> str:
    return f"CREATE TRIGGER {name} {when} BEGIN {_TICK} {body} END"


_DRAWER_THERE = "EXISTS (SELECT 1 FROM drawers WHERE id = OLD.drawer_id)"
_ENTRY_THERE = "EXISTS (SELECT 1 FROM entries WHERE id = OLD.entry_id)"
_GONE = "INSERT INTO change_gone (seq, kind, object_id, drawer_id, account_id, reason)"

#: The triggers by name; ``db.init_db`` drops and makes them anew at every start.
CHANGE_TRIGGERS: dict[str, str] = {
    "nx_change_drawer_made": _trigger("nx_change_drawer_made", "AFTER INSERT ON drawers", _stamp_drawer("NEW.id")),
    "nx_change_drawer_changed": _trigger(
        "nx_change_drawer_changed",
        "AFTER UPDATE OF owner_id, name, color, icon, expires_at, content_days ON drawers", _stamp_drawer("NEW.id")),
    # Before the drawer goes, while its shares are still there: one tombstone for its owner and each person.
    "nx_change_drawer_gone": _trigger(
        "nx_change_drawer_gone", "BEFORE DELETE ON drawers",
        f"{_GONE} SELECT {_NOW}, 'drawer', OLD.id, OLD.id, account_id, "
        "CASE WHEN EXISTS (SELECT 1 FROM expired_drawers WHERE id = OLD.id) THEN 'expired' ELSE 'deleted' END "
        "FROM (SELECT OLD.owner_id AS account_id UNION SELECT account_id FROM drawer_shares "
        "WHERE drawer_id = OLD.id);"),
    "nx_change_entry_made": _trigger(
        "nx_change_entry_made", "AFTER INSERT ON entries",
        f"UPDATE entries SET seq = {_NOW} WHERE id = NEW.id; {_stamp_drawer('NEW.drawer_id')}"),
    "nx_change_entry_changed": _trigger(
        "nx_change_entry_changed",
        "AFTER UPDATE OF drawer_id, parent_id, kind, name, size, blob, added_by, missing, via_mailbox, guest_name "
        "ON entries",
        f"UPDATE entries SET seq = {_NOW} WHERE id = NEW.id; {_stamp_drawer('NEW.drawer_id')}"),
    # A drawer that goes takes its entries along: its own tombstone says enough.
    "nx_change_entry_gone": _trigger(
        "nx_change_entry_gone", f"AFTER DELETE ON entries WHEN {_DRAWER_THERE}",
        f"{_GONE} VALUES ({_NOW}, 'entry', OLD.id, OLD.drawer_id, NULL, 'deleted'); "
        f"{_stamp_drawer('OLD.drawer_id')}"),
    "nx_change_share_made": _trigger(
        "nx_change_share_made", "AFTER INSERT ON drawer_shares",
        f"UPDATE drawer_shares SET seq = {_NOW} WHERE id = NEW.id; {_stamp_drawer('NEW.drawer_id')}"),
    "nx_change_share_changed": _trigger(
        "nx_change_share_changed", "AFTER UPDATE OF drawer_id, account_id, level ON drawer_shares",
        f"UPDATE drawer_shares SET seq = {_NOW} WHERE id = NEW.id; {_stamp_drawer('NEW.drawer_id')}"),
    "nx_change_share_gone": _trigger(
        "nx_change_share_gone", f"AFTER DELETE ON drawer_shares WHEN {_DRAWER_THERE}",
        f"{_GONE} VALUES ({_NOW}, 'drawer', OLD.drawer_id, OLD.drawer_id, OLD.account_id, 'unshared'); "
        f"{_stamp_drawer('OLD.drawer_id')}"),
    # "Neu" for somebody (TRANS-8) and who picked up what (TRANS-9) show on the entry.
    "nx_change_unseen_made": _trigger("nx_change_unseen_made", "AFTER INSERT ON unseen_files",
                                      _stamp_entry("NEW.entry_id")),
    "nx_change_unseen_gone": _trigger("nx_change_unseen_gone", f"AFTER DELETE ON unseen_files WHEN {_ENTRY_THERE}",
                                      _stamp_entry("OLD.entry_id")),
    "nx_change_pickup_made": _trigger("nx_change_pickup_made", "AFTER INSERT ON pickups", _stamp_entry("NEW.entry_id")),
    "nx_change_pickup_changed": _trigger("nx_change_pickup_changed", "AFTER UPDATE ON pickups",
                                         _stamp_entry("NEW.entry_id")),
    # The link for guests and the mailbox show in the head of the drawer for its owner (TRANS-10, TRANS-11).
    **{
        f"nx_change_{table}_{what}": _trigger(
            f"nx_change_{table}_{what}",
            f"AFTER {event} ON {table}" + (f" WHEN {_DRAWER_THERE}" if event == "DELETE" else ""),
            _stamp_drawer(f"{'OLD' if event == 'DELETE' else 'NEW'}.drawer_id"))
        for table in ("guest_links", "mailboxes")
        for what, event in (("made", "INSERT"), ("changed", "UPDATE"), ("gone", "DELETE"))
    },
    # A name or a picture of a person shows on the drawers it owns or is shared with, on what it put in and picked up.
    "nx_change_person_changed": _trigger(
        "nx_change_person_changed", "AFTER UPDATE OF name, display_name, avatar_at, deleted_at ON accounts",
        f"UPDATE entries SET seq = {_NOW} WHERE added_by = NEW.id "
        "OR id IN (SELECT entry_id FROM pickups WHERE account_id = NEW.id); "
        f"UPDATE drawers SET seq = {_NOW} WHERE owner_id = NEW.id "
        "OR id IN (SELECT drawer_id FROM drawer_shares WHERE account_id = NEW.id) "
        "OR id IN (SELECT drawer_id FROM entries WHERE added_by = NEW.id) "
        "OR id IN (SELECT drawer_id FROM pickups WHERE account_id = NEW.id);"),
}
