"""SQLite connection and the addition of new columns at start.

There is no Alembic. New tables come from ``create_all``, new columns from ``_add_missing_columns``.
Renaming or dropping never happens automatically. One rebuild exists: a table of the drawers made before it counted
with ``AUTOINCREMENT``, or with a column that may now stay empty (``drawers.expires_at`` since TRANS-14), is copied
once into one as the model has it (``_count_on``), rows and numbers unchanged.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from enum import Enum
from typing import Any

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from . import (
    change_triggers,
    models_accounts,  # noqa: F401  (its tables belong to the schema of every start)
    models_drawers,  # the drawers, TRANS-2 and on
)
from .config import get_settings
from .models import Base
from .services.storage import check_data_dir, named_data_dir

logger = logging.getLogger("nextrans.db")

_settings = get_settings()
check_data_dir(_settings.data_dir, named=named_data_dir())

#: How long a write waits for another one to finish. Every writer keeps its transactions short; this is the margin
#: for a slow disk, not a wait anybody should see.
BUSY_SECONDS = 15
#: How long a mere note waits ("last used" of a key, a device, a session; ``note``): whoever reads must not wait for it.
NOTE_WAIT_MS = 250

# No pool with an upper bound: with the default pool the sixteenth concurrent request would block the event
# loop waiting for a connection. Opening a SQLite connection costs a fraction of a millisecond.
engine = create_engine(
    f"sqlite:///{_settings.database_path}",
    connect_args={"check_same_thread": False, "timeout": BUSY_SECONDS},
    poolclass=NullPool,
    # A failed statement names its values in the exception, and exceptions reach the log: never names of files or
    # hashes.
    hide_parameters=True,
)


@event.listens_for(engine, "connect")
def _pragmas(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute(f"PRAGMA busy_timeout={BUSY_SECONDS * 1000}")
    cursor.execute("PRAGMA synchronous=NORMAL")
    # What a row held is overwritten when it goes: a deleted drawer leaves no plain text behind in
    # free pages of the file.
    cursor.execute("PRAGMA secure_delete=ON")
    cursor.close()
    # SQLite's own lower() and LIKE fold only ASCII: "Ä" never met "ä". This folds like ``paths.fold``.
    dbapi_connection.create_function("nx_fold", 1, _fold, deterministic=True)
    dbapi_connection.create_function("nx_sort", 1, _sort, deterministic=True)


def _fold(value: Any) -> str | None:
    return None if value is None else unicodedata.normalize("NFC", str(value)).casefold()


#: A run of digits, compared by its value.
_DIGITS = re.compile(r"\d+")


def sort_key(value: str) -> str:
    """A text as a reader sorts it: case and accents only break ties (`Ärger` with the A, not after `Zodiac`), and
    numbers as numbers (`Topic 2` before `Topic 10`, review P4.15)."""
    folded = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(char for char in folded if not unicodedata.combining(char)).replace("ß", "ss")
    natural = _DIGITS.sub(lambda found: found.group().zfill(20), plain)
    return f"{natural}\x00{value.casefold()}"


def _sort(value: Any) -> str | None:
    return None if value is None else sort_key(str(value))


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session


def database_busy(exc: BaseException) -> bool:
    """SQLite's "database is locked" (or "busy"), however deep in the chain of causes."""
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, sqlite3.OperationalError) and ("locked" in str(seen) or "busy" in str(seen)):
            return True
        # SQLAlchemy keeps the driver's error as ``orig`` (and as the cause, when it raised it itself).
        seen = getattr(seen, "orig", None) or seen.__cause__ or seen.__context__
    return False


def note(db: Session, write: Callable[[], object]) -> bool:
    """``write`` puts down something the request does not need ("last used"), as the first write of its session. When
    another writer holds the database it waits only a moment, then the note is left out and False comes back: the next
    request puts it down. An ordinary write would wait ``BUSY_SECONDS`` and then fail, and with it a request that only
    reads (25.12.2026: ``GET /api/recent`` broke off after 15 s while the disk hung)."""
    connection = db.connection()
    connection.exec_driver_sql(f"PRAGMA busy_timeout={NOTE_WAIT_MS}")
    try:
        write()
    except OperationalError as exc:
        if not database_busy(exc):
            raise
        # Gives the connection back as well; the next statement opens one with the usual wait.
        db.rollback()
        logger.debug("The database is busy, \"last used\" is noted next time")
        return False
    connection.exec_driver_sql(f"PRAGMA busy_timeout={BUSY_SECONDS * 1000}")
    return True


# --- One connection stays open ---------------------------------------------------------------------------------------
#
# Without a pool the last connection to close removes the write-ahead log, and the next writer makes it anew: SQLite
# then waits for the disk while it holds the write lock, and on a disk that hangs every other writer gives up after
# ``BUSY_SECONDS``. So one connection stays open while the server runs, idle and without a transaction, and the log
# with it. It writes once itself: held open alone, the first writer would still make the log.

_held: Any = None
_held_lock = threading.Lock()


def held_open() -> bool:
    return _held is not None


def hold_open() -> None:
    """Opens the connection that stays (``main.lifespan``) and writes once through it. Without it the server works as
    before, only slower on a slow disk: a failure is logged, never raised."""
    global _held
    with _held_lock:
        if _held is not None:
            return
        raw: Any = None
        try:
            raw = engine.raw_connection()
            cursor = raw.cursor()
            # The app does not use this number; writing the same one again changes nothing but makes the log. No
            # transaction stays open: a PRAGMA is its own.
            version = int(cursor.execute("PRAGMA user_version").fetchone()[0])
            cursor.execute(f"PRAGMA user_version={version}")
            cursor.close()
        except (sqlite3.Error, SQLAlchemyError) as exc:
            logger.warning("The database could not be held open: %s", exc.__class__.__name__)
            if raw is not None:
                raw.close()
            return
        _held = raw


def let_go() -> None:
    """Closes it; as the last connection it takes the log into the database."""
    global _held
    with _held_lock:
        raw, _held = _held, None
        if raw is not None:
            raw.close()


@contextmanager
def released() -> Iterator[None]:
    """Nothing is held inside, for swapping the file of the database (a restore). Afterwards the connection stands
    again if it did before, on whatever file lies there then, also when the swap failed."""
    held = held_open()
    let_go()
    try:
        yield
    finally:
        if held:
            hold_open()


def init_db() -> None:
    Base.metadata.create_all(engine)
    # The triggers of the change clock name other tables in their bodies; a rebuild below drops a table they name, and
    # SQLite then refuses to rename the new one. They come back at the end.
    _drop_change_triggers()
    added = _add_missing_columns()
    _count_on()
    # create_all makes the indexes of new tables only; one added to an existing table comes here.
    for table in Base.metadata.sorted_tables:
        for table_index in table.indexes:
            table_index.create(engine, checkfirst=True)
    # What the shared account module needs of a database of an older version (only adding).
    from .services import konten_wanderung

    konten_wanderung.run(engine, added=added)
    _make_change_triggers()


def _drop_change_triggers() -> None:
    with engine.begin() as connection:
        for name in connection.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger' "
                                            "AND name LIKE 'nx_change_%'")).scalars().all():
            connection.execute(text(f'DROP TRIGGER IF EXISTS "{name}"'))


def _make_change_triggers() -> None:
    """The clock of changes (SRV-7, ``change_triggers.CHANGE_TRIGGERS``), made anew at every start: a newer version
    may have changed one."""
    _drop_change_triggers()
    with engine.begin() as connection:
        for sql in change_triggers.CHANGE_TRIGGERS.values():
            connection.exec_driver_sql(sql)


def _counts_on(sql: str | None) -> bool:
    return bool(sql) and "AUTOINCREMENT" in str(sql).upper()


def _loosened(connection: Any, name: str) -> bool:
    """Whether the model lets a column of the table stay empty that the table on disk still requires: SQLite cannot
    change that in place (a drawer that stays has no expiry, TRANS-14)."""
    table = Base.metadata.tables[name]
    required = {row[1] for row in connection.execute(text(f'PRAGMA table_info("{name}")')).all() if row[3]}
    return any(column.nullable and not column.primary_key and column.name in required for column in table.columns)


def _count_on() -> None:
    """Rebuilds the tables of ``models_drawers.NEVER_AGAIN`` that an older version made without ``AUTOINCREMENT``
    or with a column required that may now stay empty: the same rows under the same numbers, and from then on no
    number twice (TRANS-5, TRANS-6) and room for a drawer without expiry (TRANS-14). The way SQLite describes for a
    change of a table (https://sqlite.org/lang_altertable.html#otheralter): foreign keys off, a new table, the rows
    copied, the old one dropped, the new one renamed, the keys checked. A backup first."""
    with engine.connect() as connection:
        found = dict(connection.execute(text("SELECT name, sql FROM sqlite_master WHERE type = 'table'")).all())
        stale = [name for name in models_drawers.NEVER_AGAIN
                 if name in found and (not _counts_on(found[name]) or _loosened(connection, name))]
    if not stale:
        return
    from sqlalchemy.schema import CreateTable

    from .services import backups

    backups.create(kind=backups.UPDATE, note="before rebuilding tables of the drawers")
    raw = engine.raw_connection()
    try:
        cursor = raw.cursor()
        cursor.execute("PRAGMA foreign_keys=OFF")
        cursor.execute("BEGIN")
        for name in stale:
            table = Base.metadata.tables[name]
            have = {row[1] for row in cursor.execute(f'PRAGMA table_info("{name}")').fetchall()}
            columns = ", ".join(f'"{column.name}"' for column in table.columns if column.name in have)
            made = str(CreateTable(table).compile(dialect=engine.dialect)).strip()
            made = made.replace(f"CREATE TABLE {name} (", f'CREATE TABLE "_new_{name}" (', 1)
            cursor.execute(made)
            copy = f'INSERT INTO "_new_{name}" ({columns}) SELECT {columns} FROM "{name}"'  # noqa: S608  (own tables)
            cursor.execute(copy)
            cursor.execute(f'DROP TABLE "{name}"')
            cursor.execute(f'ALTER TABLE "_new_{name}" RENAME TO "{name}"')
        broken = cursor.execute("PRAGMA foreign_key_check").fetchall()
        if broken:
            raise RuntimeError(f"Foreign keys broken after the rebuild: {len(broken)}")
        cursor.execute("COMMIT")
        logger.info("Rebuilt tables of the drawers count=%d", len(stale))
    except Exception:
        raw.rollback()
        raise
    finally:
        cursor = raw.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        raw.close()


def _sql_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, Enum):
        value = value.value
    return "'" + str(value).replace("'", "''") + "'"


def _add_missing_columns() -> list[str]:
    """Adds the columns a newer version brings, with their defaults; answers which (``table.column``), so that a
    migration that belongs to a column runs exactly once, at the start that made it."""
    inspector = inspect(engine)
    missing = [
        column
        for table in Base.metadata.sorted_tables
        if inspector.has_table(table.name)
        for column in table.columns
        if column.name not in {existing["name"] for existing in inspector.get_columns(table.name)}
    ]
    if missing:
        # A schema change is the moment a backup is worth most: the way back if the new version goes wrong.
        from .services import backups

        backups.create(kind=backups.UPDATE, note="before adding columns")
    added: list[str] = []
    with engine.begin() as connection:
        for table in Base.metadata.sorted_tables:
            existing = {column["name"] for column in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in existing:
                    continue
                default = None
                if column.default is not None and not callable(column.default.arg):
                    default = column.default.arg
                if not column.nullable and default is None:
                    raise RuntimeError(
                        f"Column {table.name}.{column.name} is required but has no default. "
                        "Give it a default before starting."
                    )
                column_type = column.type.compile(dialect=engine.dialect)
                statement = f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {column_type}'
                if default is not None:
                    statement += f" DEFAULT {_sql_literal(default)}"
                connection.execute(text(statement))
                logger.info("Added column name=%s", f"{table.name}.{column.name}")
                added.append(f"{table.name}.{column.name}")
    return added
