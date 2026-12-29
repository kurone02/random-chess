"""When the bot rolls, buys or saves. Nothing in here looks at the board.

Two questions are answered, both in 1/100 pawn:

- What are unspent points worth? `points_worth` works it out by planning many turns
  ahead: what they can buy, how long that takes, and that a piece later is worth
  less than a piece now.
- What is the best use of the points right now? `best_spending` compares every order
  of rolling and buying, averaging over what a roll may bring. The caller says how
  good the board gets with each kind of piece.

Prices and odds come from the rules, so the bot follows when those change. The
constants below were tuned by letting bots play each other.
"""

from __future__ import annotations

from functools import lru_cache

from .game import BUY_PRICES, EMPTY_SQUARE_FEE, ROLL_PRICE, ROLL_WEIGHTS

PIECE_VALUE = {"p": 100, "n": 300, "b": 320, "r": 500, "q": 900}
ODDS = {piece: weight / sum(ROLL_WEIGHTS.values()) for piece, weight in ROLL_WEIGHTS.items()}

IN_HAND = 0.75  # A piece in hand keeps most of its value. The rest rewards putting it to work.
EACH_NEXT = 0.9  # Every further piece in hand counts less, because placing takes a turn each.
WAITING = 0.96  # What is left of a gain when it comes one turn later.
PLACING = 30  # What placing a piece gains on average, apart from the piece itself...
ON_EMPTY = 200  # ...and what an empty square adds: the pawn stays, and the spot is often better.
INCOME = ((1, 0.84), (4, 0.12), (6, 0.04))  # Points per turn with captures, and how often.

MOST_POINTS = 60  # More than this counts as this.
MOST_PLANNED = 3  # Pieces in hand that the plan for the future keeps apart.
MOST_IN_HAND = 8  # The bot stops spending when it holds this many pieces.

Hand = tuple[str, ...]  # Sorted piece letters, such as ("b", "n", "n").


def net_value(piece: str) -> int:
    """Without the pawn that a placed piece normally replaces."""
    return PIECE_VALUE[piece] - PIECE_VALUE["p"]


@lru_cache(None)
def hand_worth(hand: Hand) -> float:
    values = sorted((IN_HAND * net_value(piece) for piece in hand), reverse=True)
    return sum(value * EACH_NEXT**index for index, value in enumerate(values))


@lru_cache(None)
def _plan() -> list[list[float]]:
    """Worth of ending a turn, by number of pieces in hand (not counting their own worth) and points."""
    gain = {piece: IN_HAND * net_value(piece) * EACH_NEXT for piece in ODDS}
    purchases = [(ROLL_PRICE, sum(ODDS[piece] * gain[piece] for piece in ODDS))]
    purchases += [(price, gain[piece]) for piece, price in BUY_PRICES.items()]

    later = [[0.0] * (MOST_POINTS + 1) for _ in range(MOST_PLANNED + 1)]
    for _ in range(500):  # Look one turn further each time, until that changes nothing.
        turn: list[list[float]] = [[] for _ in later]
        for held in range(MOST_PLANNED, -1, -1):
            for points in range(MOST_POINTS + 1):
                options = [later[held][points]]
                if held:
                    options.append(later[held - 1][points] + PLACING)
                    if points >= EMPTY_SQUARE_FEE:
                        options.append(later[held - 1][points - EMPTY_SQUARE_FEE] + PLACING + ON_EMPTY)
                if held < MOST_PLANNED:
                    options += [
                        value + turn[held + 1][points - price] for price, value in purchases if points >= price
                    ]
                turn[held].append(max(options))
        new = [
            [
                WAITING * sum(chance * row[min(MOST_POINTS, points + income)] for income, chance in INCOME)
                for points in range(MOST_POINTS + 1)
            ]
            for row in turn
        ]
        # Only differences matter, so measure everything from having nothing.
        new = [[value - new[0][0] for value in row] for row in new]
        change = max(abs(a - b) for old_row, row in zip(later, new) for a, b in zip(old_row, row))
        later = new
        if change < 0.05:
            break
    return later


def points_worth(points: int, held: int) -> float:
    """Worth of ending the turn with these points while holding this many pieces."""
    return _plan()[min(held, MOST_PLANNED)][min(points, MOST_POINTS)]


@lru_cache(None)
def worth_per_point() -> float:
    return (points_worth(21, 0) - points_worth(0, 0)) / 21


def without(hand: Hand, piece: str) -> Hand:
    index = hand.index(piece)
    return hand[:index] + hand[index + 1 :]


def best_spending(board: dict[tuple[str, str], float], points: int, hand: Hand) -> dict | None:
    """The roll or purchase to make now, or None to play on the board instead.

    `board` has the score of the best move as ("move", "") and of the best way to place
    each kind of piece as ("pawn", piece) and ("empty", piece).
    """
    known: dict[tuple[int, Hand], float] = {}

    def play_on(points: int, hand: Hand) -> float:
        best = board["move", ""] + points_worth(points, len(hand)) + hand_worth(hand)
        for piece in set(hand):
            rest = hand_worth(without(hand, piece))
            best = max(best, board["pawn", piece] + points_worth(points, len(hand) - 1) + rest)
            if points >= EMPTY_SQUARE_FEE:
                left = points_worth(points - EMPTY_SQUARE_FEE, len(hand) - 1)
                best = max(best, board["empty", piece] + left + rest)
        return best

    def spend(points: int, hand: Hand) -> list[tuple[float, dict]]:
        if len(hand) >= MOST_IN_HAND:
            return []
        options = [
            (worth(points - price, tuple(sorted((*hand, piece)))), {"type": "buy", "piece": piece})
            for piece, price in BUY_PRICES.items()
            if points >= price
        ]
        if points >= ROLL_PRICE:
            average = sum(
                chance * worth(points - ROLL_PRICE, tuple(sorted((*hand, piece)))) for piece, chance in ODDS.items()
            )
            options.append((average, {"type": "roll"}))
        return options

    def worth(points: int, hand: Hand) -> float:
        if (points, hand) not in known:
            known[points, hand] = max([play_on(points, hand), *(value for value, _ in spend(points, hand))])
        return known[points, hand]

    points = min(points, MOST_POINTS)
    value, action = max(spend(points, hand), key=lambda option: option[0], default=(0, None))
    return action if action and value > play_on(points, hand) else None
