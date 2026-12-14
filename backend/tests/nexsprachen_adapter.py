"""nexsprachen contract tests: nextrans's adapter (copied once from the module's template, now nextrans's file).

The contract tests in ``backend/tests/nexsprachen/`` run the module inside nextrans: its routes under ``/api/locales``
(readable without signing in, the sign-in page needs them), its check of operators and its folder of before
(``locales_dir``, by default ``<data_dir>/locales``). The page makes the template from its English texts, so the
server hands out none. The database and data folder are the ones of the test session (``tests/conftest.py``).
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any, ClassVar

from sprachen_contract import StandardAdapter


class Adapter(StandardAdapter):
    package = "app.vendor.nexsprachen"
    prefix = "/api/locales"
    also: tuple[str, ...] = ()
    built_in: ClassVar[dict[str, str]] = {"de": "Deutsch", "en": "English"}
    public_read = True
    has_template = False
    # The names of nextrans's routes in its description before the module (written out here, not taken from the router,
    # so a changed name in routers/locales.py shows). nextrans publishes its description under /api/openapi.json only
    # with NEXTRANS_API_DOCS; the tests run without, so description() hands over app.openapi().
    openapi_path = "/api/openapi.json"
    operation_ids: ClassVar[dict[str, str]] = {
        "list": "list_locales_api_locales_get",
        "read": "read_locale_api_locales__code__get",
        "upload": "upload_locale_api_locales__code__put",
        "remove": "delete_locale_api_locales__code__delete",
    }
    summaries: ClassVar[dict[str, str]] = {
        "list": "Languages the operator added",
        "read": "The texts of one added language",
        "upload": "Add or replace a language (operator)",
        "remove": "Remove an added language (operator)",
    }
    schema_names: ClassVar[dict[str, str]] = {"LanguageEntry": "LocaleEntry", "LocaleEntry": "LocaleEntry"}

    def start(self) -> None:
        from app.config import get_settings
        from app.services import locales

        settings = get_settings()
        self._before = settings.locales_dir
        # A fresh folder, as on a new server.
        self._folder = Path(tempfile.mkdtemp(prefix="nextrans-locales-"))
        settings.locales_dir = self._folder
        locales.configure()
        self._clients: list[Any] = []

    def stop(self) -> None:
        from app.config import get_settings
        from app.services import locales

        for client in self._clients:
            client.close()
        get_settings().locales_dir = self._before
        locales.configure()
        shutil.rmtree(self._folder, ignore_errors=True)

    def offered_template(self) -> dict[str, Any]:
        """The template nextrans's page offers (``LanguagesCard template={ENGLISH}``): its English texts with those of the
        shared modules it merges in (``i18n/index.ts``: own, oidc, konten, post, in that order), through the module's
        ``texts_only`` like the page's ``textsOnly``, with ``_meta``."""
        import json

        from app.vendor import nexsprachen

        source = Path(__file__).resolve().parents[2] / "frontend" / "src"
        english: dict[str, Any] = {}
        for part in ("i18n/en.json", "vendor/nexoidc/oidc.en.json", "vendor/nexkonten/konten.en.json",
                     "vendor/nexpost/post.en.json"):
            english |= json.loads((source / part).read_text(encoding="utf-8"))
        return {"_meta": {"name": "Name of the language in itself, for example Nederlands"},
                **nexsprachen.texts_only(english)}

    def restart(self) -> None:
        """nextrans's start on the same folder, the whole of it (``main.lifespan``: ``configure``, then
        ``tidy_at_start``, as in production)."""
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app):
            pass

    def description(self) -> dict[str, Any]:
        """nextrans's own description of its interface, the one it publishes with ``NEXTRANS_API_DOCS``."""
        from app.main import app

        return app.openapi()

    def client(self, role: str) -> Any:
        from app.models import MEMBER, OPERATOR
        from tests.conftest import make_account, new_client

        if role == "anonymous":
            client = new_client()
        else:
            client = new_client(make_account(f"sprachen-{role}", OPERATOR if role == "operator" else MEMBER))
        self._clients.append(client)
        return client
