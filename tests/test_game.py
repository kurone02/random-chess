import random

import chess
import pytest

from backend.engine import rules
from backend.game import BUY_PRICES, EMPTY_SQUARE_FEE, ROLL_PRICE, Game, IllegalAction


def board(game):
    return chess.Board(game.fen)


def pocket(**pieces):
    return {"n": 0, "b": 0, "r": 0, "q": 0, **pieces}


def test_start_position_has_a_king_a_queen_and_fourteen_pawns_each():
    game = Game()
    for color in chess.COLORS:
        assert len(board(game).pieces(chess.PAWN, color)) == 14
        assert len(board(game).pieces(chess.KING, color)) == 1
        assert len(board(game).pieces(chess.QUEEN, color)) == 1
    assert board(game).piece_at(chess.D1).symbol() == "Q" and board(game).piece_at(chess.D8).symbol() == "q"
    assert game.points == {"w": 7, "b": 6}
    assert (game.turn, game.move_number, game.check, game.is_over) == ("w", 1, False, False)


def test_each_player_gains_a_point_when_their_turn_starts():
    game = Game()
    game.move("w", "e2e4")
    assert game.points == {"w": 7, "b": 7}
    game.move("b", "e7e5")
    assert game.points == {"w": 8, "b": 7}


@pytest.mark.parametrize("piece, value", rules.CAPTURE_POINTS.items())
def test_capturing_scores_the_piece_value(piece, value):
    game = Game(fen=f"4k3/8/8/3{piece}4/4P3/8/8/4K3 w - - 0 1")
    game.move("w", "e4d5")
    assert game.points["w"] == 7 + value


def test_en_passant_is_played_and_scores_a_pawn():
    game = Game(fen="4k3/3p4/8/4P3/8/8/8/4K3 b - - 0 1")
    game.move("b", "d7d5")
    before = game.points["w"]
    game.move("w", "e5d6")
    assert game.points["w"] == before + 1
    assert board(game).piece_at(chess.D5) is None


def test_promotion():
    game = Game(fen="8/P3k3/8/8/8/8/8/4K3 w - - 0 1")
    with pytest.raises(IllegalAction):
        game.move("w", "a7a8")
    game.move("w", "a7a8n")
    assert board(game).piece_at(chess.A8).symbol() == "N"


def test_illegal_moves_change_nothing():
    game = Game(fen="4k3/8/8/3p4/8/8/8/4K2R w - - 0 1")
    before = game.to_dict()
    for uci in ("h1d5", "e1e3", "nonsense", "", "e1é2", "\ud800"):
        with pytest.raises(IllegalAction):
            game.move("w", uci)
    assert game.to_dict() == before


def test_only_second_rank_pawns_move_two_squares():
    game = Game(fen="4k3/8/8/8/8/8/1P6/P3K3 w - - 0 1")
    moves = set(game.legal_moves())
    assert {"a1a2", "b2b3", "b2b4"} <= moves
    assert "a1a3" not in moves


def test_back_rank_jump_does_not_rescue_a_mated_king():
    # Only b1-b3, which our rules forbid, could block the check on the third rank.
    game = Game(fen="3r2k1/8/8/8/7r/K7/7r/1P6 b - - 0 1")
    game.move("b", "d8d3")
    assert not board(game).is_checkmate()
    assert (game.winner, game.end_reason) == ("b", "checkmate")


def test_roll_costs_points_and_keeps_the_turn():
    game = Game()
    piece = game.roll("w")
    assert game.points["w"] == 7 - ROLL_PRICE
    assert game.pockets["w"][piece] == 1
    assert game.turn == "w"
    with pytest.raises(IllegalAction):
        game.roll("w")


def test_roll_odds():
    assert rules.ROLL_WEIGHTS == {"n": 40.5, "b": 40.5, "r": 18, "q": 1}
    rolls = 20_000
    game = Game(points={"w": rolls * ROLL_PRICE, "b": 0})
    for _ in range(rolls):
        game.roll("w")
    share = {piece: 100 * count / rolls for piece, count in game.pockets["w"].items()}
    # Six standard deviations: wrong odds fail, bad luck practically never does.
    for piece, percent in rules.ROLL_WEIGHTS.items():
        assert abs(share[piece] - percent) < 6 * (percent * (100 - percent) / rolls) ** 0.5


@pytest.mark.parametrize("piece, price", [("r", 10), ("q", 20)])
def test_buying_costs_points_and_keeps_the_turn(piece, price):
    game = Game(points={"w": 2 * price - 1, "b": 6})
    game.buy("w", piece)
    assert game.points == {"w": price - 1, "b": 6}
    assert game.pockets == {"w": pocket(**{piece: 1}), "b": pocket()}
    assert game.turn == "w"
    with pytest.raises(IllegalAction):
        game.buy("w", piece)
    assert game.points["w"] == price - 1


@pytest.mark.parametrize("piece", ["n", "b", "p", "k", "", "None"])
def test_only_rooks_and_queens_are_for_sale(piece):
    game = Game(points={"w": 99, "b": 6})
    with pytest.raises(IllegalAction):
        game.buy("w", piece)
    assert game.points["w"] == 99


def test_cannot_act_out_of_turn():
    game = Game(points={"w": 50, "b": 50}, pockets={"w": pocket(), "b": pocket(q=1)})
    for action in (
        lambda: game.move("b", "e7e5"),
        lambda: game.roll("b"),
        lambda: game.buy("b", "q"),
        lambda: game.place("b", "q", "a7"),
    ):
        with pytest.raises(IllegalAction):
            action()


def test_place_replaces_a_pawn_and_ends_the_turn():
    game = Game(pockets={"w": pocket(q=1), "b": pocket()})
    game.place("w", "q", "c1")
    assert board(game).piece_at(chess.C1).symbol() == "Q"
    assert game.pockets["w"]["q"] == 0
    assert game.turn == "b"
    assert game.points["b"] == 7


@pytest.mark.parametrize("square", ["d1", "e1", "e5", "a7", "z9"])
def test_place_needs_an_own_pawn_or_an_empty_square_in_the_own_half(square):
    game = Game(points={"w": 50, "b": 6}, pockets={"w": pocket(q=1), "b": pocket()})
    with pytest.raises(IllegalAction):
        game.place("w", "q", square)
    assert game.pockets["w"]["q"] == 1 and game.points["w"] == 50


def test_placing_on_a_pawn_is_free():
    game = Game(points={"w": 9, "b": 6}, pockets={"w": pocket(r=1), "b": pocket()})
    game.place("w", "r", "a2")
    assert game.points == {"w": 9, "b": 7}


@pytest.mark.parametrize("color, square, too_far", [("w", "e4", "e5"), ("b", "e5", "e4")])
def test_placing_on_an_empty_square_costs_points_and_keeps_the_pawn(color, square, too_far):
    game = Game(points={"w": 5, "b": 5}, pockets={"w": pocket(n=1), "b": pocket(n=1)})
    if color == "b":
        game.move("w", "a2a3")
        game.points["b"] = 5
    assert square in game.empty_squares() and too_far not in game.empty_squares()
    game.place(color, "n", square)
    piece = board(game).piece_at(chess.parse_square(square))
    assert (piece.piece_type, piece.color) == (chess.KNIGHT, color == "w")
    assert len(board(game).pieces(chess.PAWN, color == "w")) == 14
    assert game.points[color] == 0 and game.pockets[color]["n"] == 0
    assert game.turn != color and game.last_move == [square]


def test_an_empty_square_needs_enough_points():
    game = Game(points={"w": EMPTY_SQUARE_FEE - 1, "b": 6}, pockets={"w": pocket(n=1), "b": pocket()})
    assert game.empty_squares() == []
    with pytest.raises(IllegalAction):
        game.place("w", "n", "e4")
    assert game.points["w"] == EMPTY_SQUARE_FEE - 1 and game.pockets["w"]["n"] == 1


def test_place_needs_the_piece_in_the_pocket():
    with pytest.raises(IllegalAction):
        Game().place("w", "q", "a2")


def test_cannot_place_while_in_check():
    fen = "4r1k1/8/8/8/8/8/P7/4K3 w - - 0 1"
    game = Game(fen=fen, points={"w": 20, "b": 6}, pockets={"w": pocket(q=1), "b": pocket()})
    assert game.placeable_squares() == [] and game.empty_squares() == []
    for square in ("a2", "e2"):  # Not even to block the check.
        with pytest.raises(IllegalAction):
            game.place("w", "q", square)
    assert game.points["w"] == 20


def test_checkmate():
    game = Game(fen="6k1/5ppp/8/8/8/8/8/R3K3 w - - 0 1")
    game.move("w", "a1a8")
    assert (game.winner, game.end_reason) == ("w", "checkmate")
    with pytest.raises(IllegalAction):
        game.move("b", "g8h8")


def test_placing_a_piece_can_be_checkmate():
    game = Game(fen="7k/5K2/8/8/8/7P/8/8 w - - 0 1", pockets={"w": pocket(r=1), "b": pocket()})
    game.place("w", "r", "h3")
    assert (game.winner, game.end_reason) == ("w", "checkmate")


def test_stalemate():
    game = Game(fen="7k/8/5KQ1/8/8/8/8/8 w - - 0 1")
    game.move("w", "g6f7")
    assert (game.winner, game.end_reason) == (None, "stalemate")


def test_insufficient_material():
    game = Game(fen="4k3/8/8/8/8/8/3p4/4K3 w - - 0 1")
    game.move("w", "e1d2")
    assert (game.winner, game.end_reason) == (None, "insufficient material")


def test_threefold_repetition_survives_saving_and_loading():
    game = Game(fen="4k3/8/8/8/8/8/8/R3K3 w - - 0 1")
    for color, uci in [("w", "a1a2"), ("b", "e8e7"), ("w", "a2a1"), ("b", "e7e8")] * 2:
        assert not game.is_over
        game.move(color, uci)
        game = Game.from_dict(game.to_dict())
    assert (game.winner, game.end_reason) == (None, "repetition")


def test_resigning_gives_the_other_player_the_win():
    for loser, winner in (("w", "b"), ("b", "w")):
        game = Game()
        game.resign(loser)
        assert (game.winner, game.end_reason) == (winner, "resignation")


def test_random_games_always_finish_in_a_sane_state():
    rng = random.Random(7)
    for _ in range(25):
        game = Game()
        while not game.is_over:
            game = Game.from_dict(game.to_dict())
            color = game.turn
            affordable = [piece for piece, price in BUY_PRICES.items() if game.points[color] >= price]
            if affordable and rng.random() < 0.5:
                game.buy(color, rng.choice(affordable))
            elif game.points[color] >= ROLL_PRICE and rng.random() < 0.5:
                game.roll(color)
            owned = [piece for piece, count in game.pockets[color].items() if count]
            squares = game.placeable_squares() + game.empty_squares()
            if owned and squares and rng.random() < 0.5:
                game.place(color, rng.choice(owned), rng.choice(squares))
            else:
                game.move(color, rng.choice(game.legal_moves()))
            assert min(game.points.values()) >= 0
            assert len(board(game).pieces(chess.KING, chess.WHITE)) == 1
            assert len(board(game).pieces(chess.KING, chess.BLACK)) == 1


def timed(**kwargs):
    return Game(clock={"w": 60.0, "b": 60.0}, **kwargs)


def test_only_the_player_to_move_uses_time():
    game = timed()
    game.start_clock(100)
    assert (game.time_left("w", 110), game.time_left("b", 110)) == (50, 60)
    game.stop_clock(110)
    game.move("w", "e2e4")
    game.start_clock(110)
    assert (game.time_left("w", 125), game.time_left("b", 125)) == (50, 45)


def test_running_out_of_time_loses():
    game = timed()
    game.start_clock(100)
    assert not game.end_if_out_of_time(159.9)
    assert game.end_if_out_of_time(160)
    assert (game.winner, game.end_reason) == ("b", "timeout")
    assert game.time_left("w", 999) == 0


def test_timeout_is_a_draw_when_the_opponent_cannot_mate():
    game = timed(fen="4k3/8/8/8/8/8/P7/4K3 w - - 0 1")
    game.start_clock(100)
    assert game.end_if_out_of_time(200)
    assert (game.winner, game.end_reason) == (None, "timeout vs insufficient material")


def test_games_without_a_clock_never_time_out():
    game = Game()
    game.start_clock(100)
    game.stop_clock(200)
    assert not game.end_if_out_of_time(1e12)
    assert game.time_left("w", 1e12) is None
