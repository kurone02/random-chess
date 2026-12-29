import random
import time

import chess
import pytest

from backend.bot import LEVELS, _options, _Search, choose_action
from backend.game import Game
from backend.spending import MOST_IN_HAND, ODDS, best_spending, hand_worth, points_worth, without

SEARCHING = ["medium", "hard"]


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
    action = think("P5k1/5ppp/8/8/8/8/P7/4K3 w - - 0 1", level, r=1)
    assert action == {"type": "place", "piece": "r", "square": "a8"}


def test_buys_the_piece_that_mates():
    fen = "P5k1/5ppp/8/8/8/8/P7/4K3 w - - 0 1"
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


def test_savings_do_not_change_how_a_quiet_move_compares_with_a_draw():
    board = chess.Board()
    for hand, points in (((), 0), (("n", "r"), 6), (("q",), 30)):
        options = _options(board, hand, points, [], _Search(0))
        assert {option.gain for option in options if option.action["type"] == "move"} == {0}


def test_more_points_are_never_worth_less():
    for held in range(5):
        worth = [points_worth(points, held) for points in range(70)]
        assert worth == sorted(worth)


def test_spending_matches_trying_every_order():
    def value(board, points, hand):
        """The same question as best_spending, answered the slow and obvious way."""
        results = [board["move", ""] + points_worth(points, len(hand)) + hand_worth(hand)]
        for piece in hand:
            rest = hand_worth(without(hand, piece))
            results.append(board["pawn", piece] + points_worth(points, len(hand) - 1) + rest)
            if points >= 5:
                results.append(board["empty", piece] + points_worth(points - 5, len(hand) - 1) + rest)
        return max(results + [spent for spent, _ in spend(board, points, hand)])

    def spend(board, points, hand):
        def get(piece, price):
            return value(board, points - price, tuple(sorted((*hand, piece))))

        options = [(get(piece, price), piece) for piece, price in (("r", 10), ("q", 20)) if points >= price]
        if points >= 7:
            options.append((sum(chance * get(piece, 7) for piece, chance in ODDS.items()), "roll"))
        return options

    rng = random.Random(4)
    chosen = set()
    for _ in range(150):
        board = {(kind, piece): rng.randint(-300, 600) for kind in ("pawn", "empty") for piece in "nbrq"}
        board["move", ""] = rng.randint(-300, 300)
        board["pawn", "q"] = rng.randint(0, 2000)
        points, hand = rng.randint(0, 24), tuple(sorted(rng.choices("nbrq", k=rng.randint(0, 2))))
        action = best_spending(board, points, hand)
        name = action and action.get("piece", "roll")
        options = {name: spent for spent, name in spend(board, points, hand)}
        assert options.get(name, -1e9 if name else value(board, points, hand)) == pytest.approx(
            value(board, points, hand)
        )
        chosen.add(name)
    assert chosen == {None, "roll", "r", "q"}
    assert best_spending(board, 60, ("n",) * MOST_IN_HAND) is None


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
            game.fen, game.pockets[color], game.positions, level, 0.03, rng.random(), game.points[color]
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
        action = choose_action(game.fen, game.pockets[game.turn], game.positions, "hard", 0.05, 1)
        game.move(game.turn, action["uci"])
    assert (game.winner, game.end_reason) == ("w", "checkmate")
    assert game.board.turn == chess.BLACK
