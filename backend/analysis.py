"""The strongest judgement of a position, for reviewing games. The bots do not use it.

It differs from the bots in what it knows and in what it looks at:

- It is told the points and the pieces in hand of both players.
- Its search includes placing and buying pieces, for both sides. The bots only expect moves.
- What a roll may bring is averaged over the odds.
- It spreads the work over several processes, which share what they find out.

A mate is only reported when no reply prevents it, counting every piece that the other
side could place, buy, or even be lucky enough to roll.

Run as `python -m backend.analysis` it reads one position as JSON and prints an answer per
line, each from looking further ahead than the one before.
"""

from __future__ import annotations

import json
import math
import multiprocessing
import os
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

import chess

from .bot import INFINITY, MATE, SQUARE_VALUES, VALUE, evaluate
from .game import (
    BUY_PRICES,
    CAPTURE_POINTS,
    EMPTY_SQUARE_FEE,
    POINTS_PER_TURN,
    ROLL_PRICE,
    empty_squares,
    legal_moves,
    place_piece,
    placeable_squares,
    position_key,
)
from .spending import ODDS, Hand, hand_worth, points_worth, without

SHOWN = 3
DEEPEST = 40
FIRST_ANSWER_SECONDS = 1.0  # Before that, answers change too quickly to be of use.
WORKERS = max(1, min(8, (os.cpu_count() or 1) // 4))
QUIET_PLACEMENTS = 5  # How many placements that do not give check are searched per position.
HOPE = 120  # More than a quiet turn normally gains, per turn left to look ahead.
CERTAIN = MATE / 2  # Scores beyond this are forced mates.
SLOTS = 1 << 22  # Positions that are remembered, in 16 bytes each. A power of two.
LOST = 2500  # Losing to a mate that only a lucky roll can stop, and the most that counts in an average.

POINTS_FOR = {chess.PIECE_SYMBOLS.index(symbol): points for symbol, points in CAPTURE_POINTS.items()}
TYPE = {symbol: chess.PIECE_SYMBOLS.index(symbol) for symbol in "nbrq"}

Side = tuple[int, Hand]  # Points and pieces in hand of one player.


class _OutOfTime(Exception):
    pass


@lru_cache(None)
def _worth(side: Side, to_move: bool) -> int:
    """What a player has besides the board. The one to move already got the points for this turn."""
    points, hand = side
    return round(points_worth(max(0, points - POINTS_PER_TURN * to_move), len(hand)) + hand_worth(hand))


@lru_cache(1 << 17)
def _sum(piece: chess.PieceType, color: chess.Color, squares: chess.Bitboard) -> int:
    table = SQUARE_VALUES[piece, color]
    return sum(table[square] for square in chess.scan_forward(squares))


def _material(board: chess.Board) -> int:
    """The same as `evaluate`, but faster because most pieces stay where they are."""
    white, black = board.occupied_co[chess.WHITE], board.occupied_co[chess.BLACK]
    if not (white & (white - 1) and black & (black - 1)):
        return evaluate(board)  # A lone king.
    total = 0
    for piece, squares in (
        (chess.PAWN, board.pawns),
        (chess.KNIGHT, board.knights),
        (chess.BISHOP, board.bishops),
        (chess.ROOK, board.rooks),
        (chess.QUEEN, board.queens),
        (chess.KING, board.kings),
    ):
        if squares:
            total += _sum(piece, chess.WHITE, squares & white) - _sum(piece, chess.BLACK, squares & black)
    return total if board.turn else -total


def _paid(side: Side) -> Side:
    return side[0] + POINTS_PER_TURN, side[1]


def _with_piece(side: Side, piece: str, price: int) -> Side:
    return side[0] - price, tuple(sorted((*side[1], piece)))


def _placed(board: chess.Board, square: chess.Square, piece: str) -> chess.Board:
    after = board.copy(stack=False)
    place_piece(after, square, piece)
    return after


def _checking_squares(board: chess.Board) -> dict[str, chess.Bitboard]:
    """From where each kind of piece would attack the enemy king."""
    king = board.king(not board.turn)
    lines = chess.BB_RANK_ATTACKS[king][chess.BB_RANK_MASKS[king] & board.occupied]
    lines |= chess.BB_FILE_ATTACKS[king][chess.BB_FILE_MASKS[king] & board.occupied]
    diagonals = chess.BB_DIAG_ATTACKS[king][chess.BB_DIAG_MASKS[king] & board.occupied]
    return {"n": chess.BB_KNIGHT_ATTACKS[king], "b": diagonals, "r": lines, "q": lines | diagonals}


def _ways_to_place(board: chess.Board, side: Side, rolled: bool = False) -> list[tuple[str, chess.Square, Side]]:
    """Every (piece, square, what is left), with pieces in hand or bought, or only those a roll may bring."""
    points, hand = side
    if rolled:
        sources = {piece: (points - ROLL_PRICE, hand) for piece in ODDS} if points >= ROLL_PRICE else {}
    else:
        sources = {piece: (points - price, hand) for piece, price in BUY_PRICES.items() if points >= price}
        sources |= {piece: (points, without(hand, piece)) for piece in set(hand)}
    if not sources:
        return []
    pawns, empties = placeable_squares(board), empty_squares(board)
    ways = []
    for piece, (left, rest) in sources.items():
        ways += [(piece, square, (left, rest)) for square in pawns]
        if left >= EMPTY_SQUARE_FEE:
            ways += [(piece, square, (left - EMPTY_SQUARE_FEE, rest)) for square in empties]
    return ways


EXACT, AT_LEAST, AT_MOST = 1, 2, 3


class _Memory:
    """What was found out about positions, shared by all processes.

    Nothing is locked. An entry that two processes wrote at once does not match its key anymore.
    """

    def __init__(self, array: object) -> None:
        self.words = memoryview(array).cast("B").cast("Q")

    def get(self, key: int) -> tuple[int, int, int, int] | None:
        """(depth searched, score, kind of score, best action)"""
        slot = (key & (SLOTS - 1)) * 2
        entry = self.words[slot + 1]
        if not entry or self.words[slot] ^ entry != key:
            return None
        return entry & 63, (entry >> 8 & 0x1FFFFF) - INFINITY, entry >> 6 & 3, entry >> 29

    def put(self, key: int, depth: int, score: int, kind: int, action: int) -> None:
        entry = depth | kind << 6 | score + INFINITY << 8 | action << 29
        slot = (key & (SLOTS - 1)) * 2
        self.words[slot] = key ^ entry
        self.words[slot + 1] = entry


def _encoded(action: object, me: Side) -> int:
    if isinstance(action, chess.Move):
        return 1 << 15 | (action.promotion or 0) << 12 | action.to_square << 6 | action.from_square
    piece, square, left = action
    return (left[1] == me[1]) << 9 | TYPE[piece] << 6 | square


def _decoded(code: int, board: chess.Board, me: Side) -> object:
    """The action, or None if there is none."""
    if not code:
        return None
    if code >> 15:
        return chess.Move(code & 63, code >> 6 & 63, code >> 12 & 7 or None)
    piece, square = chess.PIECE_SYMBOLS[code >> 6 & 7], code & 63
    points, hand = me
    if code >> 9:
        points -= BUY_PRICES[piece]
    else:
        hand = without(hand, piece)
    return piece, square, (points - EMPTY_SQUARE_FEE * (not board.occupied & chess.BB_SQUARES[square]), hand)


class _Search:
    """Alpha-beta in which every position includes what both players have in hand."""

    def __init__(self, deadline: float, memory: _Memory) -> None:
        self.deadline = deadline
        self.memory = memory
        self.nodes = 0
        self.thorough = False  # Without the shortcuts that may overlook a quiet way to a shorter mate.
        self.favourite: object = None  # The best action in the position that was asked about.
        self.line: set[tuple] = set()  # Positions on the way to the current one.
        self.killers: dict[int, chess.Move] = {}
        self.history: dict[tuple, int] = {}

    def after_move(
        self, board: chess.Board, move: chess.Move, me: Side, them: Side, depth: int,
        alpha: float, beta: float, ply: int,
    ) -> float:  # fmt: skip
        """The score of a move for the player who makes it."""
        if board.is_capture(move):
            me = me[0] + POINTS_FOR[board.piece_type_at(move.to_square) or chess.PAWN], me[1]
        board.push(move)
        try:
            return -self.score(board, _paid(them), me, depth, -beta, -alpha, ply + 1)
        finally:
            board.pop()

    def _ordered(self, board: chess.Board, moves: list[chess.Move], me: Side, first: object, ply: int) -> list[tuple]:
        """Moves and the most promising placements as (rank, is quiet, action), best first."""
        ranked = []
        killer = self.killers.get(ply)
        checks = _checking_squares(board)
        for move in moves:
            quiet = False
            if board.is_capture(move):
                victim = board.piece_type_at(move.to_square) or chess.PAWN
                rank = 100_000 + 10 * VALUE[victim] - VALUE[board.piece_type_at(move.from_square)]
            elif move.promotion:
                rank = 100_000 + VALUE[move.promotion]
            else:
                piece = chess.PIECE_SYMBOLS[board.piece_type_at(move.from_square)]
                quiet = move != killer and not checks.get(piece, 0) & chess.BB_SQUARES[move.to_square]
                rank = self.history.get((board.turn, move.from_square, move.to_square), 0) if quiet else 90_000
            ranked.append((INFINITY if move == first else rank, quiet, move))

        ways = _ways_to_place(board, me)
        if ways:
            before = _worth(me, False)
            quiet_ways = []
            for way in ways:
                piece, square, left = way
                value = SQUARE_VALUES[TYPE[piece], board.turn][square] + _worth(left, False) - before
                if chess.BB_SQUARES[square] & board.pawns:
                    value -= SQUARE_VALUES[chess.PAWN, board.turn][square]
                if board.is_attacked_by(not board.turn, square):
                    value -= VALUE[TYPE[piece]] / 2
                if way == first:
                    ranked.append((INFINITY, False, way))
                elif checks[piece] & chess.BB_SQUARES[square]:
                    ranked.append((95_000 + value, False, way))
                else:
                    quiet_ways.append((80_000 + value, True, way))
            quiet_ways.sort(key=lambda entry: entry[0], reverse=True)
            ranked += quiet_ways if self.thorough else quiet_ways[:QUIET_PLACEMENTS]
        ranked.sort(key=lambda entry: entry[0], reverse=True)
        return ranked

    def score(
        self, board: chess.Board, me: Side, them: Side, depth: int, alpha: float, beta: float, ply: int,
        may_pass: bool = True,
    ) -> float:  # fmt: skip
        """From the view of the player to move, who has `me`."""
        self.nodes += 1
        if self.nodes % 64 == 0 and time.monotonic() > self.deadline:
            raise _OutOfTime
        if chess.popcount(board.occupied) <= 4 and board.is_insufficient_material():
            return 0
        # A mate that takes longer than one already found does not matter.
        alpha, beta = max(alpha, ply - MATE), min(beta, MATE - ply - 1)
        if alpha >= beta:
            return alpha
        in_check = board.is_check()
        if depth <= 0 and not in_check:
            return self._settle(board, me, them, alpha, beta, ply)

        place = (
            board.pawns, board.knights, board.bishops, board.rooks, board.queens, board.kings,
            board.occupied_co[chess.WHITE], board.turn, board.ep_square,
        )  # fmt: skip
        if place in self.line:
            return 0  # Going round in circles heads for a draw.
        key = hash((place, me, them, self.thorough)) & 0xFFFFFFFFFFFFFFFF
        known = self.memory.get(key)
        if known and known[0] >= depth and ply:
            _, value, kind, _ = known
            if abs(value) > CERTAIN:  # Stored as counted from that position.
                value += -ply if value > 0 else ply
            if kind == EXACT or (kind == AT_LEAST and value >= beta) or (kind == AT_MOST and value <= alpha):
                return value

        moves = list(legal_moves(board))
        if not moves:
            return ply - MATE if in_check else 0

        now = -INFINITY if in_check else self._now(board, me, them)
        self.line.add(place)
        try:
            if may_pass and depth >= 3 and abs(beta) < CERTAIN and now >= beta:
                # So good that even passing would do? Then a shallower look is enough.
                board.push(chess.Move.null())
                try:
                    shallower = depth - 3 - depth // 4 - (now >= beta + 200)
                    value = -self.score(board, _paid(them), me, shallower, -beta, -beta + 1, ply + 1, False)
                finally:
                    board.pop()
                if value >= beta:
                    return value if value < CERTAIN else beta
            first = _decoded(known[3], board, me) if known else None
            best, action, kind = self._best(board, moves, me, them, depth, alpha, beta, ply, now, first)
        finally:
            self.line.discard(place)
        stored = best
        if abs(best) > CERTAIN:
            stored += ply if best > 0 else -ply
        self.memory.put(key, max(depth, 0), stored, kind, _encoded(action, me) if action else 0)
        if not ply:
            self.favourite = action
        return best

    def _best(
        self, board: chess.Board, moves: list[chess.Move], me: Side, them: Side, depth: int,
        alpha: float, beta: float, ply: int, now: float, first: object,
    ) -> tuple[float, object, int]:  # fmt: skip
        def value_of(action: object, depth: int, alpha: float, beta: float) -> float:
            if isinstance(action, chess.Move):
                return self.after_move(board, action, me, them, depth, alpha, beta, ply)
            piece, square, left = action
            return -self.score(_placed(board, square, piece), _paid(them), left, depth, -beta, -alpha, ply + 1)

        original, best, favourite = alpha, -INFINITY, None
        in_check = now == -INFINITY
        most = now + HOPE * depth  # What a quiet action can reach, roughly.
        hopeless = not (in_check or self.thorough) and depth <= 3 and most <= alpha and abs(alpha) < CERTAIN
        tried = set()
        for index, (_, quiet, action) in enumerate(self._ordered(board, moves, me, first, ply)):
            if not isinstance(action, chess.Move):
                tried.add(action[:2])
            if hopeless and quiet and index:
                best = max(best, most)
                continue
            if index == 0:
                value = value_of(action, depth - 1, alpha, beta)
            else:
                # Expect the first to be best: only check that this one is not better, and look
                # less deep at unremarkable ones. Search again properly when that is wrong.
                less = 0
                if quiet and index >= 3 and depth >= 2 and not (in_check or self.thorough):
                    less = min(depth - 1, 1 + (index >= 8) + (index >= 20))
                value = value_of(action, depth - 1 - less, alpha, alpha + 1)
                if value > alpha and (less or value < beta):
                    value = value_of(action, depth - 1, alpha, beta)
            if value > best:
                best, favourite = value, action
            alpha = max(alpha, value)
            if alpha >= beta:
                if quiet and isinstance(action, chess.Move):
                    self.killers[ply] = action
                    spot = (board.turn, action.from_square, action.to_square)
                    self.history[spot] = min(70_000, self.history.get(spot, 0) + depth * depth)
                break

        if best < -CERTAIN and not in_check:
            # Before calling it a forced mate, try the placements that were skipped.
            for way in _ways_to_place(board, me):
                if way[:2] not in tried:
                    value = value_of(way, depth - 1, alpha, beta)
                    if value > best:
                        best, favourite = value, way
                    if best >= -CERTAIN:
                        break
            else:
                for way in _ways_to_place(board, me, rolled=True):
                    if value_of(way, depth - 1, -CERTAIN, -CERTAIN + 1) >= -CERTAIN:
                        best = -LOST
                        break
        kind = AT_MOST if best <= original else AT_LEAST if best >= beta else EXACT
        return best, favourite, kind

    def _now(self, board: chess.Board, me: Side, them: Side) -> float:
        return _material(board) + _worth(me, True) - _worth(them, False)

    def _settle(self, board: chess.Board, me: Side, them: Side, alpha: float, beta: float, ply: int) -> float:
        """At the end of a line, play out captures so that no trade is judged halfway."""
        if chess.popcount(board.occupied_co[board.turn]) <= 6 and next(legal_moves(board), None) is None:
            return 0  # Stalemate, which takes having few pieces.
        now = best = self._now(board, me, them)
        alpha = max(alpha, best)
        if alpha >= beta:
            return best

        def rank(move: chess.Move) -> int:
            victim = board.piece_type_at(move.to_square) or chess.PAWN
            return 10 * VALUE[victim] - VALUE[board.piece_type_at(move.from_square)]

        for move in sorted(board.generate_legal_captures(), key=rank, reverse=True):
            taken = VALUE[board.piece_type_at(move.to_square) or chess.PAWN]
            if not move.promotion:
                if now + taken + HOPE <= alpha:
                    best = max(best, now + taken + HOPE)  # Even for free it would not be enough.
                    continue
                if VALUE[board.piece_type_at(move.from_square)] > taken + 100 and self._guarded(board, move):
                    continue
            value = self.after_move(board, move, me, them, 0, alpha, beta, ply)
            best = max(best, value)
            alpha = max(alpha, value)
            if alpha >= beta:
                break
        return best

    def _guarded(self, board: chess.Board, move: chess.Move) -> bool:
        """Whether a pawn would take back, which makes the capture a bad trade for a bigger piece."""
        attackers = board.attackers_mask(not board.turn, move.to_square)
        return bool(attackers & board.pawns)


# -- the position itself -------------------------------------------------------


@dataclass(frozen=True)
class _Option:
    """Something to judge at the root: an action that ends the turn, or having spent points."""

    action: dict
    fen: str  # Afterwards. For spending, it is still the same player's turn.
    me: Side
    draws: bool = False
    spends: bool = False


def _choices(board: chess.Board, me: Side, positions: list[str]) -> list[_Option]:
    """What ends the turn, best looking first."""
    options = []
    for move in legal_moves(board):
        gain = POINTS_FOR[board.piece_type_at(move.to_square) or chess.PAWN] if board.is_capture(move) else 0
        after = board.copy(stack=False)
        after.push(move)
        draws = position_key(after) in positions
        options.append(_Option({"type": "move", "uci": move.uci()}, after.fen(), (me[0] + gain, me[1]), draws))
    for piece, square, left in _ways_to_place(board, (min(me[0], EMPTY_SQUARE_FEE), me[1])):
        fee = min(me[0], EMPTY_SQUARE_FEE) - left[0]
        action = {"type": "place", "piece": piece, "square": chess.square_name(square), "fee": fee}
        options.append(_Option(action, _placed(board, square, piece).fen(), (me[0] - fee, left[1])))

    def at_a_glance(option: _Option) -> float:
        return _worth(option.me, False) - evaluate(chess.Board(option.fen))

    return sorted(options, key=at_a_glance, reverse=True)


def _purchases(fen: str, me: Side) -> list[_Option]:
    options = [
        _Option({"type": "buy", "piece": piece}, fen, _with_piece(me, piece, price), spends=True)
        for piece, price in BUY_PRICES.items()
        if me[0] >= price
    ]
    if me[0] >= ROLL_PRICE:
        options += [
            _Option({"type": "roll", "piece": piece}, fen, _with_piece(me, piece, ROLL_PRICE), spends=True)
            for piece in ODDS
        ]
    return options


class _Board:
    """Where the processes divide the work and write down the scores: a row per depth, a column per option."""

    def __init__(self, context: object, options: int, sure: int) -> None:
        self.lock = context.Lock()
        self.options = options
        self.sure = sure  # How many options, from the first, do not depend on luck.
        cells = (DEEPEST + 1) * options
        self.scores = context.RawArray("d", [math.nan] * cells)
        self.follow = context.RawArray("i", cells)  # After spending: the best action, encoded.
        self.claimed = context.RawArray("b", cells)
        # The last row, once there is a forced mate. It only looks for shorter ones, without shortcuts.
        self.mates_row = context.RawValue("i", DEEPEST + 1)
        self.memory = context.RawArray("Q", 2 * SLOTS)

    def row(self, depth: int) -> list[float]:
        return self.scores[depth * self.options : (depth + 1) * self.options]

    def latest(self, number: int, depth: int) -> tuple[float, int]:
        """What was last written about an option, up to this depth."""
        for cell in range(depth * self.options + number, -1, -self.options):
            if self.scores[cell] == self.scores[cell]:
                return self.scores[cell], self.follow[cell]
        return math.nan, 0

    def turns_to_win(self, depth: int) -> int | None:
        """How many turns the shortest certain mate takes that was found up to this depth."""
        wins = [s for d in range(1, depth + 1) for s in self.row(d)[: self.sure] if s > CERTAIN]
        return round(MATE - max(wins)) if wins else None

    def claim(self, depth: int, order: list[int]) -> int | None:
        """The first option in this order that nobody took yet."""
        with self.lock:
            for number in order:
                if not self.claimed[depth * self.options + number]:
                    self.claimed[depth * self.options + number] = 1
                    return number
        return None

    def write(self, depth: int, number: int, score: float, follow: int) -> None:
        with self.lock:
            self.follow[depth * self.options + number] = follow
            self.scores[depth * self.options + number] = score
            wins = score > CERTAIN and number < self.sure
            if self.mates_row.value > DEEPEST and (wins or all(abs(s) > CERTAIN for s in self.row(depth))):
                last_claim = bytes(self.claimed).rindex(1)
                self.mates_row.value = last_claim // self.options + 1


def _third(scores: list[float]) -> int:
    """What an action must beat to be shown."""
    known = sorted((score for score in scores if score == score), reverse=True)
    return round(known[SHOWN - 1]) if len(known) >= SHOWN else -INFINITY


def _work(shared: _Board, options: list[_Option], them: Side, deadline: float) -> None:
    """Score options until the time is up. The ones that end the turn come first in the list."""
    search = _Search(deadline, _Memory(shared.memory))
    ending = sum(not option.spends for option in options)
    order = list(range(len(options)))
    try:
        for depth in range(1, DEEPEST + 1):
            before = shared.row(depth - 1)
            if depth > shared.mates_row.value:
                return
            if depth > 1:
                order.sort(key=lambda n: (n >= ending, -before[n] if before[n] == before[n] else INFINITY))
            # Scores go up and down with whose turn comes last, so the lower of the two is a safe guess.
            guess = min(_third(before[:ending]), _third(shared.row(max(depth - 2, 0))[:ending])) - 30
            while (number := shared.claim(depth, order)) is not None:
                if time.monotonic() > deadline:
                    return
                option, board = options[number], chess.Board(options[number].fen)
                follow = 0
                if depth >= shared.mates_row.value:
                    search.thorough = True
                    turns = shared.turns_to_win(depth)
                    mate = None
                    if number < shared.sure and not option.draws:
                        mate = _shortest_mate(search, board, option, them, turns)
                    old = shared.latest(number, depth)
                    if mate and not (turns and old[0] > mate[0]):
                        old = mate
                    if old[0] == old[0]:
                        shared.write(depth, number, *old)
                        continue
                if option.draws:
                    value = 0
                elif option.spends:
                    value = _spending_score(search, board, option.me, them, depth, before[number])
                    follow = _encoded(search.favourite, option.me)
                else:
                    alpha = max(guess, _third(shared.row(depth)[:ending]))
                    while True:
                        value = -search.score(board, _paid(them), option.me, depth - 1, -INFINITY, -alpha, 1)
                        needed = _third(shared.row(depth)[:ending])
                        if value > alpha or alpha <= needed:
                            break
                        alpha = needed  # The guess was too high.
                    if value <= alpha:
                        value -= 0.001  # That only says "no better than", so rank it below.
                shared.write(depth, number, value, follow)
    except _OutOfTime:
        pass


def _shortest_mate(
    search: _Search, board: chess.Board, option: _Option, them: Side, turns: int | None
) -> tuple[float, int] | None:
    """The score of an option if it wins within this many turns, or if not given, if it loses."""
    low = round(CERTAIN) if turns else -INFINITY
    found, depth, enough = None, 1, turns or DEEPEST
    try:
        # Checks are followed further than the depth, so the first mate found may not be the shortest.
        while depth <= enough:
            if option.spends:
                value = search.score(board, option.me, them, depth, low, INFINITY, 0)
            else:
                value = -search.score(board, _paid(them), option.me, depth - 1, -INFINITY, -low, 1)
            if value > CERTAIN or (value < -CERTAIN and not turns):
                found = value, _encoded(search.favourite, option.me) if option.spends else 0
                enough = MATE - abs(value)
            depth += 1
    except _OutOfTime:
        if not found:
            raise
    return found


def _spending_score(search: _Search, board: chess.Board, me: Side, them: Side, depth: int, before: float) -> float:
    """Look near the previous score first, which is quicker."""
    if before == before and abs(before) < CERTAIN:
        low, high = round(before) - 80, round(before) + 80
        value = search.score(board, me, them, depth, low, high, 0)
        if low < value < high:
            return value
    return search.score(board, me, them, depth, -INFINITY, INFINITY, 0)


@dataclass
class _Found:
    """What is known by now."""

    depth: int = 0  # Up to which every option was judged.
    scores: dict[int, float] | None = None
    follow: dict[int, int] | None = None


def _collect(shared: _Board, found: _Found) -> _Found:
    """Compare options at the same depth, except that a forced mate holds at any depth."""
    now = _Found(found.depth, dict(found.scores or {}), dict(found.follow or {}))
    for depth in range(found.depth + 1, DEEPEST + 1):
        row = shared.row(depth)
        complete = not any(score != score for score in row) and now.depth == depth - 1
        for number, score in enumerate(row):
            is_mate = abs(score) > CERTAIN
            if is_mate or (complete and not abs(now.scores.get(number, 0)) > CERTAIN):
                now.scores[number] = score
                now.follow[number] = shared.follow[depth * shared.options + number]
        if complete:
            now.depth = depth
        elif all(score != score for score in row):
            break
    return now


def answers(
    fen: str, points: dict[str, int], pockets: dict[str, dict[str, int]], positions: list[str], seconds: float,
    workers: int = WORKERS,
) -> Iterator[dict]:  # fmt: skip
    """Judge a position in which the player to move has at least one legal move, better and better.

    Scores are in 1/100 pawn, and `mate` in moves. Both are positive when White is better.
    """
    started = time.monotonic()
    deadline = started + seconds
    board = chess.Board(fen)
    sides = {
        color: (points[key], tuple(sorted(piece for piece, count in pockets[key].items() for _ in range(count))))
        for color, key in ((chess.WHITE, "w"), (chess.BLACK, "b"))
    }
    me, them = sides[board.turn], sides[not board.turn]
    choices = _choices(board, me, positions)
    purchases = _purchases(fen, me)
    options = choices + purchases
    sign = 1 if board.turn == chess.WHITE else -1

    def judged(score: float) -> dict:
        if abs(score) > CERTAIN:
            moves = round(MATE - abs(score) + 1) // 2
            return {"score": None, "mate": sign * (moves if score > 0 else -moves)}
        return {"score": sign * round(score), "mate": None}

    def next_action(found: _Found, number: int) -> dict:
        """What to do with the turn after spending."""
        has = options[number].me
        after = _decoded(found.follow[number], board, has)
        if isinstance(after, chess.Move):
            return {"type": "move", "uci": after.uci()}
        piece, square, left = after
        fee = 0 if board.occupied & chess.BB_SQUARES[square] else EMPTY_SQUARE_FEE
        place = {"type": "place", "piece": piece, "square": chess.square_name(square), "fee": fee}
        return {**place, "buy": left[1] == has[1]}  # Whether to buy that piece as well.

    def answer(found: _Found) -> dict:
        scores = found.scores
        ranked = sorted(
            ((scores[number], option) for number, option in enumerate(choices) if number in scores),
            key=lambda pair: pair[0],
            reverse=True,
        ) or [(_material(board) + _worth(me, True) - _worth(them, False), choices[0])]
        value = ranked[0][0]

        spend, rolls = None, {}
        for number, option in enumerate(purchases, len(choices)):
            if number not in scores:
                continue
            piece = option.action["piece"]
            if option.action["type"] == "buy":
                if scores[number] > value:
                    value, spend = scores[number], {**option.action, "then": next_action(found, number)}
            else:
                rolls[piece] = number
        if len(rolls) == len(ODDS):
            average = sum(ODDS[piece] * max(-LOST, min(LOST, scores[number])) for piece, number in rolls.items())
            if average > value:
                then = {piece: next_action(found, number) for piece, number in rolls.items()}
                value, spend = average, {"type": "roll", "then": then}

        return {
            **judged(value),
            "depth": min(found.depth, shared.mates_row.value - 1),
            "spend": spend,
            "best": [{**option.action, "draws": option.draws, **judged(score)} for score, option in ranked[:SHOWN]],
        }

    context = multiprocessing.get_context("fork" if sys.platform != "win32" else "spawn")
    shared = _Board(context, len(options), sum(option.action["type"] != "roll" for option in options))
    processes = [
        context.Process(target=_work, args=(shared, options, them, deadline), daemon=True) for _ in range(workers)
    ]
    found, given = _collect(shared, _Found()), None
    for process in processes:
        process.start()
    try:
        while running := [process for process in processes if process.is_alive()]:
            running[0].join(0.05)
            found = _collect(shared, found)
            if found.depth >= shared.mates_row.value:
                break
            if found.depth and time.monotonic() - started >= FIRST_ANSWER_SECONDS and (new := answer(found)) != given:
                yield (given := new)
        if any(process.exitcode for process in processes):
            raise RuntimeError("A process of the analysis failed.")
    finally:
        for process in processes:
            process.kill()
            process.join()
    if (last := answer(_collect(shared, found))) != given:
        yield last


def analyse(*args: object, **options: object) -> dict:
    """Only the final answer."""
    for answer in answers(*args, **options):
        pass
    return answer


if __name__ == "__main__":
    if hasattr(os, "nice"):
        os.nice(5)  # The bots play on a clock, so they go first.
    points_worth(0, 0)  # Worked out once here instead of in every process.
    for answer in answers(**json.load(sys.stdin)):
        print(json.dumps(answer), flush=True)
