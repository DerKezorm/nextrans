"""nextrans' own side of sign-in through providers, around the shared contract tests (``tests/nexoidc``): the
address a provider gives, the operator's account list and unlinking, the password switch, the attempt cookie of two
instances on one host, the log, invitations at a known link, the required second factor, how an account proves
itself before it links another provider, and the way to a fresh sign-in.
"""

from __future__ import annotations

import logging
import secrets
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, update

from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.models import (
    MEMBER,
    OPERATOR,
    SIGN_IN_OIDC,
    Account,
    AuthSession,
    Invite,
    OidcLink,
    OidcProvider,
    utcnow,
)
from app.routers.auth import PENDING_COOKIE
from app.security import SESSION_COOKIE, hash_password, start_session
from app.services import accounts, oidc_store, settings_service

from . import oidc_helpers
from .conftest import PASSWORD, make_account, pair_device, sign_in
from .nexkonten.webauthn_device import Device
from .oidc_helpers import (
    FakeProvider,
    add_provider,
    come_back,
    configure,
    error_in,
    fresh_browser,
    link,
    location,
    sign_in_via_oidc,
    start,
)

provider = oidc_helpers.provider

def _entries() -> list[OidcProvider]:
    with SessionLocal() as db:
        rows = list(db.scalars(select(OidcProvider).order_by(OidcProvider.id)))
        for row in rows:
            db.expunge(row)
        return rows


def _links(provider_id: int) -> list[tuple[str, str]]:
    with SessionLocal() as db:
        return sorted((link.subject, db.get(Account, link.account_id).name)  # type: ignore[union-attr]
                      for link in db.scalars(select(OidcLink).where(OidcLink.provider_id == provider_id)))


def _row(name: str) -> Account:
    with SessionLocal() as db:
        row = db.scalar(select(Account).where(Account.name == name))
        assert row is not None
        db.expunge(row)
        return row


# --- The address a provider gives -------------------------------------


def test_an_account_through_the_provider_only_follows_its_address_never_one_of_another_account(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    configure(client, provider)
    make_account("bea")
    with SessionLocal() as db:
        db.query(Account).filter_by(name="bea").one().email = "taken@example.com"
        db.commit()
    browser = fresh_browser()
    sign_in_via_oidc(browser, provider, sub="p-1", preferred_username="neo", email="neo@example.com")
    neo = _row("neo")
    assert (neo.sign_in, neo.email, neo.email_source) == ("oidc", "neo@example.com", "provider")
    # The provider says otherwise later: followed; an address another account has: never.
    sign_in_via_oidc(fresh_browser(), provider, sub="p-1", preferred_username="neo", email="neo2@example.com")
    assert _row("neo").email == "neo2@example.com"
    sign_in_via_oidc(fresh_browser(), provider, sub="p-1", preferred_username="neo", email="TAKEN@example.com")
    assert _row("neo").email == "neo2@example.com"


def test_an_account_with_a_password_is_offered_the_address_and_takes_it_with_its_password(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    configure(client, provider, auto_create=False)
    alex = make_account("alex", email="")
    member = TestClient(client.app, base_url="http://testserver", headers=client.headers, follow_redirects=False)
    sign_in(member, alex)
    back = link(member, provider, PASSWORD, sub="p-alex", email="alex@example.com")
    assert error_in(back) is None
    assert _row("alex").email == ""
    me = member.get("/api/auth/me").json()
    assert me["provider_email"] == "alex@example.com"
    # Taking it is a change of address (the shared module): it needs the own password.
    assert member.post("/api/oidc/me/address", json={"password": "wrong-password-1"}).status_code == 401
    assert member.post("/api/oidc/me/address", json={"password": PASSWORD}).json()["email"] == "alex@example.com"
    row = _row("alex")
    assert (row.email, row.provider_email) == ("alex@example.com", "")
    assert member.get("/api/auth/me").json()["provider_email"] == ""
    # The person took it: it is the account's own now and stays when the link goes.
    assert member.delete("/api/oidc/sso/link").status_code == 204
    assert _row("alex").email == "alex@example.com"


def test_dont_ask_again_keeps_the_offer_away_and_an_own_address_stays_when_the_link_goes(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    configure(client, provider, auto_create=False)
    alex = make_account("alex")
    with SessionLocal() as db:
        db.query(Account).filter_by(name="alex").one().email = "own@example.com"
        db.commit()
    member = TestClient(client.app, base_url="http://testserver", headers=client.headers, follow_redirects=False)
    sign_in(member, alex)
    link(member, provider, PASSWORD, sub="p-alex", email="alex@example.com")
    assert member.get("/api/auth/me").json()["provider_email"] == "alex@example.com"
    assert member.delete("/api/oidc/me/address").status_code == 204
    assert member.get("/api/auth/me").json()["provider_email"] == ""
    assert member.post("/api/oidc/me/address").status_code == 409
    assert member.delete("/api/oidc/sso/link").status_code == 204
    assert _row("alex").email == "own@example.com"


def test_an_address_from_a_provider_stays_while_another_link_holds(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    second = provider.network.add(FakeProvider("https://second.example.com"))  # type: ignore[attr-defined]
    configure(client, provider)
    add_provider(client, second, slug="second", label="Second")
    sign_in_via_oidc(fresh_browser(), provider, sub="p-1", preferred_username="neo", email="neo@example.com")
    with SessionLocal() as db:
        neo = db.query(Account).filter_by(name="neo").one()
        entry = db.query(OidcProvider).filter_by(slug="second").one()
        db.add(OidcLink(provider_id=entry.id, subject="s-1", account_id=neo.id, issuer=entry.issuer))
        db.commit()
        first = db.query(OidcProvider).filter_by(slug="sso").one().id
    assert client.delete(f"/api/oidc/admin/providers/{first}").status_code == 200
    assert _row("neo").email == "neo@example.com", "the second link still holds"
    with SessionLocal() as db:
        second_id = db.query(OidcProvider).filter_by(slug="second").one().id
    assert client.delete(f"/api/oidc/admin/providers/{second_id}").status_code == 200
    assert _row("neo").email == ""


# --- The operator ---------------------------------------------------------------------------------------------------


def test_the_account_list_marks_the_providers_and_the_operator_unlinks(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    entry = configure(client, provider, auto_create=False)
    alex = make_account("alex")
    member = TestClient(client.app, base_url="http://testserver", headers=client.headers, follow_redirects=False)
    sign_in(member, alex)
    link(member, provider, PASSWORD, sub="p-alex")
    listed = {row["name"]: row for row in client.get("/api/accounts").json()}
    assert listed["alex"]["providers"] == [{"id": entry["id"], "slug": "sso", "label": "Test SSO", "managed": ""}]
    assert listed["tester"]["providers"] == []
    refused = client.request("DELETE", f"/api/oidc/admin/accounts/{alex.id}/links/{entry['id']}",
                             json={"current_password": "not the password"})
    assert refused.status_code == 401
    done = client.request("DELETE", f"/api/oidc/admin/accounts/{alex.id}/links/{entry['id']}",
                          json={"current_password": PASSWORD})
    assert done.status_code == 204, done.text
    listed = {row["name"]: row for row in client.get("/api/accounts").json()}
    assert listed["alex"]["providers"] == []


def test_the_password_switch_needs_an_active_provider(client: TestClient, operator: Account,
                                                      provider: FakeProvider) -> None:
    refused = client.put("/api/settings", json={"password_login": False})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "provider_first"
    configure(client, provider, enabled=False)
    refused = client.put("/api/settings", json={"password_login": False})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "provider_first"
    entry = _entries()[0]
    body = {"label": entry.label, "issuer": entry.issuer, "client_id": entry.client_id, "enabled": True}
    assert client.put(f"/api/oidc/admin/providers/{entry.id}", json=body).status_code == 200
    assert client.put("/api/settings", json={"password_login": False}).status_code == 200
    # The operator always gets in with the password (the way back when the provider fails).
    methods = fresh_browser().get("/api/auth/methods").json()
    assert methods["password"] is False and methods["providers"] == [{"slug": "sso", "label": "Test SSO"}]


# --- Two instances on one host -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("suffix", ["_a", "_b"])
def test_two_instances_on_one_host_keep_their_attempts_apart(
    client: TestClient, operator: Account, provider: FakeProvider, monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    configure(client, provider)
    monkeypatch.setattr(get_settings(), "cookie_suffix", suffix)
    oidc_store.configure()
    try:
        browser = fresh_browser()
        target = location(browser.get("/api/oidc/sso/start", params={"next": "/n/1"}))
        assert browser.cookies.get(f"nextrans_oidc{suffix}") and browser.cookies.get(f"nextrans_oidc_next{suffix}")
        assert browser.cookies.get("nextrans_oidc") is None
        # The other instance's attempt (no suffix) is not this one's.
        other = fresh_browser()
        other.cookies.set("nextrans_oidc", browser.cookies.get(f"nextrans_oidc{suffix}") or "", path="/api/oidc")
        params = provider.authorize(target)
        assert error_in(other.get("/api/oidc/sso/callback", params=params)) == "oidc_state_mismatch"
        assert location(browser.get("/api/oidc/sso/callback", params=params)) == "/n/1"
    finally:
        monkeypatch.setattr(get_settings(), "cookie_suffix", "")
        oidc_store.configure()


# --- The log ------------------------------------------------------------------------------------------------------


def test_no_secret_leaves_a_trace_in_the_log(client: TestClient, operator: Account, provider: FakeProvider,
                                             caplog: pytest.LogCaptureFixture) -> None:
    configure(client, provider)
    caplog.set_level(logging.DEBUG)
    browser = fresh_browser()
    target = location(browser.get("/api/oidc/sso/start"))
    params = provider.authorize(target)
    back = browser.get("/api/oidc/sso/callback", params=params)
    assert location(back) == "/"
    sent = oidc_helpers.fakes.query_of(target)
    log = caplog.text
    for secret in (provider.client_secret, params["code"], params["state"], sent["code_challenge"], sent["nonce"]):
        assert secret not in log
    assert "alex@example.com" not in log


def test_a_blocked_account_does_not_come_in_through_the_provider(client: TestClient, operator: Account,
                                                                 provider: FakeProvider) -> None:
    configure(client, provider)
    sign_in_via_oidc(fresh_browser(), provider, sub="p-1", preferred_username="neo")
    neo = _row("neo")
    assert client.post(f"/api/accounts/{neo.id}/block", json={"current_password": PASSWORD}).status_code == 204
    browser = fresh_browser()
    back = sign_in_via_oidc(browser, provider, sub="p-1", preferred_username="neo")
    assert error_in(back) == "account_blocked" and browser.get("/api/auth/me").status_code == 401


def test_a_start_without_a_page_forgets_the_page_of_an_earlier_start(client: TestClient, operator: Account,
                                                                     provider: FakeProvider) -> None:
    configure(client, provider)
    browser = fresh_browser()
    location(browser.get("/api/oidc/sso/start", params={"next": "/b/old"}))
    assert (browser.cookies.get("nextrans_oidc_next") or "").strip('"') == "/b/old"
    target = location(browser.get("/api/oidc/sso/start"))
    assert browser.cookies.get("nextrans_oidc_next") is None
    assert location(oidc_helpers.come_back(browser, provider, target)) == "/"


# --- An invitation at a known link ----------------------------------------------------------------------------------


def _invite(role: str) -> str:
    with SessionLocal() as db:
        boss = db.scalar(select(Account).where(Account.role == OPERATOR))
        assert boss is not None
        _invite_row, token = accounts.create_invite(db, boss, days=7, role=role)
        return token


@pytest.mark.parametrize(("before", "invited", "after"), [
    (MEMBER, MEMBER, MEMBER), (MEMBER, OPERATOR, OPERATOR), (OPERATOR, MEMBER, OPERATOR)])
def test_an_invitation_at_a_known_link_adds_its_role_to_the_account_and_never_takes_one_away(
    client: TestClient, operator: Account, provider: FakeProvider, before: str, invited: str, after: str
) -> None:
    configure(client, provider)
    sign_in_via_oidc(fresh_browser(), provider, sub="p-1", preferred_username="dora")
    with SessionLocal() as db:
        db.query(Account).filter_by(name="dora").one().role = before
        db.commit()
    token = _invite(invited)
    browser = fresh_browser()
    assert location(sign_in_via_oidc(browser, provider, sub="p-1", preferred_username="dora", invite=token)) == "/"
    assert browser.get("/api/auth/me").json()["name"] == "dora"
    assert _row("dora").role == after
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Invite)) == 0, "the invitation is used up"


def test_an_invitation_used_meanwhile_still_lets_a_known_link_in_without_the_role(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    configure(client, provider)
    sign_in_via_oidc(fresh_browser(), provider, sub="p-1", preferred_username="dora")
    token = _invite(OPERATOR)
    browser = fresh_browser()
    where = start(browser, invite=token)
    with SessionLocal() as db:
        db.execute(delete(Invite))
        db.commit()
    assert location(come_back(browser, provider, where)) == "/"
    assert browser.get("/api/auth/me").json()["name"] == "dora" and _row("dora").role == MEMBER


# --- "Second factor required": not forced by a sign-in through a provider that checks it -------


def _required_with_linked_password_account(
    client: TestClient, provider: FakeProvider, *, trusts: bool
) -> tuple[Account, dict]:
    made = oidc_helpers.configure(client, provider, auto_create=False, trusts_second_factor=trusts)
    anna = make_account("anna")
    with SessionLocal() as db:
        db.add(OidcLink(provider_id=made["id"], subject="anna-1", account_id=anna.id, issuer=provider.issuer))
        settings_service.save(db, {"two_factor_required": True})
    return anna, made


def _setup_asked(browser: TestClient) -> bool:
    me = browser.get("/api/auth/me")
    assert me.status_code == 200, me.text
    return bool(me.json()["second_factor_setup_required"])


def test_required_second_factor_does_not_force_a_sign_in_through_a_provider_that_checks_it_but_does_the_password(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    anna, _ = _required_with_linked_password_account(client, provider, trusts=True)
    through_provider = fresh_browser()
    assert location(sign_in_via_oidc(through_provider, provider, sub="anna-1", preferred_username="anna")) == "/"
    assert _setup_asked(through_provider) is False
    assert through_provider.get("/api/oidc/me").status_code == 200
    # The same account with its password: asked, as before.
    with_password = TestClient(client.app, base_url="http://testserver", headers=client.headers, follow_redirects=False)
    sign_in(with_password, anna)
    assert _setup_asked(with_password) is True
    blocked = with_password.get("/api/oidc/me")
    assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == "second_factor_setup_required"
    # Both sessions side by side: one does not decide for the other.
    assert through_provider.get("/api/oidc/me").status_code == 200


def test_required_second_factor_still_forces_a_provider_that_does_not_check_it(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    _required_with_linked_password_account(client, provider, trusts=False)
    browser = fresh_browser()
    assert location(sign_in_via_oidc(browser, provider, sub="anna-1", preferred_username="anna")) == "/"
    assert _setup_asked(browser) is True
    assert browser.get("/api/oidc/me").status_code == 403


# --- konten 1.4.0: passkeys after a provider, and accounts through trusted providers only ------------------------------

PUBLIC = "https://basket.example.com"


def _https(cookie: str = "") -> TestClient:
    """A browser at the public https address (passkeys can be added there), naming its tab as the interface does."""
    browser = TestClient(app, base_url=PUBLIC, follow_redirects=False,
                         headers={"X-Nextrans-Client": "tab-" + secrets.token_hex(6), "Origin": PUBLIC})
    if cookie:
        browser.cookies.set(SESSION_COOKIE, cookie)
    return browser


def _server(**values: object) -> None:
    with SessionLocal() as db:
        settings_service.save(db, values)


def _account_at(entries: list[int], name: str, *, password: bool = False) -> int:
    """An account (without a password unless ``password``) linked as ``<name>-<n>`` to each provider entry."""
    with SessionLocal() as db:
        row = Account(name=name, role=MEMBER, sign_in="password" if password else SIGN_IN_OIDC,
                      password_hash=hash_password(PASSWORD) if password else "", email=f"{name}@example.com")
        db.add(row)
        db.flush()
        for number, entry in enumerate(entries):
            db.add(OidcLink(provider_id=entry, subject=f"{name}-{number}", account_id=row.id, issuer="test"))
        db.commit()
        return row.id


def _session_of(account_id: int) -> TestClient:
    with SessionLocal() as db:
        row = db.get(Account, account_id)
        assert row is not None
        return _https(start_session(db, row, "127.0.0.1", "tests"))


def _passkey_for(account_id: int, *, password: str = "") -> Device:
    """A passkey added through the account page in a session of just now (the first one brings recovery codes)."""
    browser = _session_of(account_id)
    device = Device(PUBLIC, "basket.example.com")
    begun = browser.post("/api/auth/passkeys/begin", json={"password": password})
    assert begun.status_code == 200, begun.text
    done = browser.post("/api/auth/passkeys/finish", json={
        "token": begun.json()["token"], "name": "Phone", "credential": device.create(begun.json()["options"])})
    assert done.status_code == 200, done.text
    return device


def _passkey_sign_in(browser: TestClient, device: Device) -> Any:
    begun = browser.post("/api/auth/passkey/begin")
    assert begun.status_code == 200, begun.text
    return browser.post("/api/auth/passkey/finish", json={
        "token": begun.json()["token"], "credential": device.get(begun.json()["options"])})


def test_after_an_untrusted_provider_an_account_without_a_password_gives_its_passkey(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    """konten 1.4.0: after a provider that is not trusted with the second factor ``common.next_step`` decides as after
    the password. An account without a password whose factor is a passkey waits for it (the sign-in page's second
    step, ``passkey=1``; its recovery codes keep the code field), and the passkey finishes the sign-in."""
    entry = add_provider(client, provider, trusts_second_factor=False)
    _server(public_url=PUBLIC, two_factor_required=True)
    device = _passkey_for(_account_at([entry["id"]], "nora"))
    browser = _https()
    back = sign_in_via_oidc(browser, provider, sub="nora-0")
    assert location(back) == "/login?step=code&passkey=1"
    assert browser.cookies.get(PENDING_COOKIE) and browser.get("/api/auth/me").status_code == 401
    done = _passkey_sign_in(browser, device)
    assert done.status_code == 200, done.text
    assert browser.get("/api/auth/me").json()["name"] == "nora"


def test_after_a_trusted_provider_the_passkey_is_not_asked(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    """konten 1.4.0: the same account through a provider the entry trusts with the second factor goes straight in
    (also where it is linked to an untrusted provider as well, so that its devices and keys are not spared)."""
    entry = add_provider(client, provider, trusts_second_factor=True)
    other = add_provider(client, provider, slug="other", label="Other", trusts_second_factor=False)
    _server(public_url=PUBLIC, two_factor_required=True)
    _passkey_for(_account_at([entry["id"], other["id"]], "nora"))
    browser = _https()
    assert location(sign_in_via_oidc(browser, provider, sub="nora-0")) == "/"
    assert not browser.cookies.get(PENDING_COOKIE)
    assert browser.get("/api/auth/me").json()["name"] == "nora"


def test_after_an_untrusted_provider_a_password_account_with_a_passkey_alone_waits_for_it(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    """konten 1.4.0: a password account whose only second factor is a passkey waits for it after an untrusted
    provider too, and "Sign-in with a password is turned off" does not hold back a sign-in parked after a provider."""
    entry = add_provider(client, provider, trusts_second_factor=False)
    _server(public_url=PUBLIC, two_factor_required=True)
    device = _passkey_for(_account_at([entry["id"]], "paula", password=True), password=PASSWORD)
    _server(password_login=False)
    browser = _https()
    assert location(sign_in_via_oidc(browser, provider, sub="paula-0")) == "/login?step=code&passkey=1"
    assert browser.get("/api/auth/me").status_code == 401
    done = _passkey_sign_in(browser, device)
    assert done.status_code == 200, done.text
    assert browser.get("/api/auth/me").json()["name"] == "paula"


def test_a_passkey_alone_without_codes_left_is_the_only_step_after_a_provider(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    """konten 1.4.0: with no recovery code left there is no code to ask (``code=0``), as the password step's
    ``code: false``."""
    entry = add_provider(client, provider, trusts_second_factor=False)
    _server(public_url=PUBLIC, two_factor_required=True)
    nora = _account_at([entry["id"]], "nora")
    _passkey_for(nora)
    with SessionLocal() as db:
        row = db.get(Account, nora)
        assert row is not None
        row.totp_recovery = ""
        db.commit()
    assert location(sign_in_via_oidc(_https(), provider, sub="nora-0")) == "/login?step=code&passkey=1&code=0"


def _device_and_keys_go(account_id: int) -> bool:
    """A paired device's token opens the account (nextrans has no API or MCP keys, TRANS-1)."""
    token = pair_device(account_id)
    answer = TestClient(app, base_url=PUBLIC).get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    device_goes = answer.status_code == 200
    if not device_goes:
        assert answer.json()["detail"]["code"] == "second_factor_required", answer.text
    return device_goes


def test_an_account_through_trusted_providers_only_keeps_its_devices_and_keys(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    """konten 1.4.0 (``trusted_providers_only``): an account without a password linked only to providers the entry
    trusts with the second factor keeps its paired devices and keys where a factor is required of everybody and a
    passkey could be added; ``me`` says ``none``. A link to one more provider that is not trusted: they rest, as
    before, until the account has a passkey."""
    trusted = add_provider(client, provider, trusts_second_factor=True)
    untrusted = add_provider(client, provider, slug="other", label="Other", trusts_second_factor=False)
    _server(public_url=PUBLIC, two_factor_required=True)
    only = _account_at([trusted["id"]], "tara")
    me = _session_of(only).get("/api/auth/me").json()
    assert me["factor_state"] == "none" and me["second_factor_setup_required"] is False
    assert _device_and_keys_go(only) is True
    both = _account_at([trusted["id"], untrusted["id"]], "tom")
    assert _device_and_keys_go(both) is False
    me = _session_of(both).get("/api/auth/me").json()
    assert me["factor_state"] == "required" and me["second_factor_setup_required"] is True


# --- Another provider for the own account (oidc 1.4.0) ----------------------------------------------------------------


def _lea_and_another_provider(client: TestClient, provider: FakeProvider, browser: TestClient) -> FakeProvider:
    """``lea`` came through ``sso`` and has no password; ``new`` is a second active provider."""
    add_provider(client, provider, label="Test SSO", auto_create=True)
    other = provider.network.add(FakeProvider("https://new.example.com"))  # type: ignore[attr-defined]
    other.person = {"sub": "lea-new", "preferred_username": "lea"}
    add_provider(client, other, slug="new", label="New")
    assert location(sign_in_via_oidc(browser, provider, sub="lea-old", preferred_username="lea")) == "/"
    assert browser.get("/api/auth/me").json()["name"] == "lea"
    return other


def _subjects(name: str) -> set[str]:
    with SessionLocal() as db:
        return set(db.scalars(select(OidcLink.subject).join(Account, Account.id == OidcLink.account_id)
                              .where(Account.name == name)))


def _proofs(browser: TestClient) -> list[tuple[str, str, bool]]:
    return [(row["confirm"], row["confirm_label"], row["only"]) for row in browser.get("/api/oidc/me").json()]


def test_the_account_says_how_it_confirms_a_linking_never_the_request(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    lea = fresh_browser()
    other = _lea_and_another_provider(client, provider, lea)
    make_account("tom")
    tom = fresh_browser()
    sign_in(tom, _row("tom"))
    assert location(link(tom, provider, PASSWORD, sub="tom-old")) == "/settings?linked=sso"
    assert _proofs(tom) == [("password", "", False), ("password", "", False)]
    # tom has a password: none sent is a wrong one, although his provider could confirm him.
    refused = tom.post("/api/oidc/new/link", json={"password": ""})
    assert refused.status_code == 401 and refused.json()["detail"]["code"] == "wrong_password", refused.text
    assert "set-cookie" not in refused.headers
    straight = tom.post("/api/oidc/new/link", json={"password": PASSWORD}).json()["url"]
    assert straight.startswith(f"{other.base}/authorize?")
    assert _proofs(lea) == [("provider", "Test SSO", True), ("provider", "Test SSO", False)]
    # lea has none: one sent along changes nothing, her provider confirms her.
    for sent in ("", PASSWORD):
        url = lea.post("/api/oidc/new/link", json={"password": sent}).json()["url"]
        assert url.startswith(f"{provider.base}/authorize?") and "max_age=300" in url


def test_an_account_without_a_password_moves_to_another_provider_and_keeps_its_last_way_in(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    lea = fresh_browser()
    other = _lea_and_another_provider(client, provider, lea)
    started = lea.post("/api/oidc/new/link", json={"password": ""}).json()["url"]
    onward = location(come_back(lea, provider, started))
    assert _subjects("lea") == {"lea-old"}, "confirmed, not linked yet"
    assert location(come_back(lea, other, onward)) == "/settings?linked=new"
    assert _subjects("lea") == {"lea-old", "lea-new"}
    assert lea.delete("/api/oidc/sso/link").status_code in (200, 204)
    last = lea.delete("/api/oidc/new/link")
    assert last.status_code == 409 and last.json()["detail"]["code"] == "oidc_only_account"
    assert _subjects("lea") == {"lea-new"}
    again = fresh_browser()
    assert location(sign_in_via_oidc(again, other, slug="new", sub="lea-new")) == "/"
    assert again.get("/api/auth/me").json()["name"] == "lea"


@pytest.mark.parametrize(("step", "owes"), [("confirm", False), ("confirm", True), ("link", False), ("link", True)])
def test_a_session_that_still_owes_its_second_factor_finishes_neither_step_of_a_linking(
    client: TestClient, operator: Account, provider: FakeProvider, step: str, owes: bool
) -> None:
    _server(public_url=PUBLIC, two_factor_required=False)
    lea = _https()
    other = _lea_and_another_provider(client, provider, lea)
    # The sign-in that counts here is one at a provider nextrans does not trust with the second factor.
    with SessionLocal() as db:
        db.execute(update(OidcProvider).values(trusts_second_factor=False))
        db.commit()
    assert location(sign_in_via_oidc(lea, provider, sub="lea-old", preferred_username="lea")) == "/"
    url, fake = lea.post("/api/oidc/new/link", json={"password": ""}).json()["url"], provider
    if step == "link":
        url, fake = location(come_back(lea, provider, url)), other
        assert url.startswith(f"{other.base}/authorize?")
    # The operator asks a second factor of everybody while the browser is away at the provider.
    _server(public_url=PUBLIC, two_factor_required=owes)
    assert lea.get("/api/auth/me").json()["second_factor_setup_required"] is owes
    onward = location(come_back(lea, fake, url))
    if owes:
        assert onward == "/settings?error=oidc_link_mismatch"
    elif step == "confirm":
        assert onward.startswith(f"{other.base}/authorize?")
    else:
        assert onward == "/settings?linked=new"
    assert _subjects("lea") == ({"lea-old", "lea-new"} if step == "link" and not owes else {"lea-old"})


# --- The way to a fresh sign-in ----------------------------------------------------------------------------------------


def test_a_refused_change_without_a_password_names_the_provider_and_a_fresh_sign_in_there_opens_it(
    client: TestClient, operator: Account, provider: FakeProvider
) -> None:
    lea = fresh_browser()
    _lea_and_another_provider(client, provider, lea)
    with SessionLocal() as db:
        db.execute(update(AuthSession).where(AuthSession.account_id == _row("lea").id)
                   .values(created_at=utcnow() - timedelta(minutes=6)))
        db.commit()
    changes = ({"name": "lea.new"}, {"email": "lea@example.com"})
    for change in changes:
        refused = lea.put("/api/me/profile", json=change)
        assert refused.status_code == 403, refused.text
        detail = refused.json()["detail"]
        assert detail["code"] == "fresh_sign_in_required"
        assert detail["providers"] == [{"slug": "sso", "label": "Test SSO"}]
    plain = location(lea.get("/api/oidc/sso/start"))
    assert "prompt=" not in plain, "an ordinary sign-in lets the provider's session through"
    started = location(lea.get("/api/oidc/sso/start", params={"fresh": "1", "next": "/settings/profile"}))
    assert oidc_helpers.fakes.query_of(started)["prompt"] == "login"
    assert started.startswith(plain.split("?")[0]) and "max_age" not in started
    assert location(come_back(lea, provider, started)) == "/settings/profile"
    for change in changes:
        saved = lea.put("/api/me/profile", json=change)
        assert saved.status_code == 200, saved.text
