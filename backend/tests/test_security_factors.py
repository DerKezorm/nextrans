"""konten 1.4.0, the same in every app: no authenticator app for an account without a password (one from before goes
with a fresh sign-in at its provider), recovery codes for every second factor (new ones with a passkey alone, codes with
a first passkey), the code step takes a recovery code of an account whose second step is a passkey, and ``me`` names
the number of passkeys."""

from __future__ import annotations

import secrets
import uuid

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import SIGN_IN_OIDC, Account
from app.security import SESSION_COOKIE, start_session
from app.services import settings_service, totp
from app.services.konten_store import SWITCH_FACTOR_REQUIRED, KontenStore
from app.vendor.nexkonten import factor
from app.vendor.nexkonten.common import utcnow
from app.vendor.nexkonten.model2 import Passkey

from .conftest import PASSWORD, make_account, sign_in
from .nexkonten.webauthn_device import Device

LOCAL = "http://localhost"


def person(name: str) -> TestClient:
    client = TestClient(app, base_url="http://testserver", headers={"X-Nextrans-Client": f"tab-{name:0<8}"})
    sign_in(client, make_account(name))
    return client


def provider_account(name: str, *, base: str = "http://testserver", provider_checked: bool = False
                     ) -> tuple[TestClient, int]:
    """An account only at its provider, signed in just now (a fresh sign-in); ``provider_checked``: through a
    provider the entry trusts with the second factor."""
    with SessionLocal() as db:
        row = Account(name=name, role="member", sign_in=SIGN_IN_OIDC, email=f"{name}@example.com")
        db.add(row)
        db.commit()
        token = start_session(db, row, "127.0.0.1", "tests", provider_checked=provider_checked)
        account_id = row.id
    client = TestClient(app, base_url=base, headers={"X-Nextrans-Client": f"tab-{name:0<8}"})
    client.cookies.set(SESSION_COOKIE, token)
    return client, account_id


def add_key(account_id: int) -> None:
    """A passkey straight into the store (signing in with it is the module's contract test)."""
    with SessionLocal() as db:
        KontenStore(db).add_passkey(Passkey(uid=uuid.uuid4().hex, account_id=account_id,
                                            credential_id=secrets.token_bytes(32), public_key=b"key", sign_count=0,
                                            name="Phone", created_at=utcnow()))
        db.commit()


def account_id_of(client: TestClient) -> int:
    return int(client.get("/api/auth/me").json()["id"])


# --- 1. No authenticator app for an account without a password -------------------------------------------------------


def test_an_account_without_a_password_sets_up_no_app_but_turns_one_from_before_off() -> None:
    other, account_id = provider_account("idp-anna")
    begun = other.post("/api/auth/totp/begin")
    assert begun.status_code == 409 and begun.json()["detail"]["code"] == "oidc_account"
    confirmed = other.post("/api/auth/totp/confirm", json={"code": "123456", "password": ""})
    assert confirmed.status_code == 409 and confirmed.json()["detail"]["code"] == "oidc_account"
    with SessionLocal() as db:
        KontenStore(db).set_totp(account_id, factor.new_seed())
        db.commit()
    assert other.get("/api/auth/me").json()["two_factor"] is True
    # The module sends no password; the fresh sign-in at the provider confirms it.
    off = other.post("/api/auth/totp/disable", json={"password": ""})
    assert off.status_code == 200, off.text
    assert off.json()["two_factor"] is False


def test_an_account_with_a_password_still_needs_it_to_turn_the_app_off(client: TestClient, operator: Account) -> None:
    begun = client.post("/api/auth/totp/begin").json()
    code = totp.code_at(begun["secret"], totp.time.time())
    assert client.post("/api/auth/totp/confirm", json={"code": code, "password": PASSWORD}).status_code == 200
    refused = client.post("/api/auth/totp/disable", json={"password": ""})
    assert refused.status_code == 401 and refused.json()["detail"]["code"] == "wrong_password"
    assert client.get("/api/auth/me").json()["two_factor"] is True


# --- 2. New recovery codes with any second factor ---------------------------------------------------------------------


def test_new_codes_with_a_passkey_alone() -> None:
    anna = person("anna")
    refused = anna.post("/api/auth/totp/recovery", json={"password": PASSWORD})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "factor_missing"
    add_key(account_id_of(anna))
    wrong = anna.post("/api/auth/totp/recovery", json={"password": "not the password at all"})
    assert wrong.status_code == 401 and wrong.json()["detail"]["code"] == "wrong_password"
    made = anna.post("/api/auth/totp/recovery", json={"password": PASSWORD})
    assert made.status_code == 200, made.text
    assert len(made.json()["recovery_codes"]) == factor.RECOVERY_CODES
    assert made.json()["account"]["two_factor_recovery_left"] == factor.RECOVERY_CODES


def test_new_codes_for_an_account_without_a_password_by_its_fresh_sign_in() -> None:
    other, account_id = provider_account("idp-bert")
    assert other.post("/api/auth/totp/recovery", json={}).json()["detail"]["code"] == "factor_missing"
    add_key(account_id)
    made = other.post("/api/auth/totp/recovery", json={})
    assert made.status_code == 200, made.text
    assert len(made.json()["recovery_codes"]) == factor.RECOVERY_CODES


# --- 3. Codes with the first passkey ----------------------------------------------------------------------------------


def _add_passkey(client: TestClient, device: Device, password: str = PASSWORD, origin: str = LOCAL) -> dict:
    begun = client.post("/api/auth/passkeys/begin", json={"password": password}, headers={"Origin": origin})
    assert begun.status_code == 200, begun.text
    step = begun.json()
    finished = client.post("/api/auth/passkeys/finish", headers={"Origin": origin},
                           json={"token": step["token"], "credential": device.create(step["options"]), "name": "Phone"})
    assert finished.status_code == 200, finished.text
    return finished.json()


def test_the_first_passkey_brings_recovery_codes_the_second_none() -> None:
    anna = person("anna")
    first = _add_passkey(anna, Device(LOCAL, "localhost"))
    assert first["name"] == "Phone" and first["uid"]
    assert len(first["recovery_codes"]) == factor.RECOVERY_CODES
    second = _add_passkey(anna, Device(LOCAL, "localhost"))
    assert second["recovery_codes"] is None
    me = anna.get("/api/auth/me").json()
    assert me["passkeys"] == 2 and me["two_factor_recovery_left"] == factor.RECOVERY_CODES


def test_removing_the_last_factor_takes_the_codes_along() -> None:
    anna = person("anna")
    made = _add_passkey(anna, Device(LOCAL, "localhost"))
    gone = anna.request("DELETE", f"/api/auth/passkeys/{made['uid']}", json={"password": PASSWORD})
    assert gone.status_code == 200, gone.text
    assert gone.json()["passkeys"] == 0 and gone.json()["two_factor_recovery_left"] == 0
    # A new first passkey brings new codes again.
    assert len(_add_passkey(anna, Device(LOCAL, "localhost"))["recovery_codes"]) == factor.RECOVERY_CODES


# --- 4. The code step for an account whose second step is a passkey ---------------------------------------------------


def _required(on: bool) -> None:
    with SessionLocal() as db:
        settings_service.save(db, {SWITCH_FACTOR_REQUIRED: on})


def test_a_passkey_account_with_codes_gets_the_code_step_and_a_recovery_code_signs_in(
    client: TestClient, operator: Account
) -> None:
    anna = person("anna")
    anna_id = account_id_of(anna)
    add_key(anna_id)
    codes = anna.post("/api/auth/totp/recovery", json={"password": PASSWORD}).json()["recovery_codes"]
    _required(True)
    browser = TestClient(app, base_url="http://testserver", headers={"X-Nextrans-Client": "tab-anna0002"})
    answer = browser.post("/api/auth/login", json={"name": "anna", "password": PASSWORD})
    assert answer.status_code == 200, answer.text
    # The code field shows (no ``code: false``), next to "Use a passkey".
    assert answer.json() == {"second_factor": True, "passkey": True}
    used = browser.post("/api/auth/login/totp", json={"code": codes[0]})
    assert used.status_code == 200, used.text
    assert used.json()["name"] == "anna" and used.json()["two_factor_recovery_left"] == factor.RECOVERY_CODES - 1


def test_a_passkey_account_without_codes_left_gets_no_code_field(client: TestClient, operator: Account) -> None:
    anna = person("anna")
    add_key(account_id_of(anna))
    _required(True)
    browser = TestClient(app, base_url="http://testserver", headers={"X-Nextrans-Client": "tab-anna0003"})
    answer = browser.post("/api/auth/login", json={"name": "anna", "password": PASSWORD})
    assert answer.json() == {"second_factor": True, "passkey": True, "code": False}
    refused = browser.post("/api/auth/login/totp", json={"code": "aaaaa-bbbbb"})
    assert refused.status_code == 401 and refused.json()["detail"]["code"] == "second_factor_expired"


def test_an_account_that_owes_the_factor_adds_a_passkey_and_is_free_then(client: TestClient, operator: Account) -> None:
    """E70: the page that requires the factor (Security) shows the box "Passkeys" beside the app; its calls answer
    while the session may only set a factor up, and the first passkey brings the codes and ends the duty. (An account
    without a password: ``test_an_account_without_a_password_owes_a_passkey_where_one_can_be_added``.)"""
    _required(True)
    anna = person("anna")
    me = anna.get("/api/auth/me").json()
    assert me["second_factor_setup_required"] is True and me["factor_state"] == "required"
    assert anna.get("/api/oidc/me").json()["detail"]["code"] == "second_factor_setup_required"
    assert anna.get("/api/auth/passkeys").json() == []
    made = _add_passkey(anna, Device(LOCAL, "localhost"))
    assert len(made["recovery_codes"]) == factor.RECOVERY_CODES
    me = anna.get("/api/auth/me").json()
    assert me["second_factor_setup_required"] is False and me["factor_state"] == "passkey"
    assert me["passkeys"] == 1 and me["two_factor_recovery_left"] == factor.RECOVERY_CODES
    assert anna.get("/api/oidc/me").status_code == 200


# --- konten 1.4.0: the duty for an account without a password -----------------------------------------------------------

PUBLIC = "https://folk.example.com"


def _server(**values: object) -> None:
    with SessionLocal() as db:
        settings_service.save(db, values)


def _locked(client: TestClient) -> bool:
    """What ``me`` says and what the lock does, which must agree."""
    me = client.get("/api/auth/me").json()
    refused = client.get("/api/oidc/me")
    locked = refused.status_code == 403 and refused.json()["detail"]["code"] == "second_factor_setup_required"
    assert me["second_factor_setup_required"] is locked, me
    assert (me["factor_state"] == "required") is locked, me
    return locked


def test_an_account_without_a_password_owes_a_passkey_where_one_can_be_added() -> None:
    """konten 1.4.0 (a): the operator asks a factor of everybody, the provider is not trusted with it, the app has a
    public https address and passkeys are on: the account lands on the required page until it adds a passkey, which
    it does without a password (a fresh sign-in at its provider); then it is free."""
    _required(True)
    _server(public_url=PUBLIC)
    other, _ = provider_account("idp-owed", base=PUBLIC)
    assert _locked(other) is True
    made = _add_passkey(other, Device(PUBLIC, "folk.example.com"), password="", origin=PUBLIC)
    assert len(made["recovery_codes"]) == factor.RECOVERY_CODES
    assert _locked(other) is False
    assert other.get("/api/auth/me").json()["factor_state"] == "passkey"
    assert other.get("/api/oidc/me").status_code == 200


@pytest.mark.parametrize("setting", [
    {"public_url": ""}, {"public_url": "http://folk.example.com"}, {"public_url": PUBLIC, "passkeys_allowed": False}])
def test_an_account_without_a_password_is_spared_where_no_passkey_can_be_added(setting: dict[str, object]) -> None:
    """konten 1.4.0 (b): no public address, only an http one, or passkeys switched off: no passkey can be added here,
    so the account is not shut out (``common.factor_spared``)."""
    _required(True)
    _server(**setting)
    other, _ = provider_account("idp-spared", base=LOCAL)
    assert _locked(other) is False
    assert other.get("/api/auth/me").json()["factor_state"] == "none"


def test_a_sign_in_through_a_trusted_provider_is_not_locked() -> None:
    """konten 1.4.0 (c): an account without a password, passkeys possible, in a session through a provider the entry
    trusts with the second factor: nothing to set up (``provider_checked``). A session through an untrusted one is."""
    _required(True)
    _server(public_url=PUBLIC)
    trusted, account_id = provider_account("idp-trusted", base=PUBLIC, provider_checked=True)
    assert _locked(trusted) is False
    assert trusted.get("/api/auth/me").json()["factor_state"] == "none"
    untrusted = TestClient(app, base_url=PUBLIC, headers={"X-Nextrans-Client": "tab-untrust0"})
    with SessionLocal() as db:
        row = db.get(Account, account_id)
        assert row is not None
        untrusted.cookies.set(SESSION_COOKIE, start_session(db, row, "127.0.0.1", "tests"))
    assert _locked(untrusted) is True


# --- 5. ``me`` names the passkeys -------------------------------------------------------------------------------------


def test_me_names_the_number_of_passkeys() -> None:
    anna = person("anna")
    assert anna.get("/api/auth/me").json()["passkeys"] == 0
    add_key(account_id_of(anna))
    add_key(account_id_of(anna))
    assert anna.get("/api/auth/me").json()["passkeys"] == 2
