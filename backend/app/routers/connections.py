"""API keys (the shared module schluessel): the module's routes for the cards "API-Schlüssel" (Mein Konto ›
Verbindungen), "Schnittstellen" (Server › Verbindungen) and "API-Schlüssel aller Konten" (Server › Konten) under
``/api/connections``, for a signed-in browser only (``require_browser_account``; a key never manages keys).

What a key reaches, and how it is checked, stands in ``deps.py`` (``KEY_RIGHTS``) and ``services/schluessel_store.py``.
"""

from __future__ import annotations

from ..deps import require_browser_account, require_operator
from ..services import schluessel_store
from ..vendor.nexschluessel import api

router = api.router(config=schluessel_store.CONFIG, store=schluessel_store.store, account=require_browser_account,
                    operator=require_operator, address=schluessel_store.address, tags=["keys"])
