"""Who is asking.

Every route under ``/api`` except setup, sign-in, invitations, the pages for guests, languages and health needs
the session cookie. Changing requests need ``X-Nextrans-Client`` on top (``GuardMiddleware``): a page on another site
can make a browser send a form with the cookie, but not a request with a header of its own.

A program brings an API key instead (``Authorization: Bearer ntr_…``, the module schluessel): no other site can make a
browser send that header either, so it needs no tab. It acts as its account, limited by its right (``KEY_RIGHTS``).
A paired device (the iPhone and iPad app, ``Bearer trd_…``, the module geraete) acts as its account with a member's
rights, never on the account's security or the operator's pages (``DEVICE_OPEN``).
"""

from __future__ import annotations

import ipaddress
import logging
import re
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import SessionLocal, get_db
from .errors import detail, error
from .models import OPERATOR, SIGN_IN_PASSWORD, AuthSession, OidcLink, OidcProvider, utcnow
from .models import Account as AccountRow
from .security import SESSION_COOKIE, account_out, hash_token, session_account, session_owner
from .services import accounts, logs, totp
from .services.schluessel_store import PREFIX as KEY_PREFIX
from .vendor.nexkonten.brake import BRAKE, DOOR_CONFIRM, door_key
from .vendor.nexkonten.common import FRESH_SIGN_IN_MINUTES, fresh_sign_in

DbSession = Annotated[Session, Depends(get_db)]

#: The start of a paired device's key (``services/geraete.KEY_PREFIX``).
DEVICE_PREFIX = "trd_"

logger = logging.getLogger("nextrans.auth")


@lru_cache(maxsize=4)
def _trusted_networks(spec: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    networks = []
    for entry in spec.split(","):
        entry = entry.strip()
        if not entry:
            continue
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            continue
    return tuple(networks)


def parse_address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The address in a peer or a forwarded hop, without port, brackets or zone; IPv4 in IPv6 dress unwrapped."""
    text = text.strip()
    candidates = [text]
    if text.startswith("[") and "]" in text:
        candidates.insert(0, text[1 : text.index("]")])
    elif text.count(":") == 1:
        candidates.insert(0, text.split(":")[0])
    for candidate in candidates:
        try:
            address = ipaddress.ip_address(candidate.split("%")[0])
        except ValueError:
            continue
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            return address.ipv4_mapped
        return address
    return None


def normal_address(text: str) -> str:
    """One sender, one spelling, for the brake: IPv6 as its /64 (one connection usually holds a whole /64). Before,
    every port and every way of writing an address counted as a new sender."""
    address = parse_address(text)
    if address is None:
        return text.strip()[:64]
    if isinstance(address, ipaddress.IPv6Address) and not address.is_loopback:
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


def _is_trusted_proxy(text: str) -> bool:
    networks = _trusted_networks(get_settings().trusted_proxies)
    address = parse_address(text) if networks else None
    return address is not None and any(address in network for network in networks)


def is_trusted_proxy(text: str) -> bool:
    """The address belongs to a reverse proxy configured in ``NEXTRANS_TRUSTED_PROXIES``."""
    return _is_trusted_proxy(text)


_warned_unknown_proxy = False
#: Headers a reverse proxy adds; any of them without a trusted proxy configured means one stands in front unnamed.
PROXY_HEADERS = ("x-forwarded-for", "x-real-ip", "forwarded")


def behind_unknown_proxy(request: Request) -> bool:
    """A request that came through a proxy nextrans was not told to believe: all senders look alike then. Noted once
    in the log, and remembered for the hint under Settings, Server (``unknown_proxy_seen``)."""
    global _warned_unknown_proxy
    if _trusted_networks(get_settings().trusted_proxies) or not any(request.headers.get(h) for h in PROXY_HEADERS):
        return False
    if not _warned_unknown_proxy:
        _warned_unknown_proxy = True
        logger.warning("Requests arrive with proxy headers, but NEXTRANS_TRUSTED_PROXIES is not set: every sender "
                       "looks like the proxy. Set it to the proxy's address so the sign-in brake can tell them apart.")
    return True


def unknown_proxy_seen(request: Request) -> bool:
    """Whether this request or one before came through a proxy that is not configured (while none is)."""
    return behind_unknown_proxy(request) or (
        _warned_unknown_proxy and not _trusted_networks(get_settings().trusted_proxies))


def client_ip(request: Request) -> str:
    """The sender's address, for the brake. ``X-Forwarded-For`` counts only from a configured trusted proxy, and
    then its rightmost hop that is not itself a trusted proxy: everything left of it the sender wrote itself."""
    peer = request.client.host if request.client else "-"
    forwarded = request.headers.get("x-forwarded-for", "")
    if not forwarded or not _is_trusted_proxy(peer):
        return normal_address(peer)
    hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
    for hop in reversed(hops):
        if not _is_trusted_proxy(hop):
            return normal_address(hop)
    return normal_address(hops[0] if hops else peer)


#: What an account that must set up its second factor may still reach: itself, the way out, and the setup: the
#: authenticator app, or a passkey (konten 1.4.0, E70: the box "Passkeys" beside it, the way for an account without a
#: password; the first one ends the duty).
SETUP_ONLY_PATHS = {
    "/api/auth/me", "/api/auth/logout", "/api/auth/totp/begin", "/api/auth/totp/setup", "/api/auth/totp/confirm",
    "/api/auth/passkeys", "/api/auth/passkeys/begin", "/api/auth/passkeys/finish",
}


# --- Paired devices (the iPhone and iPad app, module geraete, ``services/geraete.py``) -------------------------------
#
# A device's key (``Authorization: Bearer trd_…``) acts as its account with a member's full rights on nextrans's own
# routes: drawers and their contents, uploads, downloads, previews, sharing, links for guests, mailboxes, the stream of
# changes, the own room, notices, profile and picture (nextrans-ios, SRV-2). It never reaches the account's security
# (password, second factor, passkeys, sessions, providers, the address), keys, or anything of the operator: a lost
# or stolen device must not leave anything behind that outlives disconnecting it, nor take the account.

#: What no device ever reaches (``browser_only``) but for ``DEVICE_OPEN``.
DEVICE_REFUSED_PREFIXES = ("/api/connections", "/api/auth/", "/api/me/", "/api/server/", "/api/settings",
                           "/api/accounts", "/api/invites", "/api/oidc/", "/api/logs", "/api/locales/", "/api/setup",
                           "/api/about/updates", "/api/health/clock", "/api/tokens", "/api/admin/", "/api/oauth/")
#: Of those, what a member does from the app (TRANSIOS-16): who it is, its picture, room, notices by mail, time zone,
#: language, display name (``PUT /api/me/profile`` refuses the username and the address itself), "what's new" read.
DEVICE_OPEN = frozenset({
    ("GET", "/api/auth/me"), ("PUT", "/api/auth/avatar"), ("DELETE", "/api/auth/avatar"),
    ("GET", "/api/me/room"), ("GET", "/api/me/notices"), ("PUT", "/api/me/notices"), ("PUT", "/api/me/zone"),
    ("PUT", "/api/me/language"), ("PUT", "/api/me/profile"), ("POST", "/api/me/whats-new/seen"),
})


def device_refused(request: Request) -> bool:
    path = request.url.path
    return (request.method, path) not in DEVICE_OPEN and path.startswith(DEVICE_REFUSED_PREFIXES)


def _device_account(request: Request, db: Session, token: str) -> AccountRow:
    """The account behind a device's key, checked by the module in its order (G12: disconnected, account blocked or
    deleted, unused for a year, second factor owed, the operator's switch ``app``), then the route.
    ``request.state.device`` names the device for the route."""
    from .services import geraete
    from .vendor.nexgeraete import DeviceRefused

    try:
        caller = geraete.authenticate(db, token, request.headers.get("x-nex-app"))
    except DeviceRefused as refused:
        db.rollback()
        raise HTTPException(status_code=refused.status, detail=refused.as_dict(), headers=refused.headers) from None
    db.commit()
    if device_refused(request):
        raise browser_only()
    account = db.get(AccountRow, int(caller.holder.id))
    if account is None:
        raise error("device_disconnected", "This device was disconnected. Connect it again.", 401)
    db.expunge(account)
    request.state.device = caller.device
    logs.set_actor(account.name)
    return account


def browser_only() -> HTTPException:
    return error("browser_only", "Only in the browser.", 403)


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    return header[7:].strip() if header[:7].lower() == "bearer " else ""


# --- API keys (the shared module schluessel, ``services/schluessel_store.py``) ----------------------------------------
#
# A key acts as its account, never with more: every route checks the account's own rights as for its browser. On top,
# the key's right limits what it reaches at all. Every right is refused the account's own settings, the server's,
# backups and keys (``browser_only``); below "write" only the routes named for its right are open (``scope_missing``).

#: What no key ever reaches, whatever its right: the account's settings and ways in, the server, backups, accounts,
#: providers, logs, and keys themselves. ``GET /api/auth/me`` is the one exception (``KEY_ME``).
KEY_REFUSED_PREFIXES = ("/api/connections", "/api/auth/", "/api/me/", "/api/server/", "/api/settings",
                        "/api/accounts", "/api/invites", "/api/oidc/", "/api/logs", "/api/locales/", "/api/setup",
                        "/api/about/updates", "/api/health/clock", "/api/tokens")
#: Who the key acts for: the account's name and the key's right (``routers/auth.py``).
KEY_ME = ("GET", "/api/auth/me")

_READING = frozenset({"GET", "HEAD"})
_ID = r"[0-9]{1,18}"
#: "read" ("Lesen"): drawers and what is in them, downloads (also a ZIP of a choice), previews (also their tickets),
#: who the key acts for, "Zuletzt abgelegt" and the changes since an anchor.
_READ = (
    (_READING, re.compile(r"^/api/auth/me$")),
    (_READING, re.compile(rf"^/api/drawers(/{_ID})?$")),
    (_READING, re.compile(rf"^/api/downloads/(entries/{_ID}|drawers/{_ID}/zip|choices/[A-Za-z0-9_-]{{1,128}})$")),
    (_READING, re.compile(rf"^/api/previews/entries/{_ID}(/(content|text|thumb|view))?$")),
    # A short-lived address of a preview for a player that fetches without headers (nextrans-ios).
    (frozenset({"POST"}), re.compile(rf"^/api/previews/entries/{_ID}/ticket$")),
    (frozenset({"POST"}), re.compile(rf"^/api/drawers/{_ID}/zip$")),
    # "Zuletzt abgelegt" and the changes since an anchor (nextrans-ios SRV-5, SRV-7).
    (_READING, re.compile(r"^/api/(recent|changes)$")),
)
#: "upload" ("Lesen und hochladen"): reading, and putting files in over tus (``/api/uploads``, also ``…/done`` of an
#: empty file) and folders for them, in drawers the account may edit (the routes check that, ``read_only``).
_UPLOAD = (
    *_READ,
    (frozenset({"POST"}), re.compile(r"^/api/uploads$")),
    (frozenset({"HEAD", "PATCH", "DELETE"}), re.compile(r"^/api/uploads/[A-Za-z0-9_-]{1,64}$")),
    (frozenset({"POST"}), re.compile(rf"^/api/drawers/{_ID}/folders$")),
)
#: The routes each right below "write" reaches; "write" reaches everything outside ``KEY_REFUSED_PREFIXES``.
KEY_RIGHTS: dict[str, tuple[tuple[frozenset[str], re.Pattern[str]], ...]] = {"read": _READ, "upload": _UPLOAD}


def key_reaches(right: str, method: str, path: str) -> str | None:
    """Why a key of ``right`` may not call ``method path``: ``browser_only`` (no key ever), ``scope_missing`` (not
    with this right), or None when it may."""
    if (method, path) != KEY_ME and path.startswith(KEY_REFUSED_PREFIXES):
        return "browser_only"
    if right == "write":
        return None
    for methods, pattern in KEY_RIGHTS.get(right, ()):
        if method in methods and pattern.match(path):
            return None
    return "scope_missing"


def _key_account(request: Request, db: Session, token: str) -> AccountRow:
    """The account behind an API key, checked by the module (switch, unknown, blocked, run out, account out, second
    factor owed), then the key's right against the route. ``request.state.api_key`` names the key for the route."""
    from .services.schluessel_store import CONFIG, SchluesselStore
    from .vendor import nexschluessel

    try:
        found = nexschluessel.authenticate(SchluesselStore(db), CONFIG, token)
    except nexschluessel.KeyRefused as refusal:
        db.rollback()
        raise HTTPException(status_code=refusal.status, detail=refusal.as_dict()) from None
    why = key_reaches(found.key.right, request.method, request.url.path)
    if why == "browser_only":
        raise browser_only()
    if why is not None:
        raise error("scope_missing", "This API key's right does not reach this.", 403, right=found.key.right)
    account = db.get(AccountRow, found.key.account_id)
    if account is None:
        raise error("sign_in_required", "Sign in first.", 401)
    db.expunge(account)
    request.state.api_key = found.key
    logs.set_actor(account.name)
    return account


def is_key(request: Request) -> bool:
    """The request came with an API key (set by ``require_account``)."""
    return getattr(request.state, "api_key", None) is not None


def is_device(request: Request) -> bool:
    """The request came with a paired device's key (set by ``require_account``)."""
    return getattr(request.state, "device", None) is not None


def require_account(request: Request) -> AccountRow:
    """The signed-in account, detached from the database session (routes open their own). A browser brings its
    session cookie; a paired device or a program its token (``Authorization: Bearer``).

    A blocked or deleted account is out at once on every device: an open window hears ``account_blocked`` (and shows
    "Your account is blocked"), a token answers like none."""
    with SessionLocal() as db:
        token = _bearer(request)
        if token.startswith(KEY_PREFIX):
            return _key_account(request, db, token)
        if token.startswith(DEVICE_PREFIX):
            return _device_account(request, db, token)
        if token:
            raise error("sign_in_required", "Sign in first.", 401)
        cookie = request.cookies.get(SESSION_COOKIE)
        account = session_account(db, cookie)
        if account is None:
            owner = session_owner(db, cookie)
            if owner is not None and account_out(owner):
                raise error("account_blocked", "This account is blocked. Ask the operator to unblock it.", 401)
            raise error("sign_in_required", "Sign in first.", 401)
        if request.url.path not in SETUP_ONLY_PATHS and totp.setup_required(db, account):
            raise error("second_factor_setup_required", "Set up your second factor first.", 403)
        db.expunge(account)
    logs.set_actor(account.name)
    return account


def require_operator(request: Request, account: Annotated[AccountRow, Depends(require_account)]) -> AccountRow:
    if _bearer(request):
        # The operator's settings only from a browser, never with a paired device's token.
        raise browser_only()
    if account.role != OPERATOR:
        raise error("operator_only", "Only the operator may do this.", 403)
    networks = _trusted_networks(get_settings().operator_networks)
    if networks:
        try:
            sender = ipaddress.ip_address(client_ip(request).split("/")[0])
        except ValueError:
            sender = None
        # An IPv6 sender stands as its /64 here: its network's first address is inside the operator's networks
        # exactly when the /64 is (they are not smaller than /64 in a home network).
        if sender is None or not any(sender in network for network in networks):
            raise error("operator_network", "The operator's settings are open only from the home network.", 403)
    return account


def require_browser_account(request: Request) -> AccountRow:
    """A signed-in browser only: keys and devices never manage keys (the module schluessel's routes)."""
    if _bearer(request):
        raise browser_only()
    return require_account(request)


Account = Annotated[AccountRow, Depends(require_account)]
OperatorAccount = Annotated[AccountRow, Depends(require_operator)]


# --- The password once more, while signed in ------------------------------------------------------------------------
#
# Changing the password or linking the account to a provider asks for the password again, and a wrong answer counts
# the way it does at sign-in: otherwise a stolen cookie would be a place to guess without limit. Since konten 0.3.4
# the count is the shared module's (``confirm:<account>``, five free), the same the module's own doors use: a route
# of nextrans's own and one of the module never count apart.


def _reauth_keys(account: AccountRow) -> tuple[str, ...]:
    return (door_key(DOOR_CONFIRM, account.id),)


def reauth_guard(request: Request, account: AccountRow) -> None:
    """One password typed to confirm: refused while the account is locked or its count waits; counted as a failure
    until ``reauth_succeeded`` takes it back."""
    if accounts.is_locked(account):
        raise error("account_locked", "Too many failed attempts. Try again later.", 429)
    wait = BRAKE.claim(_reauth_keys(account))
    if wait > 0:
        seconds = max(1, int(wait + 0.999))
        raise HTTPException(
            status_code=429,
            detail=detail("too_many_attempts", "Too many attempts. Try again later.", retry_after=seconds),
            headers={"Retry-After": str(seconds)},
        )


def reauth_failed(request: Request, db: Session, account: AccountRow) -> None:
    accounts.note_failure(db, account)


def reauth_succeeded(request: Request, db: Session, account: AccountRow) -> None:
    BRAKE.succeeded(_reauth_keys(account))
    accounts.note_success(db, account)


#: How old the session of an account that signs in through a provider may be for an operator act or another act a
#: stolen session must not be enough for.
#: The shared module's window (``nexkonten.common.FRESH_SIGN_IN_MINUTES``, five minutes since 0.3.2).
OPERATOR_FRESH_MINUTES = FRESH_SIGN_IN_MINUTES


def _fresh_from_provider(request: Request, db: Session, row: AccountRow) -> None:
    """An operator without a password here proves it is still them by a sign-in at the provider younger than
    ``OPERATOR_FRESH_MINUTES``: the browser session must be that new. Otherwise the refusal names the operator's
    providers, and the page sends the browser there with ``fresh=1`` (``prompt=login``, ``max_age=0``) and back.
    A token (a paired device, an MCP key) is never enough."""
    cookie = request.cookies.get(SESSION_COOKIE)
    session = None
    if cookie and not _bearer(request):
        session = db.scalar(select(AuthSession).where(AuthSession.token_hash == hash_token(cookie)))
    if session is not None and session.account_id == row.id and fresh_sign_in(session.created_at, utcnow()):
        return
    providers = [
        {"slug": entry.slug, "label": entry.label}
        for entry in db.scalars(
            select(OidcProvider)
            .join(OidcLink, OidcLink.provider_id == OidcProvider.id)
            .where(OidcLink.account_id == row.id, OidcProvider.enabled.is_(True))
            .order_by(OidcProvider.position, OidcProvider.id)
        )
    ]
    raise error("fresh_sign_in_required", "Sign in at your provider again first: this needs a sign-in from the "
                f"last {OPERATOR_FRESH_MINUTES} minutes.", 403, minutes=OPERATOR_FRESH_MINUTES, providers=providers)


def confirm_fresh_session(request: Request, db: Session, account: AccountRow) -> None:
    """The browser session is younger than ``OPERATOR_FRESH_MINUTES``: the person signed in just now (after a new
    password through a link, "Disconnect all" asks no password again, but a stolen older session is not enough)."""
    cookie = request.cookies.get(SESSION_COOKIE)
    session = None
    if cookie and not _bearer(request):
        session = db.scalar(select(AuthSession).where(AuthSession.token_hash == hash_token(cookie)))
    if session is not None and session.account_id == account.id and fresh_sign_in(session.created_at, utcnow()):
        return
    raise error("fresh_sign_in_required", "Sign in again first: this needs a sign-in from the last "
                f"{OPERATOR_FRESH_MINUTES} minutes.", 403, minutes=OPERATOR_FRESH_MINUTES, providers=[])


def confirm_operator(request: Request, db: Session, operator: AccountRow, password: str) -> None:
    """The operator's password once more, before an act a stolen session must not be enough for: carrying a backup
    away or bringing one back, making a reset link for another account, taking its second factor, changing a role,
    blocking or deleting an account. An operator who signs in through a provider has no password here; it needs a
    sign-in at the provider from the last few minutes instead (``_fresh_from_provider``)."""
    row = db.get(AccountRow, operator.id)
    assert row is not None
    if row.sign_in != SIGN_IN_PASSWORD:
        _fresh_from_provider(request, db, row)
        return
    reauth_guard(request, row)
    if not accounts.check_password(row, password):
        reauth_failed(request, db, row)
        raise error("wrong_password", "The current password is wrong.", 401)
    reauth_succeeded(request, db, row)


def _second_factor_ok(row: AccountRow, code: str) -> bool:
    """A code of the account's second factor, or one of its recovery codes (used up), as at sign-in."""
    typed = totp.normalize_code(code or "")
    if len(typed) == totp.DIGITS and typed.isdigit():
        try:
            seed = totp.open_seed(row.totp_secret_enc)
        except totp.SeedUnreadable:
            return False
        step = totp.verify_code(seed, typed, after_step=row.totp_last_step)
        if step is None:
            return False
        row.totp_last_step = step
        return True
    remaining = totp.use_recovery(row.totp_recovery, typed) if typed else None
    if remaining is None:
        return False
    row.totp_recovery = remaining
    return True


def confirm_fresh(request: Request, db: Session, account: AccountRow, password: str, code: str) -> None:
    """The member proves once more that it is them, before an act that destroys what a stolen session must not be
    able to destroy: the account's password and, when it has
    one, a code of its second factor; an account that signs in through a provider needs a sign-in there from the last
    ``OPERATOR_FRESH_MINUTES`` (``prompt=login``). Wrong answers count like those at sign-in."""
    row = db.get(AccountRow, account.id)
    assert row is not None
    if row.sign_in != SIGN_IN_PASSWORD:
        _fresh_from_provider(request, db, row)
        return
    reauth_guard(request, row)
    if not accounts.check_password(row, password):
        reauth_failed(request, db, row)
        raise error("wrong_password", "The current password is wrong.", 401)
    if row.totp_secret_enc and not _second_factor_ok(row, code):
        reauth_failed(request, db, row)
        raise error("totp_code_wrong", "The code is not right.", 401, field="code")
    reauth_succeeded(request, db, row)
    db.commit()
