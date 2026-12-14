"""The operator's own languages, for the language menus: the routes of the shared module ``sprachen``
(``nexsprachen.api``) under the same paths as before (``/api/locales``, ``/{code}``), with ``/template`` beside them.

Readable without signing in: the sign-in page is shown in the chosen language too, and the texts are the same for
everybody. The list names the built-in languages too now (``built_in``, ``own``); the page of before skipped them
already."""

from __future__ import annotations

from typing import Any

from ..deps import require_operator
from ..errors import error as refusal
from ..services import locales  # noqa: F401  (configures the module before its routes are used)
from ..vendor.nexsprachen import api


def _error(code: str, message: str, status: int, values: dict[str, Any]) -> Exception:
    return refusal(code, message, status, **values)


#: The names the routes had in ``/openapi.json`` before the module (FastAPI's ids from nextrans's own functions, the
#: summaries, ``LocaleEntry`` for the list's entries and the answer of an upload): a client generated from the old
#: description keeps working. The template is new and keeps the module's names.
OPERATION_IDS = {
    "list": "list_locales_api_locales_get",
    "read": "read_locale_api_locales__code__get",
    "upload": "upload_locale_api_locales__code__put",
    "remove": "delete_locale_api_locales__code__delete",
}
SUMMARIES = {
    "list": "Languages the operator added",
    "read": "The texts of one added language",
    "upload": "Add or replace a language (operator)",
    "remove": "Remove an added language (operator)",
}
SCHEMA_NAMES = {"LanguageEntry": "LocaleEntry", "LocaleEntry": "LocaleEntry"}

router = api.router(operator=require_operator, error=_error, tags=["locales"], operation_ids=OPERATION_IDS,
                    summaries=SUMMARIES, schema_names=SCHEMA_NAMES)
