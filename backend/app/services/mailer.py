"""Whether nextrans can send mail, and in which language a mail goes out. Every system mail is written and sent by the
shared post module (``vendor/nexpost``, post 1.1.0: the invitation and "Forgot your password?" at once with
``outbox.deliver_now``, everything else through its outbox, ``services/kontenpost``, ``services/post_store``);
nextrans's own mailer of before is gone, only its rule of the language stays here.

Off until the operator enters a server: the link to copy is always enough. A mail goes out in the language of whoever
receives it, as the account module says since konten 1.2.0 (``mail_language``): the receiver's own language, else
their browser's; for a mail somebody sends off, else theirs (their account, their page, their browser); else the
server's, which is its oldest active operator's (own, then browser's); else English. An invitation to somebody without
an account speaks the inviter's chain (``invite_language``).
"""

from __future__ import annotations

import logging
import unicodedata
from collections.abc import Iterable

from sqlalchemy.orm import Session

from ..models import Account
from ..vendor import nexkonten, nexpost
from . import settings_service
from .konten_store import KontenStore

logger = logging.getLogger("nextrans.mail")

def configured(db: Session) -> bool:
    values = settings_service.get_all(db)
    return bool(values["smtp_host"] and values["smtp_from"])


#: The languages of nextrans's own words beside the post module's letters (the requests of AI programs, notifications):
#: a language they have no words in falls through to the next.
OWN_LANGUAGES = ("de", "en")


def _first(choices: Iterable[str | None], languages: Iterable[str]) -> str:
    """The first of ``choices`` in ``languages`` (``de-AT`` counts as ``de``), else English."""
    known = tuple(languages)
    for choice in choices:
        code = (choice or "").split("-")[0].split("_")[0].strip().lower()
        if code in known:
            return code
    return "en"


def mail_language(db: Session, account_id: int | str | None) -> str:
    """The language of a mail of the account module to ``account_id`` (None: somebody without an account), the same
    in every nex app since konten 1.2.0 and post 1.2.0: the account's own language, its browser's, the operator's own,
    the operator's browser's (``Store.first_operator``: the oldest still active), the first the post module has texts
    for, else English."""
    store = KontenStore(db)
    account = store.get_account(account_id) if account_id is not None else None
    return nexpost.letters.language_for(*nexkonten.profiles.mail_languages(store, account))


def invite_language(db: Session, inviter: Account, page: str = "") -> str:
    """The language of an invitation to somebody without an account (konten 1.2.0): the inviter's own language, the
    page it is sent from, then the rest of the inviter's chain (``mail_languages`` of the inviting account: browser's,
    the operator's own and browser's), else English."""
    store = KontenStore(db)
    account = store.get_account(inviter.id)
    own = account.language if account is not None else ""
    return nexpost.letters.language_for(own, page, *nexkonten.profiles.mail_languages(store, account))


def sender_languages(sender: Account, page: str = "") -> tuple[str, ...]:
    """What whoever sends a mail off reads, best first: their account's language, the page they are on, their
    browser's."""
    return sender.language or "", page, sender.browser_language or ""


def language_for(db: Session, receiver: Account | None, *sender: str,
                 languages: Iterable[str] = OWN_LANGUAGES) -> str:
    """The language of nextrans's own words to ``receiver`` (``languages``: those it has words in): the account
    module's chain (konten 1.2.0: its own language, its browser's, the server's, which is the oldest active
    operator's own and browser's), else English. A mail somebody sends off (the test mail) puts ``sender``
    (``sender_languages``) between the receiver's and the server's."""
    chosen = (receiver.language, receiver.browser_language) if receiver is not None else ()
    server = nexkonten.profiles.mail_languages(KontenStore(db), None)
    return _first((*chosen, *sender, *server), languages)


def one_line(text: str) -> str:
    """A name in a mail: one line, every control character (C0, DEL, C1, line and paragraph separators) a space."""
    return " ".join("".join(" " if unicodedata.category(char) in {"Cc", "Zl", "Zp"} else char for char in text).split())
