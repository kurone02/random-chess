"""The computer opponent: alpha-beta search over moves and placements.

Spending points is decided first, in `spending.py`, from how good the board gets with
each kind of piece. The search then picks the action that ends the turn. It does not
expect the opponent to place pieces, because it cannot see what they hold.

The bot is only told what a human player in its seat would see.

Run as `python -m backend.bot` it reads one position as JSON and prints one action. A
roll or purchase does not end the turn, so after one of those it has to be asked again.
"""

from __future__ import annotations

import json
import random
import sys
import time
from dataclasses import dataclass

import chess

from .game import (
    BUY_PRICES,
    CAPTURE_POINTS,
    EMPTY_SQUARE_FEE,
    ROLL_PRICE,
    empty_squares,
    legal_moves,
    place_piece,
    placeable_squares,
    position_key,
)
from .spending import ODDS, PIECE_VALUE, Hand, best_spending, hand_worth, points_worth, without, worth_per_point


@dataclass(frozen=True)
class Level:
    depth: int  # Turns to look ahead, where one turn is one player's action.
    noise: int  # Up to this much random error in judging an option, in 1/100 pawn.
    blunder: float  # Chance of playing something completely random.


LEVELS = {
    "easy": Level(depth=1, noise=120, blunder=0.15),
    "medium": Level(depth=2, noise=10, blunder=0),
    "hard": Level(depth=30, noise=0, blunder=0),  # In practice the time limit stops it.
}

# Everything below is scored in 1/100 pawn, from the view of the player to move.
VALUE = {chess.PIECE_SYMBOLS.index(symbol): value for symbol, value in PIECE_VALUE.items()} | {chess.KING: 0}
MATE = 100_000
INFINITY = 10 * MATE

CAPTURE_BONUS = {
    chess.PIECE_SYMBOLS.index(symbol): points * worth_per_point() for symbol, points in CAPTURE_POINTS.items()
}
SPENDING_SHARE = 0.4  # The most of the thinking time that may go to deciding how to spend points.


def _square_values() -> dict[tuple[chess.PieceType, chess.Color], list[int]]:
    pawn_by_rank = [0, 0, 4, 10, 25, 50, 90, 0]
    centre_weight = {chess.KNIGHT: 10, chess.BISHOP: 6, chess.ROOK: 2, chess.QUEEN: 3}
    tables = {}
    for color in chess.COLORS:
        for piece in chess.PIECE_TYPES:
            table = []
            for square in chess.SQUARES:
                rank = chess.square_rank(square if color else chess.square_mirror(square))
                file = chess.square_file(square)
                centre = 3.5 - max(abs(file - 3.5), abs(rank - 3.5))  # 0 at the edge, 3 in the middle.
                if piece == chess.PAWN:
                    bonus = pawn_by_rank[rank] + (6 if 2 <= rank <= 4 and 2 <= file <= 5 else 0)
                elif piece == chess.KING:
                    bonus = -12 * rank  # Stay home while there are pieces about.
                else:
                    bonus = centre_weight[piece] * centre
                table.append(VALUE[piece] + round(bonus))
            tables[piece, color] = table
    return tables


SQUARE_VALUES = _square_values()
CENTRE_DISTANCE = [
    max(abs(chess.square_file(s) - 3.5), abs(chess.square_rank(s) - 3.5)) for s in chess.SQUARES
]


def evaluate(board: chess.Board) -> int:
    if chess.popcount(board.occupied) <= 3 and board.is_insufficient_material():
        return 0
    total = 0
    pieces = (
        (chess.PAWN, board.pawns),
        (chess.KNIGHT, board.knights),
        (chess.BISHOP, board.bishops),
        (chess.ROOK, board.rooks),
        (chess.QUEEN, board.queens),
        (chess.KING, board.kings),
    )
    for color in chess.COLORS:
        side = 0
        own = board.occupied_co[color]
        for piece, everywhere in pieces:
            table = SQUARE_VALUES[piece, color]
            for square in chess.scan_forward(everywhere & own):
                side += table[square]
        if chess.popcount(board.occupied_co[not color]) == 1:
            # Only the enemy king is left: drive it to the edge and bring our king closer.
            king, target = board.king(color), board.king(not color)
            side += 20 * CENTRE_DISTANCE[target] - 8 * chess.square_distance(king, target)
            side += 12 * chess.square_rank(king if color else chess.square_mirror(king))  # Undo "stay home".
        total += side if color == board.turn else -side
    return round(total)


class _OutOfTime(Exception):
    pass


class _Search:
    def __init__(self, deadline: float) -> None:
        self.deadline = deadline
        self.nodes = 0
        # Position -> (depth searched, score, kind of score, best move)
        self.seen: dict[tuple, tuple[int, float, str, chess.Move | None]] = {}

    def capture_gain(self, board: chess.Board, move: chess.Move) -> float:
        """Points earned by a capture. These add up along a line, unlike the board score."""
        if not board.is_capture(move):
            return 0
        return CAPTURE_BONUS[board.piece_type_at(move.to_square) or chess.PAWN]

    def ordered(self, board: chess.Board, moves: list[chess.Move], first: chess.Move | None) -> list[chess.Move]:
        """Most promising first, because that is what lets alpha-beta skip the rest."""

        def rank(move: chess.Move) -> int:
            if move == first:
                return INFINITY
            score = VALUE[move.promotion] if move.promotion else 0
            if board.is_capture(move):
                victim = board.piece_type_at(move.to_square) or chess.PAWN
                score += 10 * VALUE[victim] - VALUE[board.piece_type_at(move.from_square)] + 1000
            return score

        return sorted(moves, key=rank, reverse=True)

    def score(self, board: chess.Board, depth: int, alpha: float, beta: float, ply: int) -> float:
        self.nodes += 1
        if self.nodes % 128 == 0 and time.monotonic() > self.deadline:
            raise _OutOfTime
        if depth <= 0 and not board.is_check():
            return self._settle(board, alpha, beta, ply)

        key = (
            board.pawns, board.knights, board.bishops, board.rooks, board.queens, board.kings,
            board.occupied_co[chess.WHITE], board.turn, board.ep_square,
        )  # fmt: skip
        known = self.seen.get(key)
        if known and known[0] >= depth:
            _, value, kind, _ = known
            if kind == "exact" or (kind == "at least" and value >= beta) or (kind == "at most" and value <= alpha):
                return value

        moves = list(legal_moves(board))
        if not moves:
            return ply - MATE if board.is_check() else 0
        best, best_move, original_alpha = -INFINITY, None, alpha
        for move in self.ordered(board, moves, known[3] if known else None):
            gain = self.capture_gain(board, move)
            board.push(move)
            try:
                value = gain - self.score(board, depth - 1, gain - beta, gain - alpha, ply + 1)
            finally:
                board.pop()
            if value > best:
                best, best_move = value, move
            alpha = max(alpha, value)
            if alpha >= beta:
                break
        if abs(best) < MATE / 2:  # Mate scores depend on how we got here, so they are not reusable.
            kind = "at most" if best <= original_alpha else "at least" if best >= beta else "exact"
            self.seen[key] = (max(depth, 0), best, kind, best_move)
        return best

    def _settle(self, board: chess.Board, alpha: float, beta: float, ply: int) -> float:
        """At the end of a line, play out captures so that no trade is judged halfway."""
        captures = list(board.generate_legal_captures())
        if not captures and next(legal_moves(board), None) is None:
            return 0
        best = evaluate(board)
        alpha = max(alpha, best)
        if alpha >= beta:
            return best
        for move in self.ordered(board, captures, None):
            gain = self.capture_gain(board, move)
            board.push(move)
            try:
                value = gain - self.score(board, 0, gain - beta, gain - alpha, ply + 1)
            finally:
                board.pop()
            best = max(best, value)
            alpha = max(alpha, value)
            if alpha >= beta:
                break
        return best


@dataclass
class _Option:
    action: dict
    board: chess.Board  # The position after the action.
    gain: float
    repeats: bool
    score: float = 0


def _options(board: chess.Board, hand: Hand, points: int, positions: list[str], search: _Search) -> list[_Option]:
    """Everything that ends the turn. `gain` includes the change in what is in hand and unspent."""
    options = []
    before = points_worth(points, len(hand)) + hand_worth(hand)
    for move in legal_moves(board):
        after = board.copy(stack=False)
        after.push(move)
        after.clear_stack()
        options.append(
            _Option(
                action={"type": "move", "uci": move.uci()},
                board=after,
                gain=search.capture_gain(board, move),
                repeats=position_key(after) in positions,
            )
        )
    for piece in sorted(set(hand)):
        for squares, fee in ((placeable_squares(board), 0), (empty_squares(board), EMPTY_SQUARE_FEE)):
            if points < fee:
                continue
            kept = points_worth(points - fee, len(hand) - 1) + hand_worth(without(hand, piece))
            for square in squares:
                options.append(
                    _Option(
                        action={"type": "place", "piece": piece, "square": chess.square_name(square)},
                        board=_placed(board, square, piece),
                        gain=kept - before,
                        repeats=False,
                    )
                )
    return options


def _placed(board: chess.Board, square: chess.Square, piece: str) -> chess.Board:
    after = board.copy(stack=False)
    place_piece(after, square, piece)
    return after


def _is_mate(board: chess.Board) -> bool:
    return board.is_check() and next(legal_moves(board), None) is None


def _prospects(board: chess.Board, positions: list[str], deadline: float) -> dict[tuple[str, str], float]:
    """How good the board gets with the best move, and with the best way to place each kind of piece."""
    search = _Search(deadline)
    moves = [option for option in _options(board, (), 0, positions, search) if not option.repeats]
    results = {("move", ""): [(option.gain, option.board) for option in moves]}
    for piece in ODDS:
        for kind, squares in (("pawn", placeable_squares(board)), ("empty", empty_squares(board))):
            results[kind, piece] = [(0, _placed(board, square, piece)) for square in squares]

    def at_a_glance(result: tuple[float, chess.Board]) -> float:
        return result[0] - evaluate(result[1])

    def best(candidates: list[tuple[float, chess.Board]]) -> float:
        score = -INFINITY
        for gain, after in sorted(candidates, key=at_a_glance, reverse=True):
            score = max(score, gain - search.score(after, 1, -INFINITY, gain - score, 1))
        # Mates are cut down to a size that can be averaged with other outcomes.
        return max(-3000, min(3000, score))

    try:
        return {key: best(candidates) if candidates else -INFINITY for key, candidates in results.items()}
    except _OutOfTime:
        return {key: max(map(at_a_glance, candidates), default=-INFINITY) for key, candidates in results.items()}


def choose_action(
    fen: str,
    pocket: dict[str, int],
    positions: list[str],
    level: str,
    seconds: float,
    seed: int | None = None,
    points: int = 0,
) -> dict:
    """Pick what to do in a position where the player to move has at least one legal move."""
    start = time.monotonic()
    settings = LEVELS[level]
    rng = random.Random(seed)
    board = chess.Board(fen)
    hand = tuple(sorted(piece for piece, count in pocket.items() for _ in range(count)))
    search = _Search(start + seconds)
    options = _options(board, hand, points, positions, search)

    blunder = rng.random() < settings.blunder
    if not blunder:
        # Taken at once, because the search is just as happy with a slower mate that costs less.
        for option in options:
            if _is_mate(option.board):
                return option.action
    if points >= min(ROLL_PRICE, *BUY_PRICES.values()):
        prospects = _prospects(board, positions, start + seconds * SPENDING_SHARE)
        if action := best_spending(prospects, points, hand):
            return action

    rng.shuffle(options)  # So that equally good options are not always played in the same order.
    if len(options) == 1 or blunder:
        return options[0].action

    options.sort(key=lambda option: option.gain - evaluate(option.board), reverse=True)
    best = options[0]
    for depth in range(1, settings.depth + 1):
        finished: list[_Option] = []
        alpha = -INFINITY
        try:
            for option in options:
                if option.repeats:
                    score = 0  # Going back to an earlier position heads for a draw.
                else:
                    gain = option.gain
                    score = gain - search.score(option.board, depth - 1, -INFINITY, gain - alpha, 1)
                option.score = score + rng.uniform(0, settings.noise)
                finished.append(option)
                if not settings.noise:  # Noise can only be added to exact scores, so it rules out this cut.
                    alpha = max(alpha, score)
        except _OutOfTime:
            # The previous favourite was searched first, so a partial round can only improve on it.
            if finished:
                best = max(finished, key=lambda option: option.score)
            break
        options.sort(key=lambda option: option.score, reverse=True)
        best = options[0]
        if abs(best.score) > MATE / 2:
            break
    return best.action


if __name__ == "__main__":
    print(json.dumps(choose_action(**json.load(sys.stdin))))
