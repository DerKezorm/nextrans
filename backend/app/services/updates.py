"""Whether a newer nextrans is out: nextrans's side of the shared module ``vendor/nexupdates`` (updates 0.1.1).

The module asks the public GitHub API for the newest release, at most once a day, and only while the operator wants it
(``update_check``; nothing stored: on, decision U9). Nothing goes out but the question itself: no names, no files,
no settings, not even the server's version. Off means "not by itself": the operator's button still asks.

nextrans has no bell (U19); its bell is a paired device of an operator (module geraete, U24 since updates 0.1.3):
only while one of them understands and wants "a new version is out" does the background look, at most once a day,
and tell those devices once per version. Otherwise the question goes out only when an operator opens "Über
nextrans" (once a day at most) or presses "Jetzt nachsehen". A member sees only the own version (U2, U15). While the
repository is not public, GitHub answers "not found" and the card says "Noch keine Veröffentlichung gefunden." (U20).
"""

from __future__ import annotations

from sqlalchemy.exc import SQLAlchemyError

from .. import __version__
from ..config import get_settings
from ..db import SessionLocal
from ..models import Setting
from ..vendor import nexupdates
from ..vendor.nexupdates import (  # noqa: F401  (the names of before stand here)
    INTERVAL,
    MAX_ANSWER,
    RETRY,
    State,
    at_setup,
    forget,
    is_newer,
    parse,
    state,
)
from . import settings_service

REPO = "DerKezorm/nextrans"
REPO_URL = f"https://github.com/{REPO}"
RELEASES_URL = f"{REPO_URL}/releases"
#: The project page: nextrans has none apart from its repository, as before (the about page leaves the row out then).
PROJECT_URL = REPO_URL
#: The setting the switch lives under, as before the module.
SWITCH = "update_check"


def read_switch() -> bool | None:
    """The switch as stored; None while nothing is stored (the default of ``settings_service`` does not count)."""
    try:
        with SessionLocal() as db:
            row = db.get(Setting, SWITCH)
    except SQLAlchemyError:
        return None
    return None if row is None or row.value is None else bool(row.value)


def write_switch(on: bool) -> None:
    with SessionLocal() as db:
        settings_service.save(db, {SWITCH: bool(on)})


#: The version the operators' devices were last told about (``on_devices``), so nobody hears of one twice.
TOLD = "update_told"


def _read_told() -> str | None:
    try:
        with SessionLocal() as db:
            row = db.get(Setting, TOLD)
    except SQLAlchemyError:
        return None
    return str(row.value) if row is not None and row.value else None


def _write_told(version: str) -> None:
    with SessionLocal() as db:
        settings_service.save(db, {TOLD: version})


def _devices_want() -> bool:
    """``devices_want`` (G56, U24): a device of an operator understands and wants "a new version is out"."""
    from . import geraete

    return geraete.update_wanted()


def _on_devices(version: str) -> None:
    """``on_devices`` (G56): the operators' devices that want it hear "nextrans <version> is out", once per version,
    naming the running version and leading to "Über nextrans"."""
    from . import geraete

    with SessionLocal() as db:
        url = f"{settings_service.public_url(db)}/settings/about"
    geraete.newer(version.strip().removeprefix("v"), __version__, url)


def configure() -> nexupdates.AppConfig:
    """At the start (and again by tests): nextrans's name, version, repository and switch. No bell (U19)."""
    return nexupdates.configure(nexupdates.AppConfig(
        app_name="nextrans",
        version=lambda: __version__,
        repo=REPO,
        project_url=PROJECT_URL,
        update_url=lambda: get_settings().update_url,
        read_switch=read_switch,
        write_switch=write_switch,
        read_told=_read_told,
        write_told=_write_told,
        on_newer=None,
        # Paired devices of operators that want it (module geraete, G56): a bell of their own for U19.
        devices_want=_devices_want,
        on_devices=_on_devices,
    ))


configure()
