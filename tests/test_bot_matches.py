import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from backend import db
from backend.app import app
from backend.game import Game


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("RANDOM_CHESS_DB", str(tmp_path / "test.db"))
    with TestClient(app) as client:
        client.post("/api/register", json={"username": "human", "password": "correct horse"})
        yield client


def start(client, level="easy", color="w"):
    response = client.post("/api/matches", json={"minutes": 5, "bot": level, "color": color})
    assert response.status_code == 201
    return response.json()["code"]


def set_game(code, game):
    with db.connect() as connection:
        connection.execute("UPDATE matches SET game = ? WHERE code = ?", (json.dumps(game.to_dict()), code))


def stored_game(code):
    with db.connect() as connection:
        return json.loads(connection.execute("SELECT game FROM matches WHERE code = ?", (code,)).fetchone()["game"])


@pytest.mark.parametrize("level", ["easy", "medium", "hard"])
def test_bot_answers_every_move(client, level):
    code = start(client, level)
    with client.websocket_connect(f"/api/matches/{code}/ws") as ws:
        state = ws.receive_json()
        assert state["status"] == "playing" and state["color"] == "w" and not state["rated"]
        assert state["black"] == {"username": f"{level.capitalize()} bot", "elo": None}
        for uci in ("a2a3", "h2h3"):
            ws.send_json({"type": "move", "uci": uci})
            assert ws.receive_json()["turn"] == "b"
            state = ws.receive_json()
            assert state["turn"] == "w" and state["last_move"] != [uci[:2], uci[2:]]
            assert state["seconds_left"]["b"] < 300


def test_bot_spends_its_points(client):
    code = start(client)
    game = Game(**{**stored_game(code), "points": {"w": 7, "b": 40}})
    set_game(code, game)
    with client.websocket_connect(f"/api/matches/{code}/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "move", "uci": "a2a3"})
        assert ws.receive_json()["turn"] == "b"
        # The next message is the end of the bot's turn: its spending is not announced.
        assert ws.receive_json()["turn"] == "w"
    saved = stored_game(code)
    black = Game.from_dict(saved).board.occupied_co[False].bit_count()
    pawns = len(Game.from_dict(saved).board.pieces(1, False))
    assert saved["points"]["b"] <= 41 - 14
    assert sum(saved["pockets"]["b"].values()) + (black - pawns - 2) >= 2


def test_bot_can_play_white(client):
    code = start(client, color="b")
    with client.websocket_connect(f"/api/matches/{code}/ws") as ws:
        state = ws.receive_json()
        assert state["color"] == "b" and state["black"]["username"] == "human"
        assert state["white"] == {"username": "Easy bot", "elo": None}
        for uci in (None, "a7a6", "h7h6"):  # The bot opens, then answers each move.
            if uci:
                ws.send_json({"type": "move", "uci": uci})
                assert ws.receive_json()["turn"] == "w"
                state = ws.receive_json()
            elif state["turn"] == "w":
                state = ws.receive_json()
            assert state["turn"] == "b" and state["legal_moves"]
        ws.send_json({"type": "resign"})
        assert ws.receive_json()["winner"] == "w"
    me = client.get("/api/me").json()
    assert (me["elo"], me["losses"], me["active_match"]) == (1200, 0, None)


def test_playing_black_needs_a_bot(client):
    assert client.post("/api/matches", json={"color": "b"}).status_code == 422


def test_bot_match_does_not_change_ratings(client):
    code = start(client)
    with client.websocket_connect(f"/api/matches/{code}/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "resign"})
        assert ws.receive_json()["winner"] == "b"
    me = client.get("/api/me").json()
    assert (me["elo"], me["losses"], me["active_match"]) == (1200, 0, None)


def test_resigning_while_the_bot_thinks(client):
    code = start(client, "hard")
    with client.websocket_connect(f"/api/matches/{code}/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "move", "uci": "e2e4"})
        ws.receive_json()
        ws.send_json({"type": "resign"})
        assert ws.receive_json()["status"] == "finished"
        assert ws.receive_json()["last_move"] == ["e2", "e4"]  # The bot's late answer is dropped.


def test_bot_continues_after_a_restart(client):
    code = start(client)
    game = Game(**{**stored_game(code), "clock": {"w": 300.0, "b": 300.0}})
    game.move("w", "e2e4")
    game.start_clock(0)
    set_game(code, game)
    with TestClient(app, cookies=dict(client.cookies)) as restarted:  # Runs the startup code again.
        with restarted.websocket_connect(f"/api/matches/{code}/ws") as ws:
            state = ws.receive_json()
            if state["turn"] == "b":
                state = ws.receive_json()
    assert state["turn"] == "w" and state["status"] == "playing"


def test_nobody_can_join_a_bot_match(client):
    code = start(client)
    other = TestClient(app)
    other.post("/api/register", json={"username": "other", "password": "correct horse"})
    assert other.post(f"/api/matches/{code}/join").status_code == 409
    assert client.post("/api/matches", json={"bot": "impossible"}).status_code == 422


@pytest.mark.parametrize("had_bots", [False, True])
def test_older_databases_are_upgraded_without_losing_matches(tmp_path, monkeypatch, had_bots):
    monkeypatch.setenv("RANDOM_CHESS_DB", str(tmp_path / "old.db"))
    connection = sqlite3.connect(tmp_path / "old.db")
    old_schema = db.SCHEMA.replace("white_id   INTEGER REFERENCES", "white_id   INTEGER NOT NULL REFERENCES")
    if not had_bots:
        old_schema = "".join(line for line in old_schema.splitlines(True) if "    bot " not in line)
    connection.executescript(old_schema)
    connection.execute("INSERT INTO users (username, password_hash) VALUES ('old', 'x')")
    game = json.dumps(Game().to_dict())
    connection.execute("INSERT INTO matches (code, white_id, game) VALUES ('OLDONE', 1, ?)", (game,))
    if had_bots:
        connection.execute("UPDATE matches SET bot = 'hard'")
    connection.commit()
    before = connection.execute("SELECT code, white_id, status, game, created_at FROM matches").fetchall()
    connection.close()

    db.init()
    db.init()
    with db.connect() as connection:
        rows = connection.execute("SELECT code, white_id, status, game, created_at FROM matches").fetchall()
        assert [tuple(row) for row in rows] == before
        assert connection.execute("SELECT bot FROM matches").fetchone()["bot"] == ("hard" if had_bots else None)
        connection.execute("INSERT INTO matches (code, black_id, game, bot) VALUES ('NEWONE', 1, '{}', 'easy')")
        names = {row["name"] for row in connection.execute("SELECT name FROM sqlite_master")}
        assert {"matches_white", "matches_black"} <= names and "old_matches" not in names
