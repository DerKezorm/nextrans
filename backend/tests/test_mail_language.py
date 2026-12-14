"""Mails in the language of whoever receives them: the receiver's account language,
else their browser's at the last sign-in; else whoever sends the mail off (their account, their page, their browser);
else the instance's (the first operator's has no language of its own); else English. ``de-AT`` counts as
``de``. An invitation goes to an address no account has yet, so it speaks the inviter's: their own language, the
page it is sent from, their browser's, then the operator's (konten 1.2.0). Since the shared post
module the letters are its (``vendor/nexpost``, the same in every nex app); the texts are compared word for word where a
word is the proof."""

from __future__ import annotations

import json
from collections.abc import Iterator
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.models import Account
from app.services import mailer, settings_service

from .conftest import PASSWORD, SETUP_CODE, make_account
from .oidc_helpers import FakeProvider, configure, fresh_browser, sign_in_via_oidc
from .oidc_helpers import provider as oidc_provider

provider = oidc_provider


class _FakeSmtp:
    """Stands in for the mail server of the shared post module (``nexpost.use_smtp``)."""

    def __init__(self, mails: list[EmailMessage]) -> None:
        self.mails = mails

    def send_message(self, message: EmailMessage) -> None:
        self.mails.append(message)

    def login(self, *_: object) -> None:
        pass

    def quit(self) -> None:
        pass

    def close(self) -> None:
        pass



@pytest.fixture
def sent() -> Iterator[list[EmailMessage]]:
    from app.vendor import nexpost

    mails: list[EmailMessage] = []
    nexpost.use_smtp(lambda _settings, _timeout, _context: _FakeSmtp(mails))
    with SessionLocal() as db:
        settings_service.save(db, {"smtp_host": "smtp.example.com", "smtp_from": "trans@example.com",
                                   "public_url": "https://trans.example.com"})
        db.commit()
    yield mails
    nexpost.use_smtp(None)


def _set(name: str, **values: str) -> None:
    with SessionLocal() as db:
        row = db.query(Account).filter_by(name=name).one()
        for key, value in values.items():
            setattr(row, key, value)
        db.commit()


def _get(name: str) -> Account:
    with SessionLocal() as db:
        row = db.query(Account).filter_by(name=name).one()
        db.expunge(row)
        return row


def _body(message: EmailMessage) -> str:
    plain = message.get_body(("plain",))
    return str(plain.get_content() if plain is not None else message.get_content())


def test_a_mail_somebody_sends_off_puts_the_sender_between_the_receiver_and_the_server(
        client: TestClient, operator: Account) -> None:
    """konten 1.2.0: the receiver's own language and browser's come first, then whoever sends it off, then the
    server's (the oldest active operator's), the first the post module has texts for (de, en, fr), else English."""
    from app.vendor import nexpost

    make_account("zoe")
    _set("zoe", browser_language="fr")
    _set("tester", language="de")
    every = nexpost.letters.LANGUAGES
    with SessionLocal() as db:
        zoe = db.query(Account).filter_by(name="zoe").one()
        assert mailer.language_for(db, zoe, "en", languages=every) == "fr"
        assert mailer.mail_language(db, zoe.id) == "fr"
        assert mailer.language_for(db, None, "en-GB", languages=every) == "en"
        assert mailer.language_for(db, None, "", "pl", languages=every) == "de", "no mail texts in Polish: the server's"
        assert mailer.mail_language(db, None) == "de"
    _set("tester", language="", browser_language="")
    with SessionLocal() as db:
        assert mailer.mail_language(db, None) == "en"


def test_nextranss_own_words_take_the_same_chain_where_they_have_the_language(
        client: TestClient, operator: Account) -> None:
    """The mails, the requests of AI programs and the notifications speak German and English only:
    the account module's chain (own, browser's, the operator's own and browser's), a language without words of nextrans
    falls through to the next."""
    make_account("zoe")
    _set("tester", language="", browser_language="de")
    with SessionLocal() as db:
        zoe = db.query(Account).filter_by(name="zoe").one()
        assert mailer.language_for(db, zoe) == "de", "nothing kept: the operator's browser"
    _set("zoe", browser_language="en-GB")
    with SessionLocal() as db:
        assert mailer.language_for(db, db.query(Account).filter_by(name="zoe").one()) == "en"
    _set("zoe", language="fr", browser_language="de-AT")
    with SessionLocal() as db:
        zoe = db.query(Account).filter_by(name="zoe").one()
        assert mailer.language_for(db, zoe) == "de", "no words of nextrans in French: the browser's German"
        assert mailer.mail_language(db, zoe.id) == "fr", "the post module writes French"


def test_an_invitation_to_an_address_without_an_account_speaks_the_inviters_language(
        client: TestClient, operator: Account, sent: list[EmailMessage]) -> None:
    _set("tester", display_name="Robin Keller", language="de")
    answer = client.post("/api/invites", json={"email": "new@example.com", "send": True, "days": 7, "language": "en"})
    assert answer.status_code == 201, answer.text
    message = sent[-1]
    assert message["Subject"] == "Robin Keller lädt dich zu nextrans ein"
    body = _body(message)
    assert "Robin Keller lädt dich zu nextrans ein. Mit dem Knopf legst du dein Konto an." in body
    assert answer.json()["link"] in body
    # How long it holds, in the receiver's words.
    assert "Die Einladung gilt 7 Tage." in body


def test_an_english_invitation_keeps_its_wording_and_says_how_long_it_holds(
        client: TestClient, operator: Account, sent: list[EmailMessage]) -> None:
    answer = client.post("/api/invites", json={"email": "new@example.com", "send": True})
    assert answer.status_code == 201, answer.text
    message = sent[-1]
    assert message["Subject"] == "Tester invites you to nextrans"
    body = _body(message)
    assert "Tester invites you to nextrans. The button below makes your account." in body
    assert "The invitation holds for 7 days." in body


def test_names_stay_on_one_line(client: TestClient, operator: Account, sent: list[EmailMessage]) -> None:
    """A display name with a line break would start a new header line in the subject."""
    _set("tester", display_name="Robin\r\nBcc: x@example.com")
    answer = client.post("/api/invites", json={"email": "new@example.com", "send": True})
    assert answer.status_code == 201, answer.text
    message = sent[-1]
    assert message["Subject"] == "Robin Bcc: x@example.com invites you to nextrans"
    assert "\n" not in str(message["Subject"]) and message["Bcc"] is None


def test_without_anybody_saying_a_language_the_first_operators_counts(
        client: TestClient, operator: Account, sent: list[EmailMessage]) -> None:
    """The inviter has no language and their page sends none: the instance speaks, which is its first operator."""
    make_account("lead", role="operator")
    _set("tester", language="de")
    with fresh_browser(client) as other:
        assert other.post("/api/auth/login", json={"name": "lead", "password": PASSWORD}).status_code == 200
        answer = other.post("/api/invites", json={"email": "new@example.com", "send": True})
    assert answer.status_code == 201, answer.text
    assert "lädt dich" in str(sent[-1]["Subject"])


def test_names_lose_every_control_character(client: TestClient, operator: Account, sent: list[EmailMessage]) -> None:
    """Not only line breaks: DEL, C1 controls such as NEL and the Unicode line and paragraph separators break a header
    or a line too, and none of them belongs in a name."""
    odd = "Robin" + chr(127) + "Keller" + chr(0x85) + "aus" + chr(0x2028) + "Team" + chr(0x2029) + "Nord" + chr(27) + "!" + chr(0x9b) + "2J"
    _set("tester", display_name=odd)
    answer = client.post("/api/invites", json={"email": "new@example.com", "send": True})
    assert answer.status_code == 201, answer.text
    message = sent[-1]
    assert message["Subject"] == "Robin Keller aus Team Nord ! 2J invites you to nextrans"
    assert "Robin Keller aus Team Nord ! 2J invites you to nextrans." in _body(message)


def test_the_test_mail_finds_the_account_whatever_the_case_of_the_address(
        client: TestClient, operator: Account, sent: list[EmailMessage]) -> None:
    make_account("zoe")
    _set("zoe", email="zoe@example.com", language="de")
    answer = client.post("/api/settings/mail-test", json={"to": "Zoe@Example.COM", "language": "en"})
    assert answer.status_code == 204, answer.text
    assert sent[-1]["Subject"] == "Testmail von nextrans"


@pytest.mark.parametrize(("owner", "operator_language", "page", "expect"), [
    ("de", "en", "en", "Testmail von nextrans"),
    ("", "de", "en", "Testmail von nextrans"),
    ("", "", "de", "Testmail von nextrans"),
    ("en", "de", "de", "Test mail from nextrans"),
    ("", "", "", "Test mail from nextrans"),
])
def test_the_test_mail_speaks_the_language_of_whoever_receives_it(
        client: TestClient, operator: Account, sent: list[EmailMessage], owner: str, operator_language: str,
        page: str, expect: str) -> None:
    make_account("zoe")
    _set("zoe", email="zoe@example.com", language=owner)
    _set("tester", language=operator_language)
    answer = client.post("/api/settings/mail-test", json={"to": "zoe@example.com", "language": page})
    assert answer.status_code == 204, answer.text
    assert sent[-1]["Subject"] == expect
    assert (
        "Wenn du das liest, kann nextrans Mails verschicken." if "Testmail" in expect
        else "If you read this, nextrans can send mail."
    ) in _body(sent[-1])


def test_a_sign_in_notes_the_browsers_language(client: TestClient, operator: Account) -> None:
    make_account("zoe")
    with fresh_browser(client) as browser:
        answer = browser.post("/api/auth/login", json={"name": "zoe", "password": PASSWORD},
                              headers={"Accept-Language": "de-AT,de;q=0.9,en;q=0.8"})
        assert answer.status_code == 200, answer.text
    assert _get("zoe").browser_language == "de"
    with fresh_browser(client) as browser:
        browser.post("/api/auth/login", json={"name": "zoe", "password": PASSWORD}, headers={"Accept-Language": "*"})
    assert _get("zoe").browser_language == "de", "a header without a language keeps what was known"


def test_a_sign_in_through_oidc_notes_the_browsers_language(
        client: TestClient, operator: Account, provider: FakeProvider) -> None:
    configure(client, provider)
    browser = fresh_browser(client)
    browser.headers["Accept-Language"] = "de-CH"
    answer = sign_in_via_oidc(browser, provider)
    assert answer.status_code == 303, answer.text
    with SessionLocal() as db:
        row = db.query(Account).filter_by(email="alex@example.com").one()
        assert row.browser_language == "de"


def test_the_setup_keeps_the_browsers_language_beside_the_one_chosen(client: TestClient) -> None:
    """konten 1.2.0: the setup hands the request's Accept-Language to the module (``setup(browser=)``)."""
    made = client.post("/api/setup", json={"code": SETUP_CODE, "display_name": "Boss", "name": "boss",
                                           "password": "a long enough password",
                                           "password_confirm": "a long enough password", "language": "en"},
                       headers={"Accept-Language": "fr-CH,fr;q=0.9"})
    assert made.status_code == 200, made.text
    assert (_get("boss").language, _get("boss").browser_language) == ("en", "fr")


def _letters_to(address: str, sent: list[EmailMessage]) -> list[str]:
    """The subjects of what went to ``address``: from the outbox and from the mail server."""
    from sqlalchemy import select

    from app.models_accounts import MailOutbox

    with SessionLocal() as db:
        letters = [json.loads(row.letter) for row in db.scalars(select(MailOutbox).order_by(MailOutbox.id))]
    subjects = [letter["subject"] for letter in letters if letter["to"] == address]
    return subjects + [str(message["Subject"]) for message in sent if message["To"] == address]


def test_new_sign_in_speaks_the_browser_of_an_account_without_a_language(
        client: TestClient, operator: Account, sent: list[EmailMessage]) -> None:
    """The bug of 29.11.2026 (found in nexmail): "New sign-in" went out in English to an account that kept no
    language of its own but signed in from a German browser."""
    make_account("zoe")
    _set("tester", language="en")
    with fresh_browser(client) as browser:
        answer = browser.post("/api/auth/login", json={"name": "zoe", "password": PASSWORD},
                              headers={"Accept-Language": "de-DE,de;q=0.9,en;q=0.8", "User-Agent": "Firefox"})
        assert answer.status_code == 200, answer.text
    assert sorted(set(_letters_to("zoe@example.com", sent))) == ["Neue Anmeldung bei nextrans"]


def test_an_invitation_taken_keeps_the_browser_and_its_first_mail_speaks_it(
        client: TestClient, operator: Account, sent: list[EmailMessage]) -> None:
    """konten 1.2.0: taking an invitation chooses no language; the new account follows its browser from the start,
    so the link to confirm its address already comes in its browser's language, not the operator's."""
    _set("tester", language="en")
    made = client.post("/api/invites", json={"email": "", "days": 7})
    assert made.status_code == 201, made.text
    token = made.json()["link"].rsplit("/", 1)[-1]
    with fresh_browser(client) as browser:
        answer = browser.post(f"/api/invite/{token}", json={
            "display_name": "Nina", "name": "nina", "email": "nina@example.com", "password": "a long enough password",
            "password_confirm": "a long enough password"}, headers={"Accept-Language": "de-CH,de;q=0.9"})
        assert answer.status_code == 200, answer.text
    assert (_get("nina").language, _get("nina").browser_language) == ("", "de")
    assert _letters_to("nina@example.com", sent) == ["Bestätige deine Adresse für nextrans"]


def test_the_letters_of_nextrans_take_the_same_chain(client: TestClient, operator: Account) -> None:
    """post 1.2.0: ``Store.recipient`` (the letters of nextrans itself) speaks as the mails of the account module."""
    from app.services.post_store import PostStore

    zoe = make_account("zoe")
    _set("tester", language="de")
    with SessionLocal() as db:
        assert PostStore(db).recipient(zoe.id).language == "de", "nothing kept: the operator's"  # type: ignore[union-attr]
    _set("zoe", browser_language="fr")
    with SessionLocal() as db:
        assert PostStore(db).recipient(zoe.id).language == "fr"  # type: ignore[union-attr]
    _set("zoe", language="en")
    with SessionLocal() as db:
        assert PostStore(db).recipient(zoe.id).language == "en"  # type: ignore[union-attr]


@pytest.mark.parametrize(("inviter", "page", "browser", "expect"), [
    ("de", "en", "", "Tester lädt dich zu nextrans ein"),
    ("", "fr", "de", "Tester vous invite à nextrans"),
    ("", "", "de", "Tester lädt dich zu nextrans ein"),
    ("", "pl", "fr", "Tester vous invite à nextrans"),
])
def test_an_invitation_speaks_the_inviters_language_then_the_page_then_the_inviters_browser(
        client: TestClient, operator: Account, sent: list[EmailMessage], inviter: str, page: str, browser: str,
        expect: str) -> None:
    """konten 1.2.0 (decided 29.11.2026): the inviter's own language, the page the invitation is sent from, the
    inviter's browser's, the operator's, English."""
    _set("tester", language=inviter, browser_language=browser)
    answer = client.post("/api/invites", json={"email": "new@example.com", "send": True, "language": page})
    assert answer.status_code == 201, answer.text
    assert sent[-1]["Subject"] == expect


def test_an_invitation_takes_the_inviters_chain_not_only_the_first_operators(
        client: TestClient, operator: Account, sent: list[EmailMessage]) -> None:
    make_account("lead", role="operator")
    _set("tester", language="de")
    _set("lead", browser_language="fr")
    with fresh_browser(client) as other:
        assert other.post("/api/auth/login", json={"name": "lead", "password": PASSWORD}).status_code == 200
        answer = other.post("/api/invites", json={"email": "new@example.com", "send": True})
    assert answer.status_code == 201, answer.text
    assert "vous invite" in str(sent[-1]["Subject"])
