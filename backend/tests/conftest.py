"""Every test run gets its own empty data directory; nothing touches ``data/`` of the project."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator

_DATA = tempfile.mkdtemp(prefix="nextrans-tests-")
os.environ["NEXTRANS_DATA_DIR"] = _DATA
os.environ["NEXTRANS_DISABLE_BACKGROUND"] = "1"
os.environ["NEXTRANS_FRONTEND_DIST"] = os.path.join(_DATA, "no-frontend")
# Set, not removed: a value in the environment wins over a .env file in the project, a removed one does not.
os.environ["NEXTRANS_LOCALES_DIR"] = os.path.join(_DATA, "locales")
os.environ["NEXTRANS_LOG_LEVEL"] = ""
os.environ["NEXTRANS_API_DOCS"] = "false"
# Argon2 as cheap as it goes: the tests make many accounts. The strength itself is Argon2's business.
os.environ["NEXTRANS_ARGON2_TIME"] = "1"
os.environ["NEXTRANS_ARGON2_MEMORY_KIB"] = "1024"
os.environ["NEXTRANS_ARGON2_PARALLELISM"] = "1"
# Never GitHub from a test: port 9 refuses at once.
os.environ["NEXTRANS_UPDATE_URL"] = "http://127.0.0.1:9/releases/latest"
os.environ["NEXTRANS_SECRET_KEY"] = "test-secret-key-for-the-test-run-only"
SETUP_CODE = "test-setup-code-of-the-tests"
os.environ["NEXTRANS_SETUP_TOKEN"] = SETUP_CODE

import shutil  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import delete  # noqa: E402

from app import clock  # noqa: E402
from app import db as db_module  # noqa: E402
from app import main as main_module  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import SessionLocal, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import MEMBER, OPERATOR, Account, Base, Setting  # noqa: E402
from app.models_drawers import ChangeClock, ChangeGone  # noqa: E402
from app.routers import health  # noqa: E402
from app.security import SESSION_COOKIE, brake, hash_password, start_session  # noqa: E402
from app.services import (  # noqa: E402
    blobs,
    device_push,
    geraete,
    guest_links,
    storage,
    totp,
    updates,
    widget_push,
)

DATA_DIR = _DATA
TAB = {"X-Nextrans-Client": "tab-tests000"}


# The contract tests of the shared modules (``tests/nexoidc``, ``tests/nexkonten``, ``tests/nexpost`` and the others) bring their own
# ``conftest.py`` (unchanged from the modules, guarded by checksums). pytest loads them all as ``conftest``; whichever
# came last stands in ``sys.modules``, and ``from conftest import ...`` of a contract test then found another one's
# (in a parallel run, depending on the order). While collecting and before every test ``sys.modules["conftest"]``
# points to the ``conftest.py`` nearest to the test.
_CONFTESTS: dict[Path, object] = {}


def pytest_plugin_registered(plugin: object, manager: object) -> None:
    path = getattr(plugin, "__file__", None)
    if path and Path(path).name == "conftest.py":
        _CONFTESTS[Path(path).resolve().parent] = plugin


def _nearest_conftest(path: Path) -> None:
    import sys

    for folder in [Path(path).resolve(), *Path(path).resolve().parents]:
        module = _CONFTESTS.get(folder)
        if module is not None:
            sys.modules["conftest"] = module  # type: ignore[assignment]
            return


def pytest_collectstart(collector: pytest.Collector) -> None:
    if isinstance(collector, pytest.Module):
        _nearest_conftest(collector.path)


def pytest_runtest_setup(item: pytest.Item) -> None:
    _nearest_conftest(item.path)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """A test that measures time against a limit (``@pytest.mark.timing``) says nothing beside nine other workers
    using the machine: in a parallel run (pytest-xdist) it is skipped, ``pytest -m timing`` runs them on their own."""
    if not os.environ.get("PYTEST_XDIST_WORKER"):
        return
    skip = pytest.mark.skip(reason="timing: runs on its own after the parallel run (pytest -m timing)")
    for item in items:
        if "timing" in item.keywords:
            item.add_marker(skip)


def _schema_version() -> int:
    """SQLite's count of changes to the schema (``PRAGMA schema_version``): any table, column or index made, changed
    or dropped, and another database file in its place, show as another number."""
    with db_module.engine.connect() as connection:
        return int(connection.exec_driver_sql("PRAGMA schema_version").scalar() or 0)


def once_per_schema(function):
    """``function`` checks and makes the schema; it runs again only when the schema changed since it last ran. Every
    test starts the app anew (its own ``TestClient``), and the start checked every table and column each time: about
    a second per test, the larger part of a full run. A test that changes the schema, or puts another database in
    place (a restored backup), still gets the real check. Called with arguments (a session), it always runs."""
    seen: dict[str, int | None] = {"version": None}

    def wrapper(*args, **kwargs):
        if args or kwargs:
            return function(*args, **kwargs)
        if seen["version"] is not None and seen["version"] == _schema_version():
            return None
        result = function()
        seen["version"] = _schema_version()
        return result

    wrapper.__wrapped__ = function
    return wrapper


# The checks of the start (``main.lifespan``: tables, columns, indexes).
main_module.init_db = once_per_schema(main_module.init_db)


@pytest.fixture(scope="session", autouse=True)
def schema() -> None:
    init_db()


def _no_relay(_url: str, _body: dict) -> int:
    raise OSError("no push relay in tests")


@pytest.fixture(autouse=True)
def clean_db(schema: None) -> Iterator[None]:
    with SessionLocal() as db:
        for table in reversed(Base.metadata.sorted_tables):
            db.execute(delete(table))
        db.execute(delete(Setting))
        # Emptying the tables above fired the triggers of the change clock (SRV-7): their tombstones and the clock
        # go last, so every test starts at 0 with no tombstone.
        db.execute(delete(ChangeGone))
        db.execute(delete(ChangeClock))
        db.commit()
    # Backups of the test before are none of this one's.
    shutil.rmtree(Path(_DATA) / "backups", ignore_errors=True)
    # Nor the files the test before left: a test that looks at the files on disk sees its own only.
    shutil.rmtree(get_settings().files_dir, ignore_errors=True)
    brake.forget()
    totp.forget()
    updates.forget()
    health.forget()
    storage.forget_footprint()
    storage.forget_full_warning()
    blobs.forget()
    guest_links.forget_places()
    device_push.forget()
    widget_push.WIDGETS.forget()
    # Nothing ever goes to the real push relay from a test: a test that wants the posts puts its recorder here.
    geraete.Hooks.send = _no_relay
    clock.reset()
    yield
    app.dependency_overrides.clear()
    clock.reset()


PASSWORD = "correct horse battery"


def make_account(name: str, role: str = MEMBER, password: str = PASSWORD, email: str | None = None) -> Account:
    """An account with a password, straight into the database; its address ``<name>@example.com`` unless given."""
    with SessionLocal() as db:
        row = Account(name=name, display_name=name.capitalize(),
                      email=f"{name}@example.com" if email is None else email, role=role,
                      password_hash=hash_password(password))
        db.add(row)
        db.commit()
        db.expunge(row)
    return row


def sign_in(client: TestClient, account: Account) -> None:
    """The client carries a session of ``account`` from now on (a real one, as after signing in)."""
    with SessionLocal() as db:
        row = db.get(Account, account.id)
        assert row is not None
        token = start_session(db, row, "127.0.0.1", "tests")
    client.cookies.set(SESSION_COOKIE, token)


def new_client(account: Account | None = None) -> TestClient:
    """Another browser, signed in as ``account`` when one is given. Close it (``with``) when done."""
    client = TestClient(app, base_url="http://testserver", headers=TAB)
    if account is not None:
        sign_in(client, account)
    return client


def _operator(client: TestClient) -> Account:
    with SessionLocal() as db:
        row = db.query(Account).filter_by(name="tester").one_or_none()
        if row is not None:
            db.expunge(row)
    if row is None:
        row = make_account("tester", OPERATOR)
    sign_in(client, row)
    return row


@pytest.fixture
def client() -> Iterator[TestClient]:
    # As the interface does: every request names its tab (changes are refused without it).
    with TestClient(app, base_url="http://testserver", headers=TAB) as test_client:
        yield test_client


@pytest.fixture
def operator(client: TestClient) -> Account:
    """The signed-in operator ``tester``."""
    return _operator(client)


@pytest.fixture
def account(client: TestClient) -> Account:
    """The same as ``operator``, under the name the tests of the frame use."""
    return _operator(client)


@pytest.fixture(scope="module")
def http_server() -> Iterator[str]:
    """A real server in a thread: only it breaks a download off as a browser does."""
    running = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    for _ in range(500):
        if running.started:
            break
        time.sleep(0.01)
    yield f"http://127.0.0.1:{running.servers[0].sockets[0].getsockname()[1]}"
    running.should_exit = True
    thread.join(10)


def pair_device(account_id: int, name: str = "Test iPhone") -> str:
    """A paired device of the account, made the way a pairing makes it (``nexgeraete.devices.add``): its key."""
    from app.services import geraete
    from app.vendor import nexgeraete

    with SessionLocal() as db:
        store = geraete.GeraeteStore(db)
        holder = store.holder(account_id)
        assert holder is not None
        _device, key = nexgeraete.devices.add(store, geraete.CONFIG, holder, name=name, kind="ios",
                                              via=nexgeraete.VIA_QR, now=geraete.clock())
        store.commit()
    return key
