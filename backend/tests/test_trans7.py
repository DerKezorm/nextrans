"""TRANS-7, sharing a drawer with accounts of the server, on the server's side: the dialog of the module teilen and its
mail (AC-1, AC-2, AC-3, AC-5, AC-10, EC-5, EC-6, EC-7, EC-8, EC-9), what "Bearbeiten" and "Lesen" may do (AC-4, AC-7,
EC-11, EC-13), what the people it is shared with see (AC-9), leaving (AC-6, EC-3), an account deleted or blocked
(EC-2, EC-14), the owner's room (EC-4) and the end of a drawer (EC-12). The contract of the module runs in
``tests/nexteilen``; the page's side is ``frontend/src/trans7.test.tsx``."""

from __future__ import annotations

import json
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app import clock
from app.db import SessionLocal
from app.models import Account, AuthSession, utcnow
from app.models_accounts import MailOutbox
from app.models_drawers import Drawer, DrawerShare, Entry
from app.services import account_cleanup, settings_service

from .conftest import PASSWORD, make_account, new_client
from .drawer_helpers import make_drawer, new_folder, put_in, send, share, start_upload

SHARING = "/api/sharing/drawer"


def _mail_on() -> None:
    with SessionLocal() as db:
        settings_service.save(db, {"smtp_host": "smtp.example.com", "smtp_from": "trans@example.com",
                                   "public_url": "https://trans.example.com"})


def _letters(kind: str = "share") -> list[dict[str, object]]:
    with SessionLocal() as db:
        rows = [json.loads(row.letter) for row in db.scalars(select(MailOutbox).order_by(MailOutbox.id))]
    return [row for row in rows if row["kind"] == kind]


def _share(client: TestClient, drawer_id: int, account: Account, level: str, **headers: str) -> dict:
    answer = client.put(f"{SHARING}/{drawer_id}/people/{account.id}", json={"level": level}, headers=headers)
    assert answer.status_code == 200, answer.text
    return answer.json()


def _sees(client: TestClient, drawer_id: int) -> str | None:
    """The level under which the drawer stands in the client's "Mit mir geteilt", or None."""
    listing = client.get("/api/drawers").json()
    return next((row["level"] for row in listing["shared"] if row["id"] == drawer_id), None)


# --- The dialog and the mail -----------------------------------------------------------------------------------------


def test_trans7_ac1_ac2_ac3_share_with_read_and_edit_seen_at_once_with_the_modules_mail(client: TestClient,
                                                                                          operator: Account) -> None:
    _mail_on()
    drawer = make_drawer(client, "Urlaub Kroatien")
    ben, anna = make_account("ben"), make_account("anna")
    dialog = client.get(f"{SHARING}/{drawer['id']}").json()
    assert dialog["levels"] == ["read", "edit"]
    assert dialog["default_level"] == "read"
    assert dialog["owner"]["id"] == operator.id
    assert dialog["me"]["level"] == "owner"
    assert dialog["people"] == []
    _share(client, drawer["id"], ben, "read")
    answer = _share(client, drawer["id"], anna, "edit")
    assert [(row["person"]["name"], row["level"]) for row in answer["people"]] == [("Ben", "read"), ("Anna", "edit")]
    # Seen at once, nothing to accept (AC-3).
    with new_client(ben) as his, new_client(anna) as hers:
        assert _sees(his, drawer["id"]) == "read"
        assert _sees(hers, drawer["id"]) == "edit"
        assert his.get(f"/api/drawers/{drawer['id']}").json()["level"] == "read"
    letters = _letters()
    assert sorted(letter["to"] for letter in letters) == ["anna@example.com", "ben@example.com"]
    assert all(f"https://trans.example.com/d/{drawer['id']}" in str(letter["text"]) for letter in letters)
    # AC-2: the level per person in "Hat Zugriff"; a change mails nothing.
    changed = _share(client, drawer["id"], ben, "edit")
    assert {row["person"]["name"]: row["level"] for row in changed["people"]} == {"Ben": "edit", "Anna": "edit"}
    assert len(_letters()) == 2


def test_trans7_ac1_ac3_the_dialogs_tick_off_sends_no_mail_and_the_share_holds(client: TestClient,
                                                                              operator: Account) -> None:
    _mail_on()
    drawer = make_drawer(client)
    ben = make_account("ben")
    _share(client, drawer["id"], ben, "read", **{"X-Nextrans-Share-Mail": "off"})
    assert _letters() == []
    with new_client(ben) as his:
        assert _sees(his, drawer["id"]) == "read"


def test_trans7_ac10_the_persons_own_tick_wins_over_the_dialog_and_comes_back(client: TestClient,
                                                                             operator: Account) -> None:
    _mail_on()
    ben = make_account("ben")
    with new_client(ben) as his:
        assert his.get("/api/me/notices").json()["shared"] is True
        assert his.put("/api/me/notices", json={"shared": False}).json()["shared"] is False
        first = make_drawer(client, "Erste")
        _share(client, first["id"], ben, "read")
        assert _letters() == []
        assert _sees(his, first["id"]) == "read"
        his.put("/api/me/notices", json={"shared": True})
        second = make_drawer(client, "Zweite")
        _share(client, second["id"], ben, "edit")
    assert [letter["to"] for letter in _letters()] == ["ben@example.com"]


def test_trans7_ec9_without_a_mail_server_the_share_holds(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    ben = make_account("ben")
    _share(client, drawer["id"], ben, "edit")
    with new_client(ben) as his:
        assert _sees(his, drawer["id"]) == "edit"


def test_trans7_ec8_twice_the_same_share_makes_one_share_and_one_mail(client: TestClient, operator: Account) -> None:
    _mail_on()
    drawer = make_drawer(client)
    ben = make_account("ben")
    _share(client, drawer["id"], ben, "read")
    _share(client, drawer["id"], ben, "read")
    with SessionLocal() as db:
        assert len(db.scalars(select(DrawerShare).where(DrawerShare.drawer_id == drawer["id"])).all()) == 1
    assert len(_letters()) == 1


def test_trans7_ec5_ec6_the_row_holds_neither_oneself_nor_blocked_nor_deleted(client: TestClient,
                                                                              operator: Account) -> None:
    drawer = make_drawer(client)
    # EC-6: alone on the server, nobody to pick.
    assert client.get("/api/sharing/people").json() == {"people": []}
    ben, gone, shut = make_account("ben"), make_account("gone"), make_account("shut")
    with SessionLocal() as db:
        db.get(Account, gone.id).deleted_at = utcnow()
        db.get(Account, shut.id).blocked_at = utcnow()
        db.commit()
    people = client.get("/api/sharing/people").json()["people"]
    assert [row["name"] for row in people] == ["Ben"]
    assert all("email" not in row and "address" not in row for row in people)
    # Somebody tapped again only changes the level.
    _share(client, drawer["id"], ben, "read")
    _share(client, drawer["id"], ben, "edit")
    assert [row["level"] for row in client.get(f"{SHARING}/{drawer['id']}").json()["people"]] == ["edit"]


def test_trans7_ec7_no_link_for_guests_in_the_dialog_yet_and_sharing_goes_on_with_guests_switched_off(
        client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    assert client.get(f"{SHARING}/{drawer['id']}").json()["guest"]["offered"] is False
    with SessionLocal() as db:
        settings_service.save(db, {"guest_links": False})
    ben = make_account("ben")
    _share(client, drawer["id"], ben, "read")
    assert client.put(f"{SHARING}/{drawer['id']}/guest-link", json={"expires_on": None}).status_code == 409


# --- Taking back, leaving -------------------------------------------------------------------------------------------


def test_trans7_ac5_ec3_taken_back_the_drawer_is_gone_for_the_person_and_what_it_put_in_stays(
        client: TestClient, operator: Account) -> None:
    _mail_on()
    drawer = make_drawer(client)
    ben = make_account("ben")
    _share(client, drawer["id"], ben, "edit")
    with new_client(ben) as his:
        put_in(his, drawer["id"], "von-ben.txt", b"hi")
        answer = client.delete(f"{SHARING}/{drawer['id']}/people/{ben.id}")
        assert answer.status_code == 200
        assert answer.json()["people"] == []
        assert _sees(his, drawer["id"]) is None
        assert his.get(f"/api/drawers/{drawer['id']}").status_code == 404
    assert [row["name"] for row in client.get(f"/api/drawers/{drawer['id']}").json()["entries"]] == ["von-ben.txt"]
    assert len(_letters()) == 1


def test_trans7_ac6_ec3_leaving_keeps_everything_for_the_owner_sends_no_mail_and_a_new_share_brings_it_back(
        client: TestClient, operator: Account) -> None:
    _mail_on()
    drawer = make_drawer(client)
    for level in ("read", "edit"):
        ben = make_account(f"ben{level}")
        _share(client, drawer["id"], ben, level)
        with new_client(ben) as his:
            if level == "edit":
                put_in(his, drawer["id"], "von-ben.txt", b"hi")
            assert his.delete(f"{SHARING}/{drawer['id']}/people/{ben.id}").status_code == 204
            assert _sees(his, drawer["id"]) is None
            assert his.get(f"/api/drawers/{drawer['id']}").status_code == 404
            _share(client, drawer["id"], ben, level)
            assert _sees(his, drawer["id"]) == level
    # No mail to the owner when somebody leaves; the shares mailed their people only.
    assert "tester@example.com" not in [letter["to"] for letter in _letters()]
    assert [row["name"] for row in client.get(f"/api/drawers/{drawer['id']}").json()["entries"]] == ["von-ben.txt"]
    # The owner cannot leave its own drawer.
    assert client.delete(f"{SHARING}/{drawer['id']}/people/{operator.id}").status_code == 422


# --- What each level may do ------------------------------------------------------------------------------------------


def test_trans7_ac4_bearbeiten_changes_the_contents_but_nothing_of_the_drawer_itself(client: TestClient,
                                                                                    operator: Account) -> None:
    drawer = make_drawer(client)
    ben = make_account("ben")
    _share(client, drawer["id"], ben, "edit")
    other = make_account("other")
    with new_client(ben) as his:
        file_id = put_in(his, drawer["id"], "a.txt", b"12345")
        folder = new_folder(his, drawer["id"], "Fotos")
        base = f"/api/drawers/{drawer['id']}"
        assert his.patch(f"{base}/entries/{file_id}", json={"name": "b.txt"}).status_code == 200
        assert his.post(f"{base}/entries/move", json={"ids": [file_id], "target_id": folder["id"]}).status_code == 200
        assert his.post(f"{base}/entries/delete", json={"ids": [file_id]}).status_code == 200
        refused = {
            "extend": his.post(f"{base}/extend", json={"expires_at": (utcnow() + timedelta(days=3)).isoformat()}),
            "rename": his.patch(base, json={"name": "Meins"}),
            "color": his.patch(base, json={"color": "red"}),
            "icon": his.patch(base, json={"icon": "star"}),
            "delete": his.delete(base),
        }
        assert {key: answer.status_code for key, answer in refused.items()} == dict.fromkeys(refused, 403)
        # Sharing on, the dialog, a link for guests: only the owner (never "weiter teilen").
        assert his.get(f"{SHARING}/{drawer['id']}").status_code == 403
        assert his.put(f"{SHARING}/{drawer['id']}/people/{other.id}", json={"level": "read"}).status_code == 403
        assert his.put(f"{SHARING}/{drawer['id']}/guest-link", json={"expires_on": None}).status_code in (403, 409)
    assert client.get(base).json()["name"] == "Urlaub Kroatien"


def test_trans7_ac7_lesen_sees_and_downloads_everything_but_changes_nothing(client: TestClient,
                                                                            operator: Account) -> None:
    drawer = make_drawer(client)
    file_id = put_in(client, drawer["id"], "a.txt", b"12345")
    ben = make_account("ben")
    _share(client, drawer["id"], ben, "read")
    base = f"/api/drawers/{drawer['id']}"
    with new_client(ben) as his:
        assert his.get(f"/api/downloads/entries/{file_id}").content == b"12345"
        assert his.get(f"/api/downloads/drawers/{drawer['id']}/zip").status_code == 200
        refused = {
            "put in": start_upload(his, drawer["id"], "b.txt", 3),
            "folder": his.post(f"{base}/folders", json={"name": "X"}),
            "rename": his.patch(f"{base}/entries/{file_id}", json={"name": "c.txt"}),
            "move": his.post(f"{base}/entries/move", json={"ids": [file_id], "target_id": None}),
            "delete": his.post(f"{base}/entries/delete", json={"ids": [file_id]}),
            "extend": his.post(f"{base}/extend", json={"expires_at": (utcnow() + timedelta(days=3)).isoformat()}),
            "drawer": his.patch(base, json={"name": "Meins"}),
            "remove": his.delete(base),
        }
        assert {key: answer.status_code for key, answer in refused.items()} == dict.fromkeys(refused, 403)
    assert [row["name"] for row in client.get(base).json()["entries"]] == ["a.txt"]


def test_trans7_ec11_ec13_set_to_lesen_an_upload_under_way_ends_and_what_arrived_stays(client: TestClient,
                                                                                     operator: Account) -> None:
    drawer = make_drawer(client)
    ben = make_account("ben")
    _share(client, drawer["id"], ben, "edit")
    with new_client(ben) as his:
        put_in(his, drawer["id"], "fertig.txt", b"done")
        started = start_upload(his, drawer["id"], "halb.bin", 10)
        assert send(his, started.headers["Location"], b"12345").status_code == 204
        file_id = next(row["id"] for row in client.get(f"/api/drawers/{drawer['id']}").json()["entries"])
        _share(client, drawer["id"], ben, "read")
        broken = send(his, started.headers["Location"], b"67890", offset=5)
        assert broken.status_code == 403
        assert broken.json()["detail"]["code"] == "read_only"
        assert start_upload(his, drawer["id"], "neu.txt", 3).status_code == 403
        # A download runs as before: "Lesen" still loads everything.
        assert his.get(f"/api/downloads/entries/{file_id}").content == b"done"
    assert [row["name"] for row in client.get(f"/api/drawers/{drawer['id']}").json()["entries"]] == ["fertig.txt"]


def test_trans7_ac8_ac9_the_owner_sees_who_has_it_the_people_only_the_owner(client: TestClient,
                                                                          operator: Account) -> None:
    drawer = make_drawer(client)
    ben, anna = make_account("ben"), make_account("anna")
    _share(client, drawer["id"], ben, "edit")
    _share(client, drawer["id"], anna, "read")
    mine = client.get(f"/api/drawers/{drawer['id']}").json()
    assert [(row["name"], row["level"]) for row in mine["access"]] == [("Ben", "edit"), ("Anna", "read")]
    with new_client(ben) as his:
        seen = his.get(f"/api/drawers/{drawer['id']}").json()
        assert seen["access"] == [] and seen["people"] == []
        assert seen["owner"]["name"] == "Tester"
        assert "Anna" not in json.dumps(seen)
        assert "Anna" not in json.dumps(his.get("/api/drawers").json())
        refused = his.get(f"{SHARING}/{drawer['id']}")
        assert refused.status_code == 403
        assert refused.json()["detail"]["code"] == "share_not_allowed"


# --- Accounts, room, the end of a drawer -----------------------------------------------------------------------------


def test_trans7_ec2_a_deleted_accounts_drawers_go_at_once_what_it_put_elsewhere_stays(client: TestClient,
                                                                                    operator: Account) -> None:
    mine = make_drawer(client, "Meine")
    ben, anna = make_account("ben"), make_account("anna")
    _share(client, mine["id"], ben, "edit")
    with new_client(ben) as his:
        own = make_drawer(his, "Bens")
        put_in(his, own["id"], "b.txt", b"123")
        put_in(his, mine["id"], "von-ben.txt", b"hi")
        his.put(f"{SHARING}/{own['id']}/people/{anna.id}", json={"level": "read"})
    impact = client.get(f"/api/accounts/{ben.id}/impact").json()
    assert (impact["drawers"], impact["files"], impact["shared"]) == (1, 1, 1)
    answer = client.request("DELETE", f"/api/accounts/{ben.id}", json={"current_password": PASSWORD})
    assert answer.status_code == 204, answer.text
    with SessionLocal() as db:
        assert db.get(Drawer, own["id"]) is None
        assert db.scalars(select(DrawerShare).where(DrawerShare.drawer_id == own["id"])).all() == []
        kept = db.scalars(select(Entry).where(Entry.drawer_id == mine["id"])).one()
        assert kept.name == "von-ben.txt"
        assert account_cleanup.counts(db, ben.id).drawers == 0
    with new_client(anna) as hers:
        assert _sees(hers, own["id"]) is None


def test_trans7_ec4_what_an_editor_puts_in_counts_in_the_owners_room(client: TestClient, operator: Account) -> None:
    drawer = make_drawer(client)
    ben = make_account("ben")
    _share(client, drawer["id"], ben, "edit")
    with SessionLocal() as db:
        settings_service.save(db, {"room_per_account_gb": 1})
    with new_client(ben) as his:
        put_in(his, drawer["id"], "a.txt", b"12345")
        assert client.get("/api/me/room").json()["used"] == 5
        assert his.get("/api/me/room").json()["used"] == 0
        full = start_upload(his, drawer["id"], "gross.bin", 1024**3)
        assert full.status_code == 413
        assert full.json()["detail"]["code"] == "room_full"
        assert full.json()["detail"]["own"] is False


def test_trans7_ec12_run_out_or_deleted_the_drawer_is_gone_for_everybody_it_was_shared_with(
        client: TestClient, operator: Account) -> None:
    ben = make_account("ben")
    soon = make_drawer(client, "Bald", days=2)
    other = make_drawer(client, "Weg")
    _share(client, soon["id"], ben, "read")
    _share(client, other["id"], ben, "edit")
    client.delete(f"/api/drawers/{other['id']}")
    with new_client(ben) as his:
        assert _sees(his, other["id"]) is None
        assert his.get(f"/api/drawers/{other['id']}").status_code == 404
        clock.shift(timedelta(days=2, minutes=1))
        assert _sees(his, soon["id"]) is None
        assert his.get(f"/api/drawers/{soon['id']}").status_code == 410
        assert client.get(f"{SHARING}/{soon['id']}").status_code == 404


def test_trans7_ec14_a_blocked_owners_drawer_stays_shared_with_its_levels(client: TestClient,
                                                                         operator: Account) -> None:
    owner = make_account("olga")
    ben, anna = make_account("ben"), make_account("anna")
    with new_client(owner) as hers:
        drawer = make_drawer(hers)
        _share(hers, drawer["id"], ben, "read")
        _share(hers, drawer["id"], anna, "edit")
    with SessionLocal() as db:
        db.get(Account, owner.id).blocked_at = utcnow()
        db.commit()
    with new_client(ben) as his, new_client(anna) as theirs:
        assert _sees(his, drawer["id"]) == "read"
        assert start_upload(his, drawer["id"], "x.txt", 3).status_code == 403
        put_in(theirs, drawer["id"], "von-anna.txt", b"ok")
        assert [row["name"] for row in his.get(f"/api/drawers/{drawer['id']}").json()["entries"]] == ["von-anna.txt"]


def test_trans7_the_people_it_is_shared_with_learn_nothing_of_the_owners_room_or_link_for_guests(
        client: TestClient, operator: Account) -> None:
    with SessionLocal() as db:
        settings_service.save(db, {"guest_url": "https://abholen.example.com"})
    drawer = make_drawer(client)["id"]
    put_in(client, drawer, "plan.pdf", b"x" * 100)
    assert client.post(f"/api/drawers/{drawer}/guest-link").status_code == 200
    own = client.get(f"/api/drawers/{drawer}").json()
    assert (own["room_used"], own["guest_link"]) == (100, True)
    for level in ("read", "edit"):
        anna = make_account(f"anna-{level}")
        share(drawer, anna, level)
        with new_client(anna) as other:
            seen = other.get(f"/api/drawers/{drawer}").json()
            assert (seen["room_used"], seen["guest_link"], seen["guest_link_state"]) == (None, False, None)
            assert other.get(f"/api/drawers/{drawer}/guest-link").status_code == 403


def test_trans7_a_drawer_that_ran_out_is_shared_with_nobody_and_no_mail_goes_out(client: TestClient,
                                                                                    operator: Account) -> None:
    _mail_on()
    drawer = make_drawer(client, "Kurz", days=1)["id"]
    ben = make_account("ben")
    # Its moment passed, the minute's round not yet there.
    clock.shift(timedelta(days=1, minutes=1))
    with SessionLocal() as db:
        db.execute(update(AuthSession).values(expires_at=utcnow() + timedelta(days=1)))
        db.commit()
    answer = client.put(f"{SHARING}/{drawer}/people/{ben.id}", json={"level": "read"})
    assert answer.status_code == 404
    assert client.get(f"{SHARING}/{drawer}").status_code == 404
    assert _letters() == []
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(DrawerShare)) == 0
