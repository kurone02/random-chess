"""The rules of Random Chess. Nothing in here knows about HTTP, users or storage.

Everything that is likely to change when the rules are tuned lives in the
constants below.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field

import chess

START_FEN = "pppqkppp/pppppppp/8/8/8/8/PPPPPPPP/PPPQKPPP w - - 0 1"

ROLL_PRICE = 7
START_POINTS = {"w": 7, "b": 6}  # Black gets its first turn point before moving.
BUY_PRICES = {"r": 10, "q": 20}  # Pieces that can be bought without rolling.
EMPTY_SQUARE_FEE = 5  # For placing a piece on an empty square instead of on a pawn.
POINTS_PER_TURN = 1
CAPTURE_POINTS = {"p": 1, "n": 3, "b": 3, "r": 5, "q": 9}
ROLL_WEIGHTS = {"n": 40.5, "b": 40.5, "r": 18, "q": 1}  # Percent. Queens are rare to limit luck.
DEFAULT_MINUTES = 10

_rng = random.SystemRandom()


class IllegalAction(Exception):
    """The player asked for something the rules do not allow."""


def color_key(color: chess.Color) -> str:
    return "w" if color == chess.WHITE else "b"


# The board rules below are plain functions because the bot's search also uses them.


def legal_moves(board: chess.Board) -> Iterator[chess.Move]:
    """Chess moves, except that python-chess also lets first-rank pawns move two squares."""
    back_rank_pawns = board.pawns & chess.BB_BACKRANKS
    for move in board.legal_moves:
        jump = abs(move.to_square - move.from_square) == 16
        if not (jump and back_rank_pawns & chess.BB_SQUARES[move.from_square]):
            yield move


def placeable_squares(board: chess.Board) -> list[chess.Square]:
    """Own pawns that a rolled piece may replace.

    Placing uses up the turn and can never stop a check, so it is not
    available while in check.
    """
    return [] if board.is_check() else list(board.pieces(chess.PAWN, board.turn))


def empty_squares(board: chess.Board) -> list[chess.Square]:
    """Empty squares in the own half, where placing a piece costs extra."""
    if board.is_check():
        return []
    own_half = range(32) if board.turn == chess.WHITE else range(32, 64)
    return [square for square in own_half if not board.piece_at(square)]


def place_piece(board: chess.Board, square: chess.Square, piece: str) -> None:
    """Put a piece of the player to move on a pawn or an empty square, and pass the turn."""
    board.set_piece_at(square, chess.Piece(chess.PIECE_SYMBOLS.index(piece), board.turn))
    board.ep_square = None
    if board.turn == chess.BLACK:
        board.fullmove_number += 1
    board.turn = not board.turn
    board.clear_stack()


def position_key(board: chess.Board) -> str:
    return " ".join(board.fen(en_passant="legal").split()[:4])


def _empty_pocket() -> dict[str, int]:
    return {piece: 0 for piece in ROLL_WEIGHTS}


@dataclass
class Game:
    fen: str = START_FEN
    points: dict[str, int] = field(default_factory=lambda: dict(START_POINTS))
    pockets: dict[str, dict[str, int]] = field(
        default_factory=lambda: {"w": _empty_pocket(), "b": _empty_pocket()}
    )
    # Positions since the last irreversible move, for threefold repetition.
    positions: list[str] = field(default_factory=list)
    last_move: list[str] = field(default_factory=list)
    # Seconds each player had left when the current turn began. None means no clock.
    clock: dict[str, float] | None = None
    # Unix time at which the current turn began. None while the clock is stopped.
    turn_started: float | None = None
    winner: str | None = None
    end_reason: str | None = None

    def __post_init__(self) -> None:
        self.board = chess.Board(self.fen)
        if not self.positions:
            self.positions = [position_key(self.board)]

    # -- storage ---------------------------------------------------------

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Game:
        return cls(**data)

    # -- queries ---------------------------------------------------------

    @property
    def turn(self) -> str:
        return color_key(self.board.turn)

    @property
    def is_over(self) -> bool:
        return self.end_reason is not None

    def legal_moves(self) -> list[chess.Move]:
        if self.is_over:
            return []
        return list(legal_moves(self.board))

    def placeable_squares(self) -> list[str]:
        if self.is_over:
            return []
        return [chess.square_name(square) for square in placeable_squares(self.board)]

    def empty_squares(self) -> list[str]:
        """Empty squares that the player to move can pay to place a piece on."""
        if self.is_over or self.points[self.turn] < EMPTY_SQUARE_FEE:
            return []
        return [chess.square_name(square) for square in empty_squares(self.board)]

    # -- actions ---------------------------------------------------------

    def move(self, color: str, uci: str) -> None:
        self._require_turn(color)
        try:
            move = chess.Move.from_uci(uci)
        except ValueError:
            raise IllegalAction("That is not a valid move.") from None
        if move not in self.legal_moves():
            raise IllegalAction("That move is not legal.")

        captured = self._captured_piece(move)
        if captured:
            self.points[color] += CAPTURE_POINTS[captured]
        if self.board.is_zeroing(move):
            self.positions.clear()
        self.board.push(move)
        self.last_move = [chess.square_name(move.from_square), chess.square_name(move.to_square)]
        self._start_next_turn()

    def roll(self, color: str) -> str:
        """Buy a random piece. This does not use up the turn."""
        self._require_turn(color)
        if self.points[color] < ROLL_PRICE:
            raise IllegalAction(f"You need {ROLL_PRICE} points to roll.")
        self.points[color] -= ROLL_PRICE
        piece = _rng.choices(list(ROLL_WEIGHTS), weights=list(ROLL_WEIGHTS.values()))[0]
        self.pockets[color][piece] += 1
        return piece

    def buy(self, color: str, piece: str) -> None:
        """Buy a piece of your choice. This does not use up the turn."""
        self._require_turn(color)
        price = BUY_PRICES.get(piece)
        if price is None:
            raise IllegalAction("That piece is not for sale.")
        if self.points[color] < price:
            raise IllegalAction(f"You need {price} points to buy that piece.")
        self.points[color] -= price
        self.pockets[color][piece] += 1

    def place(self, color: str, piece: str, square: str) -> None:
        """Put a piece from your pocket on one of your pawns, or pay to use an empty square."""
        self._require_turn(color)
        if self.pockets[color].get(piece, 0) < 1:
            raise IllegalAction("You do not have that piece.")
        if self.board.is_check():
            raise IllegalAction("You cannot place a piece while in check.")
        if square in self.empty_squares():
            self.points[color] -= EMPTY_SQUARE_FEE
        elif square not in self.placeable_squares():
            raise IllegalAction(
                "You can only place a piece on one of your own pawns, or on an empty square"
                f" in your half for {EMPTY_SQUARE_FEE} points."
            )

        self.pockets[color][piece] -= 1
        place_piece(self.board, chess.parse_square(square), piece)
        self.positions.clear()  # No earlier position had these pieces.
        self.last_move = [square]
        self._start_next_turn()

    def resign(self, color: str) -> None:
        if self.is_over:
            raise IllegalAction("The game is over.")
        self.winner = "b" if color == "w" else "w"
        self.end_reason = "resignation"

    # -- clock -----------------------------------------------------------
    # The caller passes the time in, so the rules stay predictable and testable.

    def time_left(self, color: str, now: float) -> float | None:
        if self.clock is None:
            return None
        running = self.turn_started is not None and color == self.turn
        elapsed = max(0.0, now - self.turn_started) if running else 0.0
        return max(0.0, self.clock[color] - elapsed)

    def start_clock(self, now: float) -> None:
        if self.clock is not None and not self.is_over:
            self.turn_started = now

    def stop_clock(self, now: float) -> None:
        """Charge the player to move for the time used so far."""
        if self.clock is not None:
            self.clock[self.turn] = self.time_left(self.turn, now)
            self.turn_started = None

    def end_if_out_of_time(self, now: float) -> bool:
        if self.is_over or self.turn_started is None or self.time_left(self.turn, now) > 0:
            return False
        self.stop_clock(now)
        if self.board.has_insufficient_material(not self.board.turn):
            self.end_reason = "timeout vs insufficient material"
        else:
            self.winner = color_key(not self.board.turn)
            self.end_reason = "timeout"
        return True

    # -- internals -------------------------------------------------------

    def _require_turn(self, color: str) -> None:
        if self.is_over:
            raise IllegalAction("The game is over.")
        if color != self.turn:
            raise IllegalAction("It is not your turn.")

    def _captured_piece(self, move: chess.Move) -> str | None:
        if self.board.is_en_passant(move):
            return "p"
        piece = self.board.piece_at(move.to_square)
        return piece.symbol().lower() if piece else None

    def _start_next_turn(self) -> None:
        self.fen = self.board.fen()
        self.positions.append(position_key(self.board))
        self.points[self.turn] += POINTS_PER_TURN

        if not self.legal_moves():
            if self.board.is_check():
                self.winner = color_key(not self.board.turn)
                self.end_reason = "checkmate"
            else:
                self.end_reason = "stalemate"
        elif self.board.is_insufficient_material():
            self.end_reason = "insufficient material"
        elif Counter(self.positions)[self.positions[-1]] >= 3:
            self.end_reason = "repetition"
        elif self.board.halfmove_clock >= 150:
            self.end_reason = "75-move rule"
