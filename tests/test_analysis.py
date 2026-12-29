import json
import subprocess

import chess
import pytest

from backend import engine
from backend.engine import rules
from backend.game import START_FEN, Game

NOTHING = {"n": 0, "b": 0, "r": 0, "q": 0}


def answers(*args, **others):
    question = engine.question(*args, **others)
    done = subprocess.run([engine.ANALYSIS], input=question, stdout=subprocess.PIPE, text=True, check=True)
    return [json.loads(line) for line in done.stdout.splitlines()]


def verdict(fen, played, points=(0, 0), white=None, black=None, seconds=0.5):
    pockets = {"w": {**NOTHING, **(white or {})}, "b": {**NOTHING, **(black or {})}}
    return answers(fen, {"w": points[0], "b": points[1]}, pockets, [], seconds, 4, played=played)[-1]["verdict"]


def analyse(*args):
    """Only the final answer."""
    return answers(*args)[-1]


def judge(fen, points=(0, 0), white=None, black=None, positions=(), seconds=0.7, workers=4):
    pockets = {"w": {**NOTHING, **(white or {})}, "b": {**NOTHING, **(black or {})}}
    return analyse(fen, {"w": points[0], "b": points[1]}, pockets, list(positions), seconds, workers)


@pytest.mark.parametrize("workers", [1, 4])
@pytest.mark.parametrize(
    ("fen", "mate"),
    [
        ("4k3/8/4K3/8/8/8/8/R7 w - - 0 1", 1),
        ("7k/8/8/8/8/8/R7/1R2K3 w - - 0 1", 2),
        ("7k/R7/8/8/8/8/8/1R2K3 b - - 0 1", 1),  # Black to move, and mated by the next move.
        ("1r2k3/r7/8/8/8/8/8/7K b - - 0 1", -2),
    ],
)
def test_counts_the_moves_to_mate(fen, mate, workers):
    judged = judge(fen, workers=workers)
    assert (judged["mate"], judged["score"]) == (mate, None)
    assert judged["best"][0]["mate"] == mate and judged["spend"] is None


def test_whatever_the_defender_could_place_counts_against_a_mate():
    corridor = "7k/2p5/8/8/2P5/8/R7/1R2K3 w - - 0 1"
    assert judge(corridor, seconds=5)["mate"] == 3
    assert judge(corridor, black={"r": 1})["mate"] != 3  # Then it takes longer.
    assert judge(corridor, points=(0, 9))["mate"] is None  # 10 on the next turn: enough to buy a rook.
    assert judge(corridor, points=(0, 6))["mate"] != 3  # 7 on the next turn: a lucky roll might help.
    assert judge(corridor, points=(0, 5), seconds=5)["mate"] == 4  # 7 two turns later, for a roll that delays it.
    assert judge(corridor, points=(0, 4), seconds=5)["mate"] == 3  # Too late.


def test_mates_with_bought_and_placed_pieces():
    trapped = "k7/pp6/8/8/8/8/PP6/K7 w - - 0 1"
    assert judge(trapped)["mate"] is None
    # A rook put on an empty square of the own half reaches the back row next, unless Black finds an escape.
    placed = judge(trapped, points=(5, 0), white={"r": 1})
    assert placed["score"] is None or placed["score"] > 200


def test_scores_are_from_the_side_of_white():
    fen = "4k3/pppp4/8/8/8/8/PPPP4/3QK3 w - - 0 1"
    assert judge(fen)["score"] > 500
    assert judge(fen.replace(" w ", " b "))["score"] > 500
    assert judge(chess.Board(fen).mirror().fen())["score"] < -500


def test_what_either_player_holds_counts():
    even = judge(START_FEN)["score"]
    assert abs(even) < 150
    assert judge(START_FEN, black={"r": 1})["score"] < even - 200
    assert judge(START_FEN, white={"r": 1})["score"] > even + 200
    assert judge(START_FEN, points=(0, 20))["score"] < even - 100


def test_gives_the_best_three_in_order():
    judged = judge("4k3/8/8/3q4/4P3/8/3R4/4K3 w - - 0 1", seconds=3)
    # A mate has no score. It is worth more than any, and more the sooner it is.
    scores = [option["score"] if option["mate"] is None else 10_000 - option["mate"] for option in judged["best"]]
    assert len(scores) == 3 and scores == sorted(scores, reverse=True)
    assert judged["best"][0]["uci"] in ("e4d5", "d2d5") and judged["depth"] >= 2


def test_placements_name_their_price():
    judged = judge("4k3/pppppppp/8/8/8/8/8/4K3 w - - 0 1", points=(5, 0), white={"q": 1})
    best = judged["best"][0]
    assert (best["type"], best["piece"], best["fee"]) == ("place", "q", 5)  # There are no pawns to replace.


def test_going_back_to_an_earlier_position_is_a_draw():
    board = chess.Board("7k/8/8/8/8/8/3q4/K7 w - - 0 1")  # One legal move, in a lost position.
    after = board.copy()
    after.push_uci("a1b1")
    (only,) = judge(board.fen(), positions=[rules.position(after.fen())])["best"]
    assert (only["uci"], only["draws"], only["score"]) == ("a1b1", True, 0)
    (only,) = judge(board.fen())["best"]
    assert not only["draws"] and only["score"] is None or only["score"] < -500


def test_answers_even_without_time():
    judged = judge(START_FEN, points=(30, 30), white={"n": 2}, seconds=0)
    assert judged["best"] and judged["depth"] == 0


def test_suggestions_are_legal():
    game = Game(points={"w": 30, "b": 6}, pockets={"w": {**NOTHING, "n": 1}, "b": dict(NOTHING)})
    judged = analyse(game.fen, game.points, game.pockets, game.positions, 0.7, 4)
    for option in judged["best"]:
        copy = Game.from_dict(game.to_dict())
        if option["type"] == "move":
            copy.move("w", option["uci"])
        else:
            copy.place("w", option["piece"], option["square"])


def act(game, action):
    if action["type"] == "move":
        game.move(game.turn, action["uci"])
        return
    if action["buy"]:
        game.buy(game.turn, action["piece"])
    game.place(game.turn, action["piece"], action["square"])


@pytest.mark.parametrize(
    ("fen", "points", "kind"),
    [
        ("7k/8/6K1/8/8/8/P7/8 w - - 0 1", 10, "buy"),
        ("8/8/8/p1p5/P1P5/1k6/8/1K6 w - - 0 1", 7, "roll"),  # Moving the king loses the pawns.
    ],
)
def test_says_what_to_do_with_a_bought_or_rolled_piece(fen, points, kind):
    game = Game(fen=fen, points={"w": points, "b": 0})
    spend = analyse(game.fen, game.points, game.pockets, [], 1.5, 4)["spend"]
    assert spend["type"] == kind
    for piece, action in (spend["then"].items() if kind == "roll" else [(spend["piece"], spend["then"])]):
        copy = Game.from_dict(game.to_dict())
        copy.points["w"] -= {"roll": 7, "buy": 10}[kind]
        copy.pockets["w"][piece] += 1
        act(copy, action)
        assert copy.points["w"] >= 0


def test_later_answers_look_further():
    pawns = "4k3/pppp4/8/8/8/8/PPPP4/4K3 w - - 0 1"
    found = answers(pawns, {"w": 0, "b": 0}, {"w": NOTHING, "b": NOTHING}, [], 2, 4)
    depths = [answer["depth"] for answer in found]
    assert len(found) > 1 and depths == sorted(depths) and depths[-1] > depths[0]


def test_a_mate_that_takes_a_lucky_roll_is_not_certain():
    # Rolling a rook or queen here can lead to mate, which must not be taken for the final answer.
    fen = "ppp1kppp/pp4pp/2p5/2B4P/1P6/2qp1B2/8/PP1K1P1N b - - 2 28"
    judged = judge(fen, points=(1, 11), white={"r": 1}, black={"n": 2}, seconds=5)
    assert judged["mate"] == -2 and judged["spend"]["type"] == "buy"


def test_a_long_line_of_checks_does_not_hide_a_shorter_mate():
    # Black loses in 2 at best, but following checks finds a mate in 3 first.
    judged = judge("rn3R2/k7/8/1R6/3r4/R7/p7/4K3 b - - 12 59", (1, 3), white=None, black={"b": 2, "r": 1}, seconds=5)
    assert judged["mate"] == 2


# -- judging what was played --------------------------------------------------------------

BACK_RANK = "6k1/5ppp/8/8/8/8/8/R3K3 w - - 0 1"
SMOTHERED = "r6k/6pp/7N/8/8/1Q6/1q6/6K1 w - - 0 1"


def test_missing_a_mate_costs_what_is_left_after_it():
    found = verdict(BACK_RANK, "move a1a8")
    assert (found["best"], found["played"]) == (1, 1) and found["second"] < 0.9
    missed = verdict(BACK_RANK, "move a1a2")
    assert missed["best"] == missed["second"] == 1 and 0.4 < missed["played"] < 0.9


def test_chances_are_those_of_the_player_to_move():
    black_mates = "r3k3/8/8/8/8/8/5PPP/6K1 b - - 0 1"
    assert verdict(black_mates, "move a8a1")["played"] == 1
    answer = judge(black_mates)
    assert answer["chance"] == 0 and answer["best"][0]["notation"] == "Ra1#"  # But here they are White's.


def test_a_roll_is_judged_by_what_it_brings_on_average():
    found = {piece: verdict(START_FEN, f"roll {piece}", points=(7, 6)) for piece in "nbrq"}
    assert found["q"]["luck"] > 0 > found["n"]["luck"]
    assert max(one["played"] for one in found.values()) - min(one["played"] for one in found.values()) < 0.05
    odds = {piece: rules.ROLL_WEIGHTS[piece] / sum(rules.ROLL_WEIGHTS.values()) for piece in "nbrq"}
    assert sum(odds[piece] * found[piece]["luck"] for piece in "nbrq") == pytest.approx(0, abs=0.03)


def test_tells_sacrifices_from_blunders_and_trades():
    assert verdict(SMOTHERED, "move b3g8")["sacrifice"]  # Followed by a smothered mate.
    assert not verdict(SMOTHERED, "move b3b2")["sacrifice"]
    assert verdict(SMOTHERED, "move b3b2")["obvious"]  # A queen for nothing.
    trade = "3rk3/8/8/8/8/8/8/3RK3 w - - 0 1"
    assert not verdict(trade, "move d1d8")["sacrifice"]


def test_knows_when_there_was_no_choice():
    only = "k7/8/8/8/8/8/r7/7K w - - 0 1"
    assert Game(fen=only).legal_moves() == ["h1g1"]
    assert verdict(only, "move h1g1")["forced"]
    assert not verdict(BACK_RANK, "move a1a2")["forced"]


def test_judges_even_without_time():
    assert verdict(START_FEN, "move e2e4", points=(20, 20), white={"q": 1, "n": 1}, seconds=0)
    assert verdict(START_FEN, "place n e2", points=(20, 20), white={"q": 1, "n": 1}, seconds=0)


@pytest.mark.parametrize("played", ["move e2e5", "place n e2", "buy r", "roll n", "roll k", "nonsense"])
def test_refuses_to_judge_what_was_not_possible(played):
    question = engine.question(START_FEN, {"w": 0, "b": 0}, {"w": NOTHING, "b": NOTHING}, [], 0.1, 1, played=played)
    done = subprocess.run([engine.ANALYSIS], input=question, capture_output=True, text=True)
    assert done.returncode and not done.stdout and done.stderr
