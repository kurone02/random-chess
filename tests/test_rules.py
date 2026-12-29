"""The rules in `cpp/`, against python-chess.

For ordinary chess that library is an independent second opinion. What is special about
this game, such as points and placing, is in `test_game.py`.
"""

import random
from collections import Counter

import chess
import pytest

from backend.engine import rules

STARTS = [
    rules.START_FEN,
    "4k3/pppppppp/8/8/8/8/PPPPPPPP/4K3 w - - 0 1",  # Many pawns that can jump: en passant.
    "4k3/P1P3PP/8/8/8/8/p1p3pp/4K3 b - - 0 1",  # Promotions.
    "r1bqkbnr/8/8/8/8/8/8/R1BQKBNR w - - 0 1",  # Open lines: checks, double checks and pins.
    "4k3/8/8/2p5/3P4/8/8/4KB2 w - - 0 1",  # Almost nothing left: draws.
    "8/3p4/8/K3P2q/8/8/8/7k b - - 0 1",  # En passant would expose the king.
    "4k3/8/8/8/8/8/8/R3K2R w - - 140 90",  # Close to the 75-move rule.
]


def jumps_from_back_rank(move, board):
    """python-chess lets pawns move two squares from there. In this game they cannot."""
    return board.piece_type_at(move.from_square) == chess.PAWN and move.uci()[1] + move.uci()[3] in ("13", "86")


def expected_end(board, moves, positions):
    if not moves:
        return "checkmate" if board.is_check() else "stalemate"
    if board.is_insufficient_material():
        return "insufficient material"
    if positions.count(positions[-1]) >= 3:
        return "repetition"
    return "75-move rule" if board.halfmove_clock >= 150 else None


def check_notation(game, board, move, seen):
    """Has to be asked before the move is made, and compared after it."""
    written = game.notation("move", "", move.uci())
    assert written.rstrip("+#") == board.san(move).rstrip("+#")
    seen["disambiguation"] += len(written.rstrip("+#").replace("x", "")) > 3 and written[0] in "NBRQ"
    return written, "+" if board.gives_check(move) else ""


def play(seed, start, seen):
    """One random game on both sides. Counts in `seen` what came up, to know what was tested."""
    rng = random.Random(seed)
    board = chess.Board(start)
    pockets = {side: {piece: rng.randrange(3) for piece in "nbrq"} for side in "wb"}
    game = rules.Game(start, {"w": 0, "b": 0}, pockets)
    placing = rng.choice([0, 0.1, 0.4])  # Without placing, games get to bare kings and long shuffles.
    first = True
    while True:
        moves = sorted(move.uci() for move in board.legal_moves if not jumps_from_back_rank(move, board))
        assert (game.fen, game.check) == (board.fen(), board.is_check())
        assert game.positions[-1] == rules.position(game.fen) == " ".join(board.fen().split()[:4])
        assert [game.cannot_mate(side) for side in "wb"] == [board.has_insufficient_material(side == "w") for side in "wb"]
        if not first:
            end = expected_end(board, moves, game.positions)
            assert game.end_reason == end
            assert game.winner == (("b" if board.turn else "w") if end == "checkmate" else None)
        if game.end_reason:
            seen[game.end_reason] += 1
            return
        assert sorted(game.legal_moves()) == moves
        first = False

        side = "w" if board.turn else "b"
        owned = [piece for piece, count in game.pockets[side].items() if count]
        squares = game.placeable_squares()
        assert sorted(squares) == sorted(
            [] if board.is_check() else map(chess.square_name, board.pieces(chess.PAWN, board.turn))
        )
        if owned and squares and rng.random() < placing:
            piece, square = rng.choice(owned), rng.choice(squares)
            game.place(piece, square)
            board.set_piece_at(chess.parse_square(square), chess.Piece.from_symbol(piece.upper() if side == "w" else piece))
            board.push(chess.Move.null())
            # As a move, passing counts towards the 75-move rule. Placing neither counts nor starts it over.
            board.halfmove_clock -= 1
            seen["place"] += 1
        else:
            rare = [uci for uci in moves if board.is_en_passant(chess.Move.from_uci(uci))]
            move = chess.Move.from_uci(rng.choice(rare if rare and rng.random() < 0.5 else moves))
            seen["en passant"] += board.is_en_passant(move)
            seen["promotion"] += move.promotion is not None
            seen["move out of check"] += board.is_check()
            seen["move out of double check"] += len(board.checkers()) > 1
            written, ending = check_notation(game, board, move, seen)
            game.move(move.uci())
            assert written.lstrip("abcdefgh12345678xNBRQK=") == ("#" if game.end_reason == "checkmate" else ending)
            board.push(move)


def test_random_games_follow_the_rules_of_chess():
    seen = Counter()
    for seed in range(60 * len(STARTS)):
        play(seed, STARTS[seed % len(STARTS)], seen)
    for case in (
        "en passant", "promotion", "place", "disambiguation", "move out of check", "move out of double check",
        "checkmate", "stalemate", "insufficient material", "75-move rule",
    ):  # fmt: skip
        assert seen[case], f"never came up: {case}"


@pytest.mark.parametrize(
    ("action", "fen", "final"),
    [
        ("move", "4k3/8/8/8/4P3/8/8/4K3 b - - 0 1", True),
        ("move", "4k3/8/8/8/8/8/4K3/R7 b - - 3 1", False),
        ("place", "4k3/8/8/8/8/8/4K3/R7 b - - 3 1", True),
    ],
)
def test_after_what_no_earlier_position_can_return(action, fen, final):
    assert rules.is_final(action, fen) is final


@pytest.mark.parametrize(
    "fen",
    [
        "", "nonsense", "8/8/8/8/8/8/8/8 w - - 0 1", "4k3/8/8/8/8/8/8/8 w - - 0 1",
        "4k3/8/8/8/8/8/8/4K3", "4k3/8/8/8/8/8/8/4K3 x - - 0 1", "4k3/8/8/8/8/8/4K3 w - - 0 1",
        "4k3/9/8/8/8/8/8/4K3 w - - 0 1", "4k3/8/8/8/8/8/8/4K4 w - - 0 1", "P3k3/8/8/8/8/8/8/4K3 w - - 0 1",
        "4k3/4R3/8/8/8/8/8/4K3 w - - 0 1", "4k3/8/8/8/8/8/8/4K3 w - z9 0 1", "4k3/8/8/8/8/8/8/4K3 w - - x 1",
        "4k3/8/8/8/8/8/8/4K3 w - - 0 1 extra",
    ],
)  # fmt: skip
def test_impossible_positions_are_refused(fen):
    empty = {side: {} for side in "wb"}
    with pytest.raises(ValueError):
        rules.Game(fen, {"w": 0, "b": 0}, empty)
