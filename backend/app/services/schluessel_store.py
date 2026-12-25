"""nextrans's side of the shared key module ``vendor/nexschluessel``: its ``AppConfig`` and the ``Store`` over
``api_keys``.

The module makes, lists, changes, revokes, blocks and unblocks keys the same in every nex app and checks a presented
one (``deps.require_account``); the rows stay in nextrans's own table ``api_keys`` (``models.ApiKey``). Only API keys:
nextrans has no MCP (TRANS-1), so no kind ``mcp`` and no connected programs; the switches ``api`` and, for the
iPhone and iPad app (module geraete), ``app`` and ``pairing``.

A key acts as its account and never sees more. What each right reaches (``deps.KEY_RIGHTS``):

* ``read`` ("Lesen"): list drawers and what is in them, download and look at files, who the key acts for;
* ``upload`` ("Lesen und hochladen"): that, and put files and folders into drawers the account may edit (tus);
* ``write`` ("Lesen und schreiben"): everything the account may do in the browser, except its own settings, the
  server's, backups and keys (``browser_only``).

Prefix ``ntr_``, SHA-256 hex of the whole key, lifetimes 30, 90, 365 days or never (the module's). The keys of
paired devices (``trd_``, ``api_tokens``, the module geraete, ``services/geraete.py``) are no keys of this module.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from types import MappingProxyType

from fastapi import Request
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..db import SessionLocal, note
from ..models import Account, ApiKey
from ..security import account_out
from ..vendor import nexschluessel
from ..vendor.nexschluessel import Area, Holder, Key, KeyChange, NewKey
from . import settings_service

#: The prefix of every key of nextrans.
PREFIX = "ntr_"
#: The rights in their order, each one reaching what the one before reaches and more.
RIGHTS = (nexschluessel.RIGHT_READ, nexschluessel.RIGHT_UPLOAD, nexschluessel.RIGHT_WRITE)

CONFIG = nexschluessel.AppConfig(
    app_name="nextrans",
    kinds=(nexschluessel.KeyKind(id=nexschluessel.KIND_API, prefix=PREFIX, rights=RIGHTS),),
    # "api" for the keys; "app" and "pairing" for the iPhone and iPad app (module geraete, ``services/geraete.py``).
    switches=(nexschluessel.SWITCH_API, nexschluessel.SWITCH_APP, nexschluessel.SWITCH_PAIRING),
    # nextrans's routes for programs are its own (``/api/drawers``, ``/api/uploads`` …), not a separate ``/api/v1``.
    api_path="/api",
    # A key that does not work answers as an unknown one always did here (``sign_in_required``, 401); the module's code
    # travels along as ``key_code``.
    error_codes=MappingProxyType({"token_invalid": "sign_in_required"}),
)

#: The operator's switch under the name nextrans stores it by.
SWITCH_KEYS = {nexschluessel.SWITCH_API: "api_enabled", nexschluessel.SWITCH_APP: "app_enabled",
               nexschluessel.SWITCH_PAIRING: "app_pairing_allowed"}


def _aware(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _key(row: ApiKey) -> Key:
    return Key(
        id=row.id,
        account_id=row.account_id,
        kind=nexschluessel.KIND_API,
        name=row.name,
        right=row.right if row.right in RIGHTS else nexschluessel.RIGHT_READ,
        prefix=row.prefix,
        created_at=_aware(row.created_at),
        last_used_at=_aware(row.last_used_at),
        expires_at=_aware(row.expires_at),
        blocked_at=_aware(row.blocked_at),
    )


class SchluesselStore:
    """``nexschluessel.Store`` over ``api_keys``, inside one session (one request)."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def _rows(self, *where: object) -> list[Key]:
        query = select(ApiKey).where(*where).order_by(ApiKey.id.desc())  # type: ignore[arg-type]
        return [_key(row) for row in self.db.scalars(query)]

    def keys_of(self, account_id: object) -> list[Key]:
        return self._rows(ApiKey.account_id == int(str(account_id)))

    def all_keys(self) -> list[Key]:
        return self._rows()

    def key(self, key_id: object) -> Key | None:
        row = self.db.get(ApiKey, int(str(key_id)))
        return _key(row) if row is not None else None

    def key_by_hash(self, token_hash: str) -> Key | None:
        row = self.db.scalar(select(ApiKey).where(ApiKey.token_hash == token_hash))
        return _key(row) if row is not None else None

    def add_key(self, new: NewKey) -> Key:
        row = ApiKey(account_id=int(str(new.account_id)), name=new.name, right=new.right, token_hash=new.token_hash,
                     prefix=new.prefix, created_at=new.created_at, expires_at=new.expires_at)
        self.db.add(row)
        self.db.flush()
        return _key(row)

    def change_key(self, key_id: object, change: KeyChange) -> Key:
        row = self.db.get(ApiKey, int(str(key_id)))
        assert row is not None
        if change.name is not None:
            row.name = change.name
        if change.right is not None:
            row.right = change.right
        self.db.flush()
        return _key(row)

    def remove_key(self, key_id: object) -> None:
        row = self.db.get(ApiKey, int(str(key_id)))
        if row is not None:
            self.db.delete(row)
            self.db.flush()

    def set_blocked(self, key_id: object, when: datetime | None) -> None:
        row = self.db.get(ApiKey, int(str(key_id)))
        if row is not None:
            row.blocked_at = when
            self.db.flush()

    def touch(self, key_id: object, when: datetime) -> None:
        """Only a note (``db.note``): the program reads on while another writer holds the database."""
        note(self.db, lambda: self.db.execute(update(ApiKey).where(ApiKey.id == int(str(key_id)))
                                              .values(last_used_at=when)))

    def holder(self, account_id: object) -> Holder | None:
        row = self.db.get(Account, int(str(account_id)))
        if row is None:
            return None
        return Holder(id=row.id, name=row.name, display_name=row.display_name or "", out=account_out(row))

    def areas_of(self, account_id: object, kind: str) -> list[Area]:
        """A key reaches what its account reaches: no areas to choose."""
        return []

    def keys_wait(self, account_id: object) -> bool:
        """The account owes a second factor, by the rule of the shared account module (``second_factor`` without a
        session: a provider's check for one sign-in does not count for keys)."""
        from ..vendor import nexkonten
        from .konten_store import KontenStore

        return KontenStore(self.db).second_factor(int(str(account_id))) == nexkonten.SECOND_FACTOR_REQUIRED

    def switch(self, name: str) -> bool:
        return bool(settings_service.get(self.db, SWITCH_KEYS[name]))

    def set_switch(self, name: str, on: bool) -> None:
        settings_service.save(self.db, {SWITCH_KEYS[name]: bool(on)}, commit=False)

    def commit(self) -> None:
        self.db.commit()

    def rollback(self) -> None:
        self.db.rollback()


def store() -> Iterator[SchluesselStore]:
    """The dependency of the module's routes: one session per request."""
    with SessionLocal() as db:
        yield SchluesselStore(db)


def address(request: Request) -> str:
    """The address programs use: the operator's public address, else the one this request came to."""
    with SessionLocal() as db:
        return settings_service.public_url(db) or str(request.base_url).rstrip("/")
