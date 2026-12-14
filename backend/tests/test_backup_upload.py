"""A backup brought in from elsewhere through the shared module sicherung (Settings, Storage and backups): the module's
contract tests cover the upload itself; here what is nextrans's own, the ceiling of the request body
(``middleware.LARGE_BODIES``) above the 16 MB of an ordinary request."""

from __future__ import annotations

import base64
import os

from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.models import Account, Setting

from .conftest import PASSWORD

PREFIX = "/api/server/storage/backups"


def _header(password: str = PASSWORD) -> dict[str, str]:
    return {"x-backup-password": base64.b64encode(password.encode("utf-8")).decode("ascii")}


def test_an_archive_larger_than_an_ordinary_request_goes_up(client: TestClient, operator: Account) -> None:
    """Ordinary requests stop at 16 MB; a real backup is bigger, and the upload has its own ceiling."""
    with SessionLocal() as db:
        # Room a backup carries: 18 MB of chance that does not compress below 16 MB.
        db.add(Setting(key="filler-of-the-test", value=base64.b64encode(os.urandom(18 * 1024 * 1024)).decode("ascii")))
        db.commit()
    made = client.post(PREFIX, json={"note": "before the move"})
    assert made.status_code in (200, 201), made.text
    name = made.json()["name"]
    archive = client.post(f"{PREFIX}/{name}/download", json={"password": PASSWORD}).content
    assert len(archive) > 16 * 1024 * 1024
    answer = client.post(f"{PREFIX}/upload", content=archive, headers=_header())
    assert answer.status_code == 201, answer.text
    assert answer.json()["name"].endswith("-upload.zip")
