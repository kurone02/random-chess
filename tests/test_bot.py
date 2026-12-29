import json
import random
import subprocess
import time

import pytest

from backend import engine
from backend.game import Game

LEVELS = ["easy", "medium", "hard", "impossible"]
SEARCHING = LEVELS[1:]


def choose_action(fen, pocket, positions, level, seconds, seed, points):
    question = engine.bot_question(fen, pocket, positions, level, seconds, seed, points)
    return json.loads(subprocess.run([engine.BOT], input=question, stdout=subprocess.PIPE, text=True, check=True).stdout)


def think(fen, level="hard", seconds=0.5, positions=(), seed=1, points=0, **pocket):
    pocket = {"n": 0, "b": 0, "r": 0, "q": 0, **pocket}
    return choose_action(fen, pocket, list(positions), level, seconds, seed, points)


@pytest.mark.parametrize("level", SEARCHING)
def test_takes_a_free_queen(level):
    assert think("4k3/8/8/3q4/4P3/8/PP6/4K3 w - - 0 1", level) == {"type": "move", "uci": "e4d5"}


@pytest.mark.parametrize("level", SEARCHING)
def test_does_not_take_a_protected_pawn_with_the_queen(level):
    action = think("4k3/2p5/3p4/8/8/8/8/3QK3 w - - 0 1", level)
    assert action != {"type": "move", "uci": "d1d6"}


@pytest.mark.parametrize("level", SEARCHING)
def test_mates_with_a_move(level):
    assert think("6k1/5ppp/8/8/8/8/8/R3K3 w - - 0 1", level) == {"type": "move", "uci": "a1a8"}


@pytest.mark.parametrize("level", SEARCHING)
def test_mates_by_placing_a_piece(level):
    action = think("7k/5K2/8/8/8/7P/P7/8 w - - 0 1", level, r=1)
    assert action == {"type": "place", "piece": "r", "square": "h3"}


def test_buys_the_piece_that_mates():
    fen = "7k/5K2/8/8/8/7P/P7/8 w - - 0 1"
    assert think(fen, points=10) == {"type": "buy", "piece": "r"}


def test_mates_on_an_empty_square_when_it_can_pay():
    fen = "p1pk1pp1/ppp3pp/4Q2p/1P5P/1P4p1/PPp2P1P/2P1PP2/4K1P1 w - - 0 20"
    mates = ("d1", "d3", "d4")
    action = think(fen, points=5, r=1)
    assert action["type"] == "place" and action["square"] in mates
    assert think(fen, points=4, r=1).get("square") not in mates


def test_prefers_mate_now_to_a_slower_mate_with_a_cheaper_piece():
    fen = "2Q2p2/p3p1pp/1p1p4/p2k1p2/6pP/1PP2PP1/P1K1PPP1/P7 w - - 1 32"
    game = Game(fen=fen, points={"w": 5, "b": 0}, pockets={"w": {"n": 1, "b": 1, "r": 1, "q": 1}, "b": {}})
    action = think(fen, points=5, n=1, b=1, r=1, q=1)
    game.place("w", action["piece"], action["square"])
    assert game.end_reason == "checkmate"


def test_plays_black_too():
    assert think("r3k3/8/8/8/8/8/5PPP/6K1 b - - 0 1") == {"type": "move", "uci": "a8a1"}


def test_does_not_place_a_queen_where_a_pawn_takes_it():
    action = think("4k3/8/8/2p5/3P4/8/P7/4K3 w - - 0 1", q=1)
    assert action != {"type": "place", "piece": "q", "square": "d4"}


def test_avoids_stalemate_and_repetition_when_winning():
    assert think("7k/8/5K2/8/8/8/8/6Q1 w - - 0 1")["uci"] == "g1g7"
    winning = Game(fen="4k3/8/8/8/8/8/8/R3K3 w - - 0 1")
    best = think(winning.fen)
    winning.move("w", best["uci"])
    assert think("4k3/8/8/8/8/8/8/R3K3 w - - 0 1", positions=[winning.positions[-1]]) != best


@pytest.mark.parametrize("level", LEVELS)
def test_every_action_is_legal_until_the_game_ends(level):
    rng = random.Random(3)
    game = Game(points={"w": 30, "b": 30})
    for _ in range(150):
        if game.is_over:
            break
        color = game.turn
        action = choose_action(
            game.fen, game.pockets[color], game.positions, level, 0.03, rng.getrandbits(32), game.points[color]
        )
        if action["type"] == "move":
            game.move(color, action["uci"])
        elif action["type"] == "roll":
            game.roll(color)
        elif action["type"] == "buy":
            game.buy(color, action["piece"])
        else:
            game.place(color, action["piece"], action["square"])


def test_keeps_to_its_time_limit():
    fen = "2n1k1pp/pp1q1ppp/3p4/2p1p3/3PP3/2N2B2/PPP2PPP/P1R1K1PP w - - 0 1"
    start = time.monotonic()
    think(fen, seconds=0.3, q=1, r=1, n=2, points=30)
    assert time.monotonic() - start < 0.6


def test_can_mate_a_lone_king():
    game = Game(fen="8/8/8/4k3/8/8/8/R3K2R w - - 0 1")
    for _ in range(80):
        if game.is_over:
            break
        action = choose_action(game.fen, game.pockets[game.turn], game.positions, "hard", 0.05, 1, 0)
        game.move(game.turn, action["uci"])
    assert (game.winner, game.end_reason) == ("w", "checkmate")
    assert game.turn == "b"


def test_the_same_seed_gives_the_same_choice():
    for level in LEVELS[:3]:
        for seed in range(5):
            assert think(Game().fen, level, seed=seed) == think(Game().fen, level, seed=seed)
    assert len({think(Game().fen, "easy", seed=seed)["uci"] for seed in range(20)}) > 3
