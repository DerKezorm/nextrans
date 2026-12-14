"""``Idempotency-Key`` on the routes that make something (nextrans-ios, SRV-10): a new drawer, a folder, an upload (tus
creation), the link for guests in one step. The app sends a UUID with each; a second request with the same key from the
same account within ``KEEP`` (a retry after a lost answer, a background upload started again) gets the same thing back,
never a second drawer and never a file " (2)". The same key with another request (another drawer, another length) is
refused with ``idempotency_key_reused``. Without the header nothing changes.

One process serves nextrans, so a lock of the process holds two requests with the same key apart: the second waits
for the first and then finds its answer. The rows go with the hourly cleanup round after ``KEEP``.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

from fastapi import Request
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..errors import error
from ..models import IdempotentAnswer, utcnow
from . import cleanup

HEADER = "Idempotency-Key"
#: How long a key is remembered.
KEEP = timedelta(days=7)
#: What a key may look like: a UUID, or any other 8 to 64 letters, digits, ``-`` and ``_``.
_KEY = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

DRAWER = "drawer"
FOLDER = "folder"
UPLOAD = "upload"
#: The link for guests in one step (SRV-9): the target says whether the first request made it or found it.
GUEST_LINK = "guest_link"

_lock = threading.Lock()
#: The lock of each key in use and how many requests wait for it.
_held: dict[tuple[int, str], tuple[threading.Lock, int]] = {}


def key_of(request: Request) -> str:
    """The request's key, or "" without one; a malformed one is refused (400 ``invalid_input``)."""
    raw = request.headers.get(HEADER)
    if raw is None:
        return ""
    text = raw.strip()
    if not _KEY.match(text):
        raise error("invalid_input", "The input is not valid.", 400, fields=[HEADER])
    return text


def fingerprint(kind: str, values: dict[str, Any]) -> str:
    """What the request asked for, so that the same key with another request is told apart."""
    body = json.dumps({"kind": kind, **values}, sort_keys=True, default=str, ensure_ascii=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


@contextmanager
def held(account_id: int, key: str) -> Iterator[None]:
    """Two requests of one account with the same key one after the other, never at once."""
    if not key:
        yield
        return
    name = (account_id, key)
    with _lock:
        lock, waiting = _held.get(name, (threading.Lock(), 0))
        _held[name] = (lock, waiting + 1)
    try:
        with lock:
            yield
    finally:
        with _lock:
            lock, waiting = _held[name]
            if waiting <= 1:
                del _held[name]
            else:
                _held[name] = (lock, waiting - 1)


def found(db: Session, account_id: int, key: str, kind: str, request: str) -> IdempotentAnswer | None:
    """The answer to ``key`` within ``KEEP``, or None; another kind or request under the key is refused (409)."""
    if not key:
        return None
    row = db.scalar(select(IdempotentAnswer).where(IdempotentAnswer.account_id == account_id,
                                                   IdempotentAnswer.key == key))
    if row is None:
        return None
    if row.created_at < utcnow() - KEEP:
        db.delete(row)
        db.commit()
        return None
    if row.kind != kind or row.request != request:
        raise error("idempotency_key_reused", "This Idempotency-Key was used for another request.", 409)
    return row


def remember(db: Session, account_id: int, key: str, kind: str, request: str, target: str,
             entry: int | None = None) -> None:
    """``key`` made ``target`` (and, for an empty file, at once ``entry``). Replaces an answer whose thing is gone."""
    if not key:
        return
    db.execute(delete(IdempotentAnswer).where(IdempotentAnswer.account_id == account_id,
                                              IdempotentAnswer.key == key))
    db.add(IdempotentAnswer(account_id=account_id, key=key, kind=kind, request=request, target=str(target),
                            entry=entry))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()


def upload_finished(db: Session, upload_id: str, entry_id: int) -> None:
    """An upload became an entry: a retry of its creation answers "all there" with the entry."""
    db.execute(update(IdempotentAnswer).where(IdempotentAnswer.kind == UPLOAD, IdempotentAnswer.target == upload_id)
               .values(entry=entry_id))


def sweep() -> None:
    with SessionLocal() as db:
        db.execute(delete(IdempotentAnswer).where(IdempotentAnswer.created_at < utcnow() - KEEP))
        db.commit()


cleanup.register("idempotency", sweep, every=3600)
