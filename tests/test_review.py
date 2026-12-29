import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from test_admin import OURS
from test_api import database, match, player, socket  # noqa: F401
from test_watch import ask, answers, move, play

from backend import db, matches, review, watch
from backend.app import app
from backend.explore import LONGEST_LINE
from backend.game import START_FEN, Game
from backend.matches import snapshot


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(review, "SECONDS", 0.1)
    monkeypatch.setattr(watch, "ANALYSIS_SECONDS", 0.3)


def verdict(best, played, second=None, **others):
    return {"best": best, "played": played, "second": second, "luck": None,
            "sacrifice": False, "obvious": False, "forced": False, **others}  # fmt: skip


@pytest.mark.parametrize(
    ("judged", "expected"),
    [
        (verdict(0.60, 0.60, 0.58), "best"),
        (verdict(0.60, 0.56, 0.60), "good"),
        (verdict(0.60, 0.52, 0.60), "inaccuracy"),
        (verdict(0.60, 0.45, 0.60), "mistake"),
        (verdict(0.60, 0.30, 0.60), "blunder"),
        (verdict(0.60, 0.60, 0.40), "great"),
        (verdict(0.60, 0.60, 0.40, obvious=True), "best"),  # Anyone would take a free queen.
        (verdict(0.60, 0.60, 0.58, sacrifice=True), "brilliant"),
        (verdict(0.30, 0.30, 0.29, sacrifice=True), "best"),  # Still losing.
        (verdict(0.99, 0.99, 0.98, sacrifice=True), "best"),  # Winning anyway.
        (verdict(0.60, 0.30, 0.60, sacrifice=True), "blunder"),
        (verdict(0.60, 0.60, luck=-0.3), "best"),  # Bad luck is not a bad decision.
        (verdict(0.60, 0.45, luck=0.3), "mistake"),  # And good luck not a good one.
        (verdict(0.60, 0.60, forced=True), None),
        (verdict(1.0, 0.0, 1.0), "blunder"),
    ],
)
def test_ratings(judged, expected):
    assert review.rating(judged) == expected


@pytest.fixture
def finished(match):
    white, black, code = match
    with socket(white, code) as w, socket(black, code) as b:
        w.receive_json(), b.receive_json()
        play(w, {"type": "roll"})
        w.send_json(move("f2f3"))
        w.receive_json(), b.receive_json()
        b.send_json(move("e7e5"))
        b.receive_json(), w.receive_json()
        play(w, {"type": "resign"})
    return code


def explore(client, code, line, step=None, what="explore"):
    return client.post(f"/api/matches/{code}/{what}", json={"step": step, "line": line}, headers=OURS)


def test_review_is_worked_out_once_and_then_there_for_everyone(finished, player, monkeypatch):
    path = f"/api/matches/{finished}/review"
    guest = TestClient(app)
    assert guest.get(path).json() == {}
    assert guest.post(path, headers=OURS).status_code == 401
    fan = player("fan")
    assert fan.post(path).status_code == 403  # From another site.
    found = answers(fan.post(path, headers=OURS))
    assert [one["step"] for one in found] == [1, 2, 3]
    assert all(one["rating"] in dict(review.LIMITS) or one["rating"] in ("great", "brilliant") for one in found)
    assert found[0]["luck"] is not None and found[1]["luck"] is None

    monkeypatch.setattr(matches, "engine_answers", None)  # Not needed any more.
    assert answers(fan.post(path, headers=OURS)) == found
    assert guest.get(path).json() == {str(one.pop("step")): one for one in found}


def test_a_review_goes_on_where_it_was_left(finished, player):
    fan = player("fan")
    path = f"/api/matches/{finished}/review"
    found = answers(fan.post(path, headers=OURS))
    with db.connect() as connection:
        connection.execute("DELETE FROM verdicts WHERE number = 2")
        connection.execute("UPDATE verdicts SET version = version - 1 WHERE number = 3")  # Judged by an older engine.
    assert list(fan.get(path).json()) == ["1"]
    assert sorted(one["step"] for one in answers(fan.post(path, headers=OURS))) == [1, 2, 3]
    assert len(fan.get(path).json()) == len(found)


def test_a_review_starts_with_what_is_looked_at(finished, player):
    found = answers(player("fan").post(f"/api/matches/{finished}/review?first=3", headers=OURS))
    assert [one["step"] for one in found] == [3, 1, 2]


def test_a_review_does_not_cut_short_an_analysis(finished, player, monkeypatch):
    monkeypatch.setattr(watch.analyses, "free", asyncio.Semaphore(1))
    monkeypatch.setattr(watch, "SHARED_SECONDS", 0)
    monkeypatch.setattr(watch, "ANALYSIS_SECONDS", 2.5)
    fan = player("fan")
    with ThreadPoolExecutor() as pool:
        started = time.monotonic()
        analysis = pool.submit(ask, fan, finished, 0)
        time.sleep(0.5)
        reviewed = pool.submit(fan.post, f"/api/matches/{finished}/review", headers=OURS)
        assert analysis.result().status_code == 200 and time.monotonic() - started > 2.3
        assert len(answers(reviewed.result())) == 3


def test_trying_other_moves_leaves_the_match_alone(finished, player):
    fan = player("fan")
    before = fan.get(f"/api/matches/{finished}/replay").json()
    line = [{"type": "roll", "piece": "q"}, {"type": "place", "piece": "q", "square": "e2"}, move("d7d5")]
    seen = [explore(fan, finished, line[:count], step=0).json() for count in range(4)]
    assert seen[0]["fen"] == START_FEN and "action" not in seen[0] and "e2e4" in seen[0]["legal_moves"]
    assert [one["action"]["notation"] for one in seen[1:]] == ["🎲Q", "Q@e2", "d5"]
    assert [one["by"] for one in seen[1:]] == ["w", "w", "b"]
    assert seen[1]["pockets"]["w"]["q"] == 1 and seen[1]["points"]["w"] == 0 and "e2" in seen[1]["placeable"]
    assert seen[2]["pockets"]["w"]["q"] == 0 and seen[2]["last_move"] == ["e2"]
    assert seen[3]["turn"] == "w" and not seen[3]["end_reason"]
    assert len(answers(fan.post(f"/api/matches/{finished}/analysis", json={"step": 0, "line": line}, headers=OURS))[-1]["best"]) == 3
    assert explore(fan, finished, line, 0, "rate").json()["rating"]
    assert fan.get(f"/api/matches/{finished}/replay").json() == before


def test_a_branch_can_end_the_game(finished, player):
    fan = player("fan")
    line = [move("g2g4"), move("d8h4")]  # Fool's mate, except that pawns stand behind these pawns.
    found = explore(fan, finished, line, step=3).json()
    assert found["action"]["notation"] == "Qh4+" and found["check"] and not found["end_reason"]

    mate = Game(fen="7k/R7/8/8/8/8/8/1R2K3 w - - 0 1")
    with db.connect() as connection:
        connection.execute("DELETE FROM steps WHERE code = ?", (finished,))
        connection.execute("INSERT INTO steps (code, number, data) VALUES (?, 0, ?)", (finished, json.dumps(snapshot(mate))))
    found = explore(fan, finished, [move("b1b8")], step=0).json()
    assert (found["action"]["notation"], found["winner"], found["end_reason"]) == ("Rb8#", "w", "checkmate")
    assert found["legal_moves"] == []
    assert explore(fan, finished, [move("b1b8"), move("h8h7")], step=0).status_code == 409
    refused = fan.post(f"/api/matches/{finished}/analysis", json={"step": 0, "line": [move("b1b8")]}, headers=OURS)
    assert refused.status_code == 409


@pytest.mark.parametrize(
    ("line", "status"),
    [
        ([move("e2e5")], 409),
        ([move("")], 409),
        ([{"type": "roll"}], 409),  # Has to say what it brings.
        ([{"type": "roll", "piece": "k"}], 409),
        ([{"type": "buy", "piece": "q"}], 409),  # Too expensive.
        ([{"type": "place", "piece": "n", "square": "e2"}], 409),  # Not in the pocket.
        ([{"type": "place", "piece": "n", "square": "z9"}], 409),
        ([{"type": "resign"}], 422),
        ([move("e2e4")] * (LONGEST_LINE + 1), 422),
    ],
)
def test_branches_follow_the_rules(finished, player, line, status):
    fan = player("fan")
    for what in ("explore", "rate", "analysis"):
        assert explore(fan, finished, line, 0, what).status_code == status


def test_nothing_of_this_is_for_live_or_private_matches(match, player):
    white, _, code = match
    fan = player("fan")
    for client in (white, fan):
        assert client.get(f"/api/matches/{code}/review").status_code == 409
        assert client.post(f"/api/matches/{code}/review", headers=OURS).status_code == 409
        assert explore(client, code, []).status_code == explore(client, code, [], what="rate").status_code == 409
    with socket(white, code) as w:
        w.receive_json()
        play(w, move("e2e4"), {"type": "resign"})
    with db.connect() as connection:
        connection.execute("UPDATE matches SET assisted = 1 WHERE code = ?", (code,))
    assert explore(white, code, []).status_code == 200
    assert fan.get(f"/api/matches/{code}/review").status_code == 404
    assert explore(fan, code, []).status_code == 404
    assert explore(TestClient(app), code, []).status_code in (401, 404)
    assert ask(white, code, 0).status_code == 200
