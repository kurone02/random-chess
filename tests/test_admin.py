import sqlite3
import subprocess
import sys

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from test_api import PASSWORD, database, match, player, socket  # noqa: F401

from backend import db, limits
from backend.app import app

OURS = {"origin": "http://testserver"}


def login(client, name, password=PASSWORD):
    return client.post("/api/login", json={"username": name, "password": password})


def run(*args):
    return subprocess.run([sys.executable, "admin.py", *args], capture_output=True, text=True)


@pytest.fixture
def admin(player):
    client = player("boss")
    assert "now an administrator" in run("grant", "BOSS").stdout
    client.headers.update(OURS)
    return client


def test_only_administrators_get_in(admin, player):
    normal = player("normal")
    normal.headers.update(OURS)
    routes = [route for route in app.openapi()["paths"] if route.startswith("/api/admin")]
    assert len(routes) >= 8
    for client, status in ((TestClient(app, headers=OURS), 401), (normal, 403)):
        for route in routes:
            url = route.format(username="boss", code="ABCDEF")
            for method in app.openapi()["paths"][route]:
                assert client.request(method, url).status_code == status, url
    assert not normal.get("/api/me").json()["is_admin"]
    assert admin.get("/api/me").json()["is_admin"]
    run("revoke", "boss")
    assert admin.get("/api/admin/overview").status_code == 403


@pytest.mark.parametrize("origin", [None, "null", "https://other.example", "http://testserver:8443"])
def test_changes_must_come_from_our_own_pages(admin, player, origin):
    player("victim")
    del admin.headers["origin"]
    headers = {"origin": origin} if origin else {}
    assert admin.post("/api/admin/users/victim/block", headers=headers).status_code == 403
    assert not admin.get("/api/admin/users?search=victim").json()[0]["blocked"]


def test_overview_and_lists(admin, match):
    _, _, code = match
    assert admin.get("/api/admin/overview").json() == {
        "users": 3, "blocked": 0, "playing": 1, "waiting": 0, "today": 1,
    }  # fmt: skip
    found = admin.get("/api/admin/users?search=WHI").json()
    assert [(user["username"], user["active_match"]) for user in found] == [("white", code)]
    assert "password_hash" not in found[0]
    assert admin.get("/api/admin/users?search=%25").json() == []
    listed = admin.get("/api/admin/matches").json()
    assert [(m["code"], m["white"], m["black"], m["status"]) for m in listed] == [(code, "white", "black", "playing")]
    assert "game" not in listed[0]


def test_reset_password_and_choose_a_new_one(admin, player):
    alice = player("alice")
    temporary = admin.post("/api/admin/users/alice/reset-password").json()["password"]
    assert alice.get("/api/me").json() is None
    assert login(alice, "alice").status_code == 401
    assert login(alice, "alice", temporary).status_code == 200
    assert alice.get("/api/me").json()["password_is_temporary"]

    elsewhere = TestClient(app)
    login(elsewhere, "alice", temporary)
    change = {"current": "wrong", "new": "brand new password"}
    assert alice.post("/api/password", json=change).status_code == 403
    assert alice.post("/api/password", json={**change, "current": temporary, "new": "short"}).status_code == 422
    assert alice.post("/api/password", json={**change, "current": temporary}).status_code == 204
    assert not alice.get("/api/me").json()["password_is_temporary"]
    assert elsewhere.get("/api/me").json() is None
    assert login(elsewhere, "alice", temporary).status_code == 401


def test_sign_out_everywhere_closes_the_live_game_but_keeps_it(admin, match):
    white, _, code = match
    with socket(white, code) as ws:
        ws.receive_json()
        assert admin.post("/api/admin/users/white/sign-out").status_code == 204
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()
    assert white.get("/api/me").json() is None
    login(white, "white")
    assert white.get("/api/me").json()["active_match"] == code


def test_block_and_unblock(admin, match):
    white, black, code = match
    with socket(white, code) as w, socket(black, code) as b:
        w.receive_json(), b.receive_json()
        assert admin.post("/api/admin/users/white/block").status_code == 204
        with pytest.raises(WebSocketDisconnect):
            w.receive_json()
        assert b.receive_json()["status"] == "cancelled"
    assert black.get("/api/me").json()["elo"] == 1200 and black.get("/api/me").json()["active_match"] is None
    assert white.get("/api/me").json() is None
    assert login(white, "white").json()["detail"] == "This account is blocked."
    assert login(white, "white", "wrong").status_code == 401  # Says nothing without the password.
    assert admin.post("/api/admin/users/white/unblock").status_code == 204
    assert login(white, "white").status_code == 200


def test_cancel_a_match_without_changing_ratings(admin, match):
    white, black, code = match
    with socket(white, code) as ws:
        ws.receive_json()
        assert admin.post(f"/api/admin/matches/{code}/cancel").status_code == 204
        assert ws.receive_json()["status"] == "cancelled"
        ws.send_json({"type": "move", "uci": "e2e4"})
        assert ws.receive_json()["type"] == "error"
    for client in (white, black):
        me = client.get("/api/me").json()
        assert (me["elo"], me["losses"], me["active_match"]) == (1200, 0, None)
    assert admin.post(f"/api/admin/matches/{code}/cancel").status_code == 409


def test_administrators_are_only_changed_on_the_server(admin):
    for action in ("block", "unblock", "sign-out", "reset-password"):
        assert admin.post(f"/api/admin/users/boss/{action}").status_code == 409
    assert admin.post("/api/admin/users/nobody/block").status_code == 404
    password = run("reset-password", "boss").stdout.split()[-1]
    assert login(admin, "boss", password).status_code == 200
    assert run("list").stdout == "boss\n"
    assert run("grant", "nobody").returncode == 1


def test_repeated_wrong_passwords_are_slowed_down(player):
    alice = player("alice")
    for _ in range(3):  # Signing in correctly never counts.
        assert login(alice, "alice").status_code == 200
    for _ in range(limits.sign_ins_by_address.most):
        assert login(alice, "alice", "wrong").status_code == 401
    refused = login(alice, "alice")
    assert refused.status_code == 429 and int(refused.headers["retry-after"]) > 800
    assert refused.json()["detail"] == "Too many attempts. Try again in 15 minutes."
    assert alice.get("/api/me").json()["username"] == "alice"  # Whoever is signed in stays so.


def test_one_account_is_protected_across_addresses(player, monkeypatch):
    alice = player("alice")
    monkeypatch.setattr(limits.sign_ins_by_account, "most", 3)
    for name in ("alice", "ALICE", "Alice"):
        assert login(alice, name, "wrong").status_code == 401
    limits.sign_ins_by_address.clear()
    assert login(alice, "alice").status_code == 429


def test_sign_ups_are_limited(player):
    client = player("user0")
    for number in range(1, limits.sign_ups_by_address.most):
        taken = {"username": "user0", "password": PASSWORD}
        assert client.post("/api/register", json=taken).status_code == 409  # Does not count.
        assert client.post("/api/register", json={**taken, "username": f"user{number}"}).status_code == 201
    assert client.post("/api/register", json={"username": "late", "password": PASSWORD}).status_code == 429


def test_attempts_expire(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(limits.time, "monotonic", lambda: now[0])
    limiter = limits.Limiter(2, 60)
    limiter.take("a"), limiter.take("a"), limiter.take("b")
    with pytest.raises(HTTPException):
        limiter.take("a")
    now[0] += 60
    limiter.take("a")


def test_older_databases_get_the_new_columns(tmp_path, monkeypatch):
    monkeypatch.setenv("RANDOM_CHESS_DB", str(tmp_path / "old.db"))
    connection = sqlite3.connect(tmp_path / "old.db")
    connection.execute(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,"
        " password_hash TEXT NOT NULL, elo REAL NOT NULL DEFAULT 1200, wins INTEGER NOT NULL DEFAULT 0,"
        " losses INTEGER NOT NULL DEFAULT 0, draws INTEGER NOT NULL DEFAULT 0)"
    )
    connection.execute("INSERT INTO users (username, password_hash, wins) VALUES ('old', 'x', 4)")
    connection.commit()
    connection.close()
    db.init()
    db.init()
    with db.connect() as connection:
        row = connection.execute("SELECT * FROM users").fetchone()
        assert (row["username"], row["wins"], row["is_admin"], row["blocked"]) == ("old", 4, 0, 0)
