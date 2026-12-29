import json
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend import app as app_module
from backend import db
from backend.app import app

PASSWORD = "correct horse"


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    monkeypatch.setenv("RANDOM_CHESS_DB", str(tmp_path / "test.db"))


@pytest.fixture
def player():
    clients = []

    def sign_up(name):
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        assert client.post("/api/register", json={"username": name, "password": PASSWORD}).status_code == 201
        return client

    yield sign_up
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def match(player):
    white, black = player("white"), player("black")
    code = white.post("/api/matches").json()["code"]
    assert black.post(f"/api/matches/{code}/join").status_code == 200
    return white, black, code


def socket(client, code):
    return client.websocket_connect(f"/api/matches/{code}/ws")


def test_sign_up_sign_out_sign_in(player):
    client = player("alice")
    assert client.get("/api/me").json()["username"] == "alice"
    client.post("/api/logout")
    assert client.get("/api/me").json() is None
    assert client.post("/api/login", json={"username": "alice", "password": "wrong"}).status_code == 401
    assert client.post("/api/login", json={"username": "nobody", "password": "wrong"}).status_code == 401
    assert client.post("/api/login", json={"username": "ALICE", "password": PASSWORD}).status_code == 200
    assert client.get("/api/me").json()["username"] == "alice"


def test_usernames_are_unique_and_validated(player):
    client = player("alice")
    for name, password, status in (
        ("Alice", PASSWORD, 409),
        ("a b", PASSWORD, 422),
        ("bob", "short", 422),
    ):
        assert client.post("/api/register", json={"username": name, "password": password}).status_code == status


def test_matches_need_an_account(player):
    code = player("alice").post("/api/matches").json()["code"]
    stranger = TestClient(app)
    assert stranger.post("/api/matches").status_code == 401
    assert stranger.post(f"/api/matches/{code}/join").status_code == 401
    with socket(stranger, code) as ws, pytest.raises(WebSocketDisconnect):
        ws.receive_json()


def test_one_active_match_per_player(match, player):
    white, black, code = match
    assert white.post("/api/matches").status_code == 409
    other = player("other")
    assert other.post(f"/api/matches/{code}/join").status_code == 409
    open_code = other.post("/api/matches").json()["code"]
    assert black.post(f"/api/matches/{open_code}/join").status_code == 409


def test_outsiders_cannot_open_the_game(match, player):
    player("other")
    for client in (TestClient(app), player("third")):  # Not signed in, or not a match to watch.
        with socket(client, "NOSUCH" if client.get("/api/me").json() else match[2]) as ws:
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()


def test_host_can_cancel_while_waiting(player):
    host = player("host")
    code = host.post("/api/matches").json()["code"]
    with socket(host, code) as ws:
        assert ws.receive_json()["status"] == "waiting"
        ws.send_json({"type": "cancel"})
        assert ws.receive_json()["status"] == "cancelled"
    assert host.get("/api/me").json()["active_match"] is None


def test_moves_reach_both_players_and_secrets_do_not(match):
    white, black, code = match
    with socket(white, code) as w, socket(black, code) as b:
        assert w.receive_json()["color"] == "w"
        start = b.receive_json()
        assert start["color"] == "b" and start["legal_moves"] == []

        w.send_json({"type": "roll"})
        rolled = w.receive_json()
        assert rolled["type"] == "rolled"
        mine = w.receive_json()
        assert mine["points"] == 0 and mine["pocket"][rolled["piece"]] == 1

        w.send_json({"type": "place", "piece": rolled["piece"], "square": "a2"})
        # Black's next message is about the placement: nothing gave the roll away.
        mine, theirs = w.receive_json(), b.receive_json()
        assert mine["fen"] == theirs["fen"]
        assert sum(theirs["pocket"].values()) == 0
        assert theirs["turn"] == "b" and theirs["points"] == 7 and theirs["legal_moves"]


def test_buying_and_paid_placing_stay_private_until_the_piece_is_on_the_board(match):
    white, black, code = match
    set_clock(code, points={"w": 15, "b": 6}, turn_started=time.time() - 100)
    with socket(white, code) as w, socket(black, code) as b:
        state = w.receive_json()
        assert (state["buy_prices"], state["empty_square_fee"]) == ({"r": 10, "q": 20}, 5)
        assert "e4" in state["empty_squares"] and "e5" not in state["empty_squares"]
        assert b.receive_json()["empty_squares"] == []

        w.send_json({"type": "buy", "piece": "q"})
        assert w.receive_json() == {"type": "error", "message": "You need 20 points to buy that piece."}
        w.send_json({"type": "buy", "piece": "r"})
        assert w.receive_json() == {"type": "bought", "piece": "r"}
        mine = w.receive_json()
        assert mine["points"] == 5 and mine["pocket"]["r"] == 1 and mine["turn"] == "w"
        assert 499 < mine["seconds_left"]["w"] <= 500

        w.send_json({"type": "place", "piece": "r", "square": "e4"})
        # Black's next message is about the placement: nothing gave the purchase away.
        mine, theirs = w.receive_json(), b.receive_json()
        assert mine["fen"] == theirs["fen"] and mine["points"] == 0
        assert theirs["last_move"] == ["e4"] and theirs["turn"] == "b" and theirs["points"] == 7


def test_bad_actions_are_refused_without_dropping_the_connection(match):
    white, black, code = match
    with socket(white, code) as w, socket(black, code) as b:
        w.receive_json(), b.receive_json()
        b.send_json({"type": "move", "uci": "e7e5"})
        assert b.receive_json() == {"type": "error", "message": "It is not your turn."}
        for text in ("not json", "[]", "{}", '{"type": "move"}', '{"type": "place", "piece": [], "square": {}}', '{"type": "buy", "piece": []}'):
            w.send_text(text)
            assert w.receive_json()["type"] == "error"
        w.send_json({"type": "move", "uci": "e2e4"})
        assert w.receive_json()["last_move"] == ["e2", "e4"]


@pytest.mark.parametrize("loser", [0, 1])
def test_resigning_updates_ratings(match, loser):
    code = match[2]
    with socket(match[loser], code) as ws:
        ws.receive_json()
        ws.send_json({"type": "resign"})
        state = ws.receive_json()
        assert state["status"] == "finished" and state["winner"] == "bw"[loser]
        ws.send_json({"type": "resign"})
        assert ws.receive_json()["type"] == "error"
    lost, won = match[loser].get("/api/me").json(), match[1 - loser].get("/api/me").json()
    assert (lost["elo"], lost["losses"], lost["active_match"]) == (1184, 1, None)
    assert (won["elo"], won["wins"]) == (1216, 1)
    table = match[0].get("/api/leaderboard").json()
    assert [row["username"] for row in table] == [won["username"], lost["username"]]


def test_react_app_is_served_next_to_the_api(tmp_path):
    (tmp_path / "index.html").write_text("<title>Random Chess</title>")
    (tmp_path.parent / "secret.txt").write_text("secret")
    mount = next(route for route in app.routes if isinstance(getattr(route, "app", None), app_module.ReactApp))
    original = mount.app
    mount.app = app_module.ReactApp(directory=tmp_path, html=True)
    try:
        client = TestClient(app)
        for path in ("/", "/match/ABC123", "/leaderboard"):
            assert "Random Chess" in client.get(path).text
        assert client.get("/assets/missing.js").status_code == 404
        assert client.get("/api/missing").status_code == 404
        assert "secret" not in client.get("/%2e%2e/secret.txt").text
    finally:
        mount.app = original


def set_clock(code, **changes):
    with db.connect() as connection:
        row = connection.execute("SELECT game FROM matches WHERE code = ?", (code,)).fetchone()
        connection.execute(
            "UPDATE matches SET game = ? WHERE code = ?", (json.dumps(json.loads(row["game"]) | changes), code)
        )


def test_host_chooses_the_time_and_it_starts_when_the_match_does(player):
    white, black = player("white"), player("black")
    assert white.post("/api/matches", json={"minutes": 0}).status_code == 422
    code = white.post("/api/matches", json={"minutes": 3}).json()["code"]
    assert black.get(f"/api/matches/{code}").json()["seconds_each"] == 180
    with socket(white, code) as ws:
        assert ws.receive_json()["seconds_left"] == {"w": 180, "b": 180}
        time.sleep(0.05)
        black.post(f"/api/matches/{code}/join")
        left = ws.receive_json()["seconds_left"]
        assert 179 < left["w"] <= 180 and left["b"] == 180


def test_moves_switch_the_clock_but_rolls_and_illegal_moves_do_not(match):
    white, _, code = match
    set_clock(code, turn_started=time.time() - 100)
    with socket(white, code) as ws:
        ws.receive_json()
        ws.send_json({"type": "move", "uci": "e2e5"})
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "roll"})
        ws.receive_json()
        left = ws.receive_json()["seconds_left"]
        assert 499 < left["w"] <= 500 and left["b"] == 600
        ws.send_json({"type": "move", "uci": "e2e4"})
        left = ws.receive_json()["seconds_left"]
        assert 499 < left["w"] <= 500 and 599 < left["b"] <= 600


def test_match_ends_by_itself_when_time_runs_out(match):
    white, black, code = match
    set_clock(code, clock={"w": 600.0, "b": 0.3})
    with socket(white, code) as ws:
        ws.receive_json()
        ws.send_json({"type": "move", "uci": "e2e4"})
        assert ws.receive_json()["status"] == "playing"
        state = ws.receive_json()  # Nobody acts: the server sends this on its own.
    assert (state["status"], state["winner"], state["end_reason"]) == ("finished", "w", "timeout")
    assert black.get("/api/me").json()["losses"] == 1
    assert white.get("/api/me").json()["wins"] == 1


def test_a_move_after_time_ran_out_does_not_count(match):
    white, _, code = match
    set_clock(code, turn_started=time.time() - 601)
    with socket(white, code) as ws:
        ws.receive_json()
        ws.send_json({"type": "move", "uci": "e2e4"})
        state = ws.receive_json()
    assert (state["winner"], state["end_reason"], state["last_move"]) == ("b", "timeout", [])


def test_restarting_the_server_does_not_use_up_time(match):
    white, _, code = match
    set_clock(code, turn_started=time.time() - 5000)
    with TestClient(app):  # Runs the startup code again.
        with socket(white, code) as ws:
            state = ws.receive_json()
    assert state["status"] == "playing" and state["seconds_left"]["w"] > 599
