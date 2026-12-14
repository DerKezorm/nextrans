"""nextrans's own words in its mails (``app/texts/<language>.json``: the notice "Läuft morgen ab", TRANS-6 AC-1; the
disk nearly full, TRANS-12 AC-10), and how a mail writes a moment and a size: in the receiver's language and time zone,
as the page does ("Fr, 11.12." and "20:30"; "2,3 GB" in 1024s).

The frame of every mail (logo, heading, button, footer) is the shared post module's (``nexpost.app_letters``).
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

logger = logging.getLogger("nextrans.texts")

FOLDER = Path(__file__).resolve().parents[1] / "texts"
#: The languages nextrans has words in; any other falls back to English.
LANGUAGES = ("de", "en")


@cache
def _load(language: str) -> dict[str, Any]:
    return json.loads((FOLDER / f"{language}.json").read_text(encoding="utf-8"))


def words(language: str) -> dict[str, Any]:
    code = (language or "").split("-")[0].lower()
    return _load(code if code in LANGUAGES else "en")


def language_of(language: str) -> str:
    code = (language or "").split("-")[0].lower()
    return code if code in LANGUAGES else "en"


def zone(name: str | None) -> ZoneInfo:
    """A time zone by its name (the browser's, ``Europe/Berlin``); else the server's (``TZ``), else UTC."""
    for candidate in (name, os.environ.get("TZ")):
        if candidate:
            try:
                return ZoneInfo(candidate)
            except (ZoneInfoNotFoundError, ValueError):
                continue
    return ZoneInfo("UTC")


def day(moment: datetime, language: str, where: ZoneInfo) -> str:
    """"Fr, 11.12." / "Fri, 11/12"."""
    local = moment.astimezone(where)
    weekday = words(language)["weekdays"][local.weekday()]
    if language_of(language) == "de":
        return f"{weekday}, {local.day}.{local.month}."
    return f"{weekday}, {local.day}/{local.month}"


def time_of_day(moment: datetime, where: ZoneInfo) -> str:
    """"20:30"."""
    return moment.astimezone(where).strftime("%H:%M")


def size(count: int, language: str) -> str:
    """Bytes as the page writes them (``lib/format.ts``): 1024s, from MB one decimal below 100 ("2,3 GB", "780 GB")."""
    units = words(language)["units"]
    value = float(max(0, count))
    index = 0
    while value >= 1024 and index < len(units) - 1:
        value /= 1024
        index += 1
    text = f"{value:.1f}" if index >= 2 and value < 100 else f"{value:.0f}"
    text = text.removesuffix(".0")
    if language_of(language) == "de":
        text = text.replace(".", ",")
    return f"{text} {units[index]}"


def fill(text: str, **values: object) -> str:
    """``{name}`` replaced; a name in it is only text (the mail module escapes it in the HTML)."""
    for key, value in values.items():
        text = text.replace("{" + key + "}", str(value))
    return text
