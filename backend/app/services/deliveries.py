"""Whether a file arrived completely (TRANS-9 EC-1, TRANS-10 EC-19): only a person who got the whole file picked it up.

A download that went out from the first byte to the last is complete at once. A browser that lost its connection goes
on with a range from where it stopped, and download programs fetch a file in pieces: per account or guest visit and
file the server keeps how far the file went out **without a gap from its first byte** (``Delivery.upto``). A piece
that starts inside it or right at its end makes it longer; once it reaches the end of the file, the file is complete
and the row goes. A piece that starts beyond it adds nothing: ``Range: bytes=-1`` alone never counts.
"""

from __future__ import annotations

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.sqlite import insert

from ..models import utcnow
from ..models_drawers import Delivery


def _whose(account_id: int | None, visit_id: int | None) -> tuple[str, int]:
    if (account_id is None) == (visit_id is None):
        raise ValueError("A delivery belongs to an account or to a guest visit.")
    return ("account_id", account_id) if account_id is not None else ("visit_id", visit_id)  # type: ignore[return-value]


def note(entry_id: int, size: int, start: int, sent: int, *, account_id: int | None = None,
         visit_id: int | None = None) -> bool:
    """``sent`` bytes of the file went out from ``start`` on. Answers whether the file arrived completely now."""
    from ..db import SessionLocal

    column, who = _whose(account_id, visit_id)
    where = (Delivery.entry_id == entry_id, getattr(Delivery, column) == who)
    with SessionLocal() as db:
        if start == 0 and sent >= size:
            db.execute(delete(Delivery).where(*where))
            db.commit()
            return True
        upto = db.scalar(select(Delivery.upto).where(*where)) or 0
        if start > upto or sent <= 0:
            return False
        reached = max(upto, start + sent)
        if reached >= size:
            db.execute(delete(Delivery).where(*where))
            db.commit()
            return True
        statement = insert(Delivery).values(entry_id=entry_id, upto=reached, at=utcnow(), **{column: who})
        db.execute(statement.on_conflict_do_update(
            index_elements=["entry_id", column],
            set_={"upto": func.max(Delivery.upto, statement.excluded.upto), "at": statement.excluded.at}))
        db.commit()
    return False
