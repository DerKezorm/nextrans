"""What the tests of the drawers (TRANS-2 to TRANS-4) share: a drawer, a share, a file put in over tus."""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from httpx import Response

from app.db import SessionLocal
from app.models import Account
from app.models_drawers import DrawerShare

TUS = {"Tus-Resumable": "1.0.0"}


def later(days: float = 7) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


def make_drawer(client: TestClient, name: str = "Urlaub Kroatien", days: float = 7, **extra: Any) -> dict[str, Any]:
    answer = client.post("/api/drawers", json={"name": name, "expires_at": later(days), **extra})
    assert answer.status_code == 201, answer.text
    return answer.json()


def share(drawer_id: int, account: Account, level: str) -> None:
    """A share as the dialog of TRANS-7 will make it (straight into the table until then)."""
    with SessionLocal() as db:
        found = db.query(DrawerShare).filter_by(drawer_id=drawer_id, account_id=account.id).one_or_none()
        if found is None:
            db.add(DrawerShare(drawer_id=drawer_id, account_id=account.id, level=level))
        else:
            found.level = level
        db.commit()


def metadata(**values: object) -> str:
    return ",".join(f"{key} {base64.b64encode(str(value).encode()).decode()}" for key, value in values.items())


def start_upload(client: TestClient, drawer_id: int, name: str, length: int, folder: int | None = None) -> Response:
    meta = {"drawer": drawer_id, "name": name}
    if folder is not None:
        meta["folder"] = folder
    return client.post("/api/uploads", headers={**TUS, "Upload-Length": str(length), "Upload-Metadata": metadata(**meta)})


def send(client: TestClient, location: str, data: bytes, offset: int = 0) -> Response:
    return client.patch(location, content=data, headers={**TUS, "Upload-Offset": str(offset),
                                                         "Content-Type": "application/offset+octet-stream"})


def put_in(client: TestClient, drawer_id: int, name: str, data: bytes, folder: int | None = None) -> int:
    """A whole file over tus; answers the entry's id."""
    started = start_upload(client, drawer_id, name, len(data), folder)
    assert started.status_code == 201, started.text
    if not data:
        return int(started.headers["Nextrans-Entry"])
    done = send(client, started.headers["Location"], data)
    assert done.status_code == 204, done.text
    return int(done.headers["Nextrans-Entry"])


def contents(client: TestClient, drawer_id: int) -> list[dict[str, Any]]:
    answer = client.get(f"/api/drawers/{drawer_id}")
    assert answer.status_code == 200, answer.text
    return answer.json()["entries"]


def names(client: TestClient, drawer_id: int, parent: int | None = None) -> list[str]:
    return sorted(row["name"] for row in contents(client, drawer_id) if row["parent_id"] == parent)


def new_folder(client: TestClient, drawer_id: int, name: str, parent: int | None = None) -> dict[str, Any]:
    answer = client.post(f"/api/drawers/{drawer_id}/folders", json={"name": name, "parent_id": parent})
    assert answer.status_code == 201, answer.text
    return answer.json()
