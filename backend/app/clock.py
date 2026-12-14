"""The server's clock. Every deadline of nextrans goes by it (TRANS-6 EC-5: the server's clock counts), and a test moves
it instead of waiting (``shift``, ``reset``): a drawer runs out, a notice falls due, a day passes, at once.

Nothing outside the tests moves it; ``now`` is the system's time in UTC then.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

_offset = timedelta(0)


def now() -> datetime:
    return datetime.now(UTC) + _offset


def shift(delta: timedelta) -> None:
    """The clock runs on from ``delta`` later (the tests)."""
    global _offset
    _offset += delta


def reset() -> None:
    global _offset
    _offset = timedelta(0)
