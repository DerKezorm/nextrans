"""The iPhone and iPad app's pairing and devices (nextrans-ios, SRV-1): the routes of the shared module geraete
(``vendor/nexgeraete``), the same in every nex app, over nextrans's tables (``services/geraete.py``).

Browser (``/api``, sessions only; a device's key hears ``403 browser_only``): ``/app-pairing`` (QR code and the code to
type), ``/app-connect`` (the page the app opens to sign in), ``/app-devices`` (list, rename, disconnect, the kinds of
notification per device), ``/server/accounts/{id}/devices`` (the operator).

App (``/api/app/1``): from the module ``hello`` (no key), ``pairing/{id}/key``, ``pairing/code``, ``devices``,
``device``, ``push``, ``push/kinds`` and ``widgets/push`` (the ticket of the device's widgets,
``services/widget_push.py``), and of nextrans's own ``me`` and ``device/locale`` (the language and time zone of the
device's notifications, SRV-11; ``services/device_push.py``). Everything else a device does goes through nextrans's
member routes under ``/api`` with its key (``deps.require_account``; ``docs/app-schnittstelle.md``).
"""

from __future__ import annotations

import re
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import __version__
from ..db import SessionLocal
from ..deps import client_ip, require_account, require_operator
from ..errors import error
from ..models import ApiToken
from ..services import geraete, settings_service, widget_push
from ..services.oidc_store import SqlStore
from ..vendor import nexgeraete
from ..vendor.nexgeraete import api
from ..vendor.nexgeraete.model import Device as ModuleDevice
from ..vendor.nexgeraete.model import Holder
from ..vendor.nexkonten.brake import BRAKE
from ..vendor.nexoidc import providers

#: What nextrans offers the app, the same in ``hello`` and ``me``: drawers and their contents over the member routes,
#: tus uploads that resume (``uploads``) and ``Idempotency-Key`` on the routes that make something (``idempotency``),
#: sharing with accounts (module teilen), links for guests, mailboxes, previews, the stream of changes (``live``),
#: "Zuletzt abgelegt" (``recent``), what changed since an anchor (``changes``), the link for guests in one step
#: (``guest_link_ensure``) and the device's own language and time zone for its notifications (``device_locale``).
FEATURES = ("drawers", "uploads", "idempotency", "sharing", "guest_links", "mailbox", "previews", "live", "recent",
            "changes", "guest_link_ensure", "device_locale", "preview_ticket")


def features() -> list[str]:
    """``FEATURES``, and ``push`` while a relay is named: only then can the server tell a device anything (its kinds,
    and the silent nudge ``changed`` for a device that names it in ``understands``), and its widgets that what they
    show changed (``widget_push``, module geraete 0.2.0)."""
    return [*FEATURES, *(["push"] if geraete.relay_url() else []), *widget_push.WIDGETS.features()]


#: The dependency of nextrans's own ``/api/app/1`` routes: the paired device and its account, or the module's
#: refusal (``device_disconnected``, ``account_blocked``, ``app_disabled`` …).
device = api.device(config=geraete.CONFIG, store=geraete.store, clock=geraete.clock)
Device = Annotated[nexgeraete.Caller, Depends(device)]


def _address(_request: Request) -> str:
    """The public address from the settings wins: whoever opens nextrans at home by its IP address still wants the
    app to know the one that works on the way."""
    with SessionLocal() as db:
        return settings_service.public_url(db)


def _on_paired(holder: Holder, found: ModuleDevice) -> None:
    geraete.on_paired(holder, found)


def hello() -> api.NexgeraeteHello:
    """What nextrans answers at ``GET /api/app/1/hello`` (no sign-in) besides the module's ``pairing``: how an account
    signs in and what the app finds here."""
    with SessionLocal() as db:
        ways = []
        if settings_service.get(db, "password_login"):
            ways.append("password")
        if providers.public_list(SqlStore(db)):
            ways.append("oidc")
    return api.NexgeraeteHello(version=__version__, sign_in=ways, features=features())


router = APIRouter()
router.include_router(api.browser_router(
    config=geraete.CONFIG, store=geraete.store, account=require_account, operator=require_operator,
    address=_address, send=geraete.send, clock=geraete.clock,
))
router.include_router(api.app_router(
    config=geraete.CONFIG, store=geraete.store, brake=BRAKE, on_paired=_on_paired, sender=client_ip,
    send=geraete.send, clock=geraete.clock, hello=hello, widgets=widget_push.WIDGETS,
))


def _locale(device_id: Any) -> dict[str, str | None]:
    with SessionLocal() as db:
        row = db.get(ApiToken, int(device_id))
        return {"language": row.push_language if row else None, "time_zone": row.push_zone if row else None}


@router.get("/api/app/1/me", tags=["app"], summary="The paired device, its account and what this server offers")
def me(caller: Device) -> dict[str, Any]:
    """The module's fields (``account``, ``device``, ``offers``, ``server_id``), the version, ``features`` and the
    language and zone this device named for its notifications (``locale``). The account's own page (name, picture,
    room, notices) comes from the member routes (``/api/auth/me``, ``/api/me/…``)."""
    return {**api.me_fields(geraete.CONFIG, caller), "version": __version__, "features": features(),
            "locale": _locale(caller.device.id)}


#: A language tag as iOS gives it: ``de``, ``de-DE``, ``en-GB``, ``zh-Hans-CN``.
_TAG = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8}){0,3}$")


class LocaleIn(BaseModel):
    """What the device's notifications are written in; ``null`` gives the account's back."""

    language: str | None = Field(default=None, max_length=35)
    time_zone: str | None = Field(default=None, max_length=64)


@router.put("/api/app/1/device/locale", tags=["app"],
            summary="The language and time zone of this device's notifications (SRV-11)")
def put_locale(payload: LocaleIn, caller: Device) -> dict[str, str | None]:
    """The app names the language and zone of iOS whenever they change. Push texts come in German or English (any
    other language: English), moments in this zone; without them, the account's language and the zone its browser
    named. A malformed tag or an unknown zone: 422 ``invalid_input`` with ``fields``."""
    language = (payload.language or "").strip().replace("_", "-") or None
    zone = (payload.time_zone or "").strip() or None
    wrong = []
    if language is not None and not _TAG.match(language):
        wrong.append("language")
    if zone is not None:
        try:
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError):
            wrong.append("time_zone")
    if wrong:
        raise error("invalid_input", "The input is not valid.", 422, fields=wrong)
    with SessionLocal() as db:
        row = db.get(ApiToken, int(caller.device.id))
        if row is None:
            raise error("device_disconnected", "This device is not connected.", 401)
        row.push_language, row.push_zone = language, zone
        db.commit()
    return {"language": language, "time_zone": zone}

