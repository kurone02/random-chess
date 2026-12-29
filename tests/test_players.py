import json

import pytest
from test_api import database, match, player, socket  # noqa: F401

from backend import db
from backend.game import Game
from backend.players import HISTORY_PAGE


def add_bot_matches(name, level, results, color="w"):
    """Results such as "wdl", oldest first. Also adds an open and a cancelled match, which never count."""
    other = "b" if color == "w" else "w"
    with db.connect() as connection:
        user = connection.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()["id"]
        serial = connection.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
        for number, result in enumerate(results + "pc"):
            game = Game(winner={"w": color, "l": other}.get(result), end_reason="checkmate" if result in "wl" else "repetition")
            connection.execute(
                f"INSERT INTO matches (code, {'white_id' if color == 'w' else 'black_id'}, bot, game, status,"
                " finished_at) VALUES (?, ?, ?, ?, ?, ?)",
                (f"T{serial + number}", user, level, json.dumps(game.to_dict()),
                 {"p": "playing", "c": "cancelled"}.get(result, "finished"), f"2026-01-01 00:{number // 60:02}:{number % 60:02}"),
            )  # fmt: skip


def names(client, category):
    return [row["username"] for row in client.get(f"/api/leaderboard?category={category}").json()]


def test_bot_leaderboard_ranks_by_points_per_game(player):
    clients = {name: player(name) for name in ("steady", "strong", "lucky", "busy", "black")}
    add_bot_matches("steady", "hard", "wwddl")  # 3 of 5
    add_bot_matches("strong", "hard", "wwwwl")  # 4 of 5
    add_bot_matches("busy", "hard", "wwwwwwwwll")  # 8 of 10: the same score from more games.
    add_bot_matches("lucky", "hard", "w")  # Too few games to be ranked.
    add_bot_matches("black", "hard", "wllll", color="b")  # 1 of 5
    add_bot_matches("strong", "easy", "l")
    client = clients["steady"]
    assert names(client, "hard") == ["busy", "strong", "steady", "black", "lucky"]
    assert names(client, "easy") == ["strong"] and names(client, "medium") == [] and names(client, "rated") == []
    rows = {row["username"]: row for row in client.get("/api/leaderboard?category=hard").json()}
    assert rows["steady"] == {
        "username": "steady", "wins": 2, "draws": 2, "losses": 1, "games": 5, "points": 3, "score": 0.6, "ranked": True,
    }  # fmt: skip
    assert (rows["black"]["wins"], rows["black"]["losses"]) == (1, 4)
    assert not rows["lucky"]["ranked"]
    assert client.get("/api/leaderboard?category=other").status_code == 422


def test_profile_shows_rating_and_history(match):
    white, black, code = match
    with socket(white, code) as ws:
        ws.receive_json()
        ws.send_json({"type": "resign"})
        ws.receive_json()
    add_bot_matches("white", "medium", "wd")
    page = white.get("/api/players/WHITE").json()
    assert (page["username"], page["elo"], page["rank"], page["games"], page["losses"]) == ("white", 1184, 2, 1, 1)
    assert [(bot["bot"], bot["points"], bot["games"]) for bot in page["bots"]] == [("medium", 1.5, 2)]
    assert "password_hash" not in page and "is_admin" not in page

    found = white.get("/api/players/white/matches").json()
    assert not found["more"]
    latest, draw, win = found["matches"]
    assert latest.pop("played_at").endswith("Z")
    assert latest == {
        "code": code, "color": "w", "opponent": "black", "bot": None, "assisted": False, "result": "loss",
        "end_reason": "resignation", "rating_change": -16,
    }  # fmt: skip
    assert (draw["result"], draw["bot"], draw["opponent"], draw["rating_change"]) == ("draw", "medium", None, None)
    assert win["result"] == "win"
    theirs = black.get("/api/players/black/matches").json()["matches"]
    assert [(m["color"], m["opponent"], m["result"], m["rating_change"]) for m in theirs] == [("b", "white", "win", 16)]


def test_history_comes_in_pages(player):
    client = player("alice")
    add_bot_matches("alice", "easy", "w" * (HISTORY_PAGE + 3))
    first = client.get("/api/players/alice/matches").json()
    rest = client.get(f"/api/players/alice/matches?skip={HISTORY_PAGE}").json()
    assert (len(first["matches"]), first["more"], len(rest["matches"]), rest["more"]) == (HISTORY_PAGE, True, 3, False)
    assert len({m["code"] for m in first["matches"] + rest["matches"]}) == HISTORY_PAGE + 3


@pytest.mark.parametrize("path", ["", "/matches"])
def test_unknown_and_new_players(player, path):
    client = player("fresh")
    assert client.get(f"/api/players/nobody{path}").status_code == 404
    page = client.get(f"/api/players/fresh{path}").json()
    assert page == {"matches": [], "more": False} if path else (page["rank"], page["elo"], page["bots"]) == (None, 1200, [])
