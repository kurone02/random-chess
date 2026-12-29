import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from test_admin import OURS, admin  # noqa: F401
from test_api import database, match, player, socket  # noqa: F401
from test_bot_matches import set_game, start, stored_game

from backend import db, matches, watch
from backend.app import app
from backend.explore import Spot, game_at
from backend.game import START_FEN, Game
from backend.matches import snapshot

SECRETS = ("points", "pocket", "pockets", "both", "legal_moves", "placeable", "empty_squares")


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(watch, "ANALYSIS_SECONDS", 0.3)


@pytest.fixture
def analyst(player):
    client = player("expert")
    client.headers.update(OURS)
    with db.connect() as connection:
        connection.execute("UPDATE users SET is_analyst = 1 WHERE username = 'expert'")
    return client


def ask(client, code, step=None, headers=OURS):
    return client.post(f"/api/matches/{code}/analysis", json={"step": step}, headers=headers)


def answers(response):
    return [json.loads(line) for line in response.text.splitlines()]


def play(ws, *actions):
    for action in actions:
        ws.send_json(action)
        state = ws.receive_json()
        while state["type"] != "state":
            state = ws.receive_json()
    return state


def watched(ws):
    """The next message to a spectator. These are sent in the background, and the test client
    cannot be woken by another client's event loop, so let the message arrive first."""
    time.sleep(0.3)
    return ws.receive_json()


def move(uci):
    return {"type": "move", "uci": uci}


def test_spectators_follow_live_without_the_secrets(match, player):
    white, black, code = match
    fan = player("fan")
    assert [(m["code"], m["is_player"]) for m in fan.get("/api/live").json()] == [(code, False)]
    assert white.get("/api/live").json()[0]["is_player"]
    with socket(white, code) as w, socket(fan, code) as f:
        w.receive_json()
        seen = f.receive_json()
        assert seen["fen"] == START_FEN and "color" not in seen
        play(w, {"type": "roll"})  # Must not be noticed, not even as an update without news.
        play(w, move("e2e4"))
        seen = watched(f)
        assert seen["last_move"] == ["e2", "e4"] and seen["seconds_left"]["w"] <= 600
        assert not [key for key in SECRETS if key in seen]
        f.send_json(move("e7e5"))
        assert f.receive_json() == {"type": "error", "message": "You are only watching."}
        w.send_json({"type": "resign"})
        assert watched(f)["end_reason"] == "resignation"
    assert fan.get("/api/live").json() == []


def test_analysts_see_everything_as_it_happens(match, analyst):
    white, _, code = match
    with socket(white, code) as w, socket(analyst, code) as a:
        w.receive_json()
        assert a.receive_json()["both"]["points"] == {"w": 7, "b": 6}
        play(w, {"type": "roll"})
        both = watched(a)["both"]
        assert both["points"]["w"] == 0 and sum(both["pockets"]["w"].values()) == 1
    judged = answers(ask(analyst, code))[-1]
    assert len(judged["best"]) == 3 and "mate" in judged
    with db.connect() as connection:
        assert not connection.execute("SELECT assisted FROM matches").fetchone()[0]


def test_strangers_cannot_watch(match):
    code = match[2]
    stranger = TestClient(app)
    assert stranger.get("/api/live").status_code == 401
    with socket(stranger, code) as ws, pytest.raises(WebSocketDisconnect):
        ws.receive_json()


def test_a_live_match_is_only_analyzed_by_analysts_who_do_not_play_it(match, player, analyst):
    white, black, code = match
    assert ask(player("fan"), code).status_code == 403
    assert ask(TestClient(app), code).status_code == 401
    assert ask(analyst, code, headers={"origin": "https://other.example"}).status_code == 403
    with db.connect() as connection:
        connection.execute("UPDATE users SET is_analyst = 1 WHERE username = 'white'")
    assert "your own match" in ask(white, code).json()["detail"]
    assert ask(analyst, code).status_code == 200
    assert white.get(f"/api/matches/{code}/replay").status_code == 409


@pytest.mark.parametrize("color", ["w", "b"])
def test_analyzing_your_own_bot_match_makes_it_private(analyst, player, color):
    code = start(analyst, color=color)
    set_game(code, Game(**{**stored_game(code), "fen": START_FEN.replace(" w ", f" {color} "), "positions": []}))
    fan = player("fan")
    with socket(fan, code) as f:
        f.receive_json()
        assert ask(analyst, code).status_code == 200
        with pytest.raises(WebSocketDisconnect):
            f.receive_json()
    assert fan.get("/api/live").json() == []
    assert fan.get(f"/api/matches/{code}").status_code == 404
    with socket(fan, code) as f, pytest.raises(WebSocketDisconnect):
        f.receive_json()
    with socket(analyst, code) as ws:
        ws.receive_json()
        assert play(ws, {"type": "resign"})["status"] == "finished"
    for other in (fan, TestClient(app)):
        assert other.get(f"/api/matches/{code}/replay").status_code == 404
        assert other.get("/api/players/expert/matches").json() == {"matches": [], "more": False}
    assert ask(fan, code).status_code == 404
    assert analyst.get(f"/api/matches/{code}/replay").status_code == 200
    assert analyst.get("/api/players/expert/matches").json()["matches"][0]["assisted"]
    assert fan.get("/api/leaderboard?category=easy").json() == []
    assert fan.get("/api/players/expert").json()["bots"] == []


def test_replay_shows_every_action_and_anyone_can_analyze_it(match, player):
    white, black, code = match
    with socket(white, code) as w, socket(black, code) as b:
        w.receive_json(), b.receive_json()
        play(w, {"type": "roll"})
        w.send_json(move("e2e4"))
        w.receive_json(), b.receive_json()
        b.send_json({**move("e7e5"), "extra": "x" * 1000})
        b.receive_json(), w.receive_json()
        play(w, {"type": "resign"})
    replay = TestClient(app).get(f"/api/matches/{code}/replay").json()  # Like the match history, it is public.
    assert (replay["winner"], replay["end_reason"], replay["white"]["username"]) == ("b", "resignation", "white")
    steps = replay["steps"]
    assert [step.get("action", {}).get("type") for step in steps] == [None, "roll", "move", "move"]
    assert steps[0]["fen"] == START_FEN and steps[0]["points"] == {"w": 7, "b": 6}
    assert steps[1]["action"]["notation"] == "🎲" + steps[1]["action"]["piece"].upper()
    assert steps[1]["by"] == "w" and steps[1]["pockets"]["w"][steps[1]["action"]["piece"]] == 1
    assert steps[3]["action"] == {**move("e7e5"), "notation": "e5"} and steps[3]["last_move"] == ["e7", "e5"]

    fan = player("fan")
    for step in (0, 1, 3, None):
        assert len(answers(ask(fan, code, step))[-1]["best"]) == 3
    assert ask(fan, code, 4).status_code == 404
    assert ask(fan, code, -1).status_code == 422
    assert ask(TestClient(app), code, 0).status_code == 401


def test_matches_from_before_replays_show_how_they_ended(player):
    client = player("alice")
    mate = "R3k3/8/4K3/8/8/8/8/8 b - - 0 1"
    game = Game(fen=mate, winner="w", end_reason="checkmate")
    with db.connect() as connection:
        connection.execute(
            "INSERT INTO matches (code, white_id, bot, game, status) VALUES ('OLDONE', 1, 'easy', ?, 'finished')",
            (json.dumps(game.to_dict()),),
        )
    steps = client.get("/api/matches/oldone/replay").json()["steps"]
    assert [step["fen"] for step in steps] == [mate] and steps[0]["check"]
    assert ask(client, "OLDONE", 0).status_code == 409


def test_repetitions_are_judged_with_what_came_before():
    game = Game(fen="3qk3/8/8/8/8/8/8/3QK3 w - - 0 1")
    steps = [snapshot(game)]
    for uci in ("d1c1", "d8c8", "c1d1"):
        game.move(game.turn, uci)
        steps.append({**snapshot(game), "action": move(uci)})
    assert game_at(steps, Spot(step=3)).positions == game.positions


def test_asking_again_drops_the_previous_question(match, monkeypatch):
    white, _, code = match
    with socket(white, code) as w:
        w.receive_json()
        play(w, move("e2e4"), {"type": "resign"})
    engine_answers = matches.engine_answers

    async def slow_answers(*args):
        await asyncio.sleep(1.5)
        async for answer in engine_answers(*args):
            yield answer

    monkeypatch.setattr(matches, "engine_answers", slow_answers)  # So that the first is not answered yet.
    monkeypatch.setattr(watch, "ANALYSIS_SECONDS", 0.3)
    with ThreadPoolExecutor() as pool:
        first = pool.submit(ask, white, code, 0)
        time.sleep(0.7)
        assert ask(white, code, 1).status_code == 200
        assert first.result(timeout=2).status_code == 409
    assert not watch.analyses.running


@pytest.fixture
def finished(match):
    white, _, code = match
    with socket(white, code) as w:
        w.receive_json()
        play(w, move("e2e4"), {"type": "resign"})
    return code


def test_answers_get_better_while_thinking(finished, player, monkeypatch):
    monkeypatch.setattr(watch, "ANALYSIS_SECONDS", 4)
    found = answers(ask(player("fan"), finished, 0))
    depths = [answer["depth"] for answer in found]
    assert len(found) > 1 and depths == sorted(depths) and depths[-1] > depths[0]


def test_nobody_waits_long_for_others(finished, player, monkeypatch):
    monkeypatch.setattr(watch, "ANALYSIS_SECONDS", 20)
    monkeypatch.setattr(watch, "SHARED_SECONDS", 0.5)
    monkeypatch.setattr(watch.analyses, "free", asyncio.Semaphore(1))
    fans = [player("fan"), player("other")]
    started = time.monotonic()
    with ThreadPoolExecutor() as pool:
        first = pool.submit(ask, fans[0], finished, 0)
        time.sleep(0.5)
        monkeypatch.setattr(watch, "ANALYSIS_SECONDS", 0.3)
        assert answers(ask(fans[1], finished, 1))
        assert answers(first.result())
    assert time.monotonic() - started < 10
    assert not watch.analyses.running and not watch.analyses.waiting


def test_admins_appoint_analysts(admin, player, match):
    code = match[2]
    fan = player("fan")
    with socket(fan, code) as f:
        f.receive_json()
        assert admin.post("/api/admin/users/fan/make-analyst").status_code == 204
        with pytest.raises(WebSocketDisconnect):  # Connects again with the new view.
            f.receive_json()
    assert fan.get("/api/me").json()["is_analyst"] and not fan.get("/api/me").json()["is_admin"]
    with socket(fan, code) as f:
        assert "both" in f.receive_json()
    assert ask(admin, code).status_code == 403  # Being an administrator is not enough...
    assert admin.post("/api/admin/users/boss/make-analyst").status_code == 204  # ...but they may appoint themselves.
    assert ask(admin, code).status_code == 200
    assert admin.post("/api/admin/users/fan/remove-analyst").status_code == 204
    assert ask(fan, code).status_code == 403
    assert admin.post("/api/admin/users/nobody/make-analyst").status_code == 404
    assert fan.post("/api/admin/users/fan/make-analyst", headers=OURS).status_code == 403


def test_blocking_ends_watching(admin, player, match):
    fan = player("fan")
    with socket(fan, match[2]) as f:
        f.receive_json()
        assert admin.post("/api/admin/users/fan/block").status_code == 204
        with pytest.raises(WebSocketDisconnect):
            f.receive_json()
