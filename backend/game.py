"""A game as the server keeps it: the position, what both players have, and their clocks.

What the rules allow and when a game ends is decided in C++, see `cpp/rules.hpp`. Here is
only what is not about the pieces: storage, whose turn it is, drawing lots, resigning and time.
"""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field

from .engine import rules

IllegalAction = rules.IllegalAction  # The player asked for something the rules do not allow.

START_FEN: str = rules.START_FEN
ROLL_PRICE: int = rules.ROLL_PRICE
BUY_PRICES: dict[str, int] = rules.BUY_PRICES
EMPTY_SQUARE_FEE: int = rules.EMPTY_SQUARE_FEE
DEFAULT_MINUTES = 10

_rng = random.SystemRandom()


def _plain(text: str) -> str:
    """Without characters that C++ cannot be given. No name of a move, piece or square has them."""
    return text.encode("ascii", "replace").decode()


@dataclass
class Game:
    fen: str = START_FEN
    points: dict[str, int] = field(default_factory=lambda: dict(rules.START_POINTS))
    pockets: dict[str, dict[str, int]] = field(default_factory=lambda: rules.Game().pockets)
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
        if not self.positions:
            self.positions = [rules.position(self.fen)]

    # -- storage ---------------------------------------------------------

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Game:
        return cls(**data)

    # -- queries ---------------------------------------------------------

    @property
    def turn(self) -> str:
        return self.fen.split()[1]

    @property
    def move_number(self) -> int:
        return int(self.fen.split()[5])

    @property
    def check(self) -> bool:
        return self._rules().check

    @property
    def is_over(self) -> bool:
        return self.end_reason is not None

    def legal_moves(self) -> list[str]:
        """In UCI notation, such as e2e4 or a7a8q."""
        return [] if self.is_over else self._rules().legal_moves()

    def placeable_squares(self) -> list[str]:
        """Own pawns that a piece from the pocket may replace."""
        return [] if self.is_over else self._rules().placeable_squares()

    def empty_squares(self) -> list[str]:
        """Empty squares that the player to move can pay to place a piece on."""
        return [] if self.is_over else self._rules().empty_squares()

    def notation(self, action: dict) -> str:
        """How an action that is possible now is written down, such as Nxe5+, N@e4, $R or 🎲N."""
        target = action.get("uci") or action.get("square") or ""
        return self._rules().notation(action["type"], action.get("piece") or "", target)

    # -- actions ---------------------------------------------------------

    def move(self, color: str, uci: str) -> None:
        game = self._rules_for(color)
        game.move(_plain(uci))
        self._update(game, [uci[:2], uci[2:4]])

    def roll(self, color: str, piece: str | None = None) -> str:
        """Buy a random piece. This does not use up the turn. Only for trying things out can it be chosen."""
        game = self._rules_for(color)
        game.check_roll()
        if piece is None:
            piece = _rng.choices(list(rules.ROLL_WEIGHTS), weights=list(rules.ROLL_WEIGHTS.values()))[0]
        game.roll(_plain(piece))
        self._update(game, self.last_move)
        return piece

    def buy(self, color: str, piece: str) -> None:
        """Buy a piece of your choice. This does not use up the turn."""
        game = self._rules_for(color)
        game.buy(_plain(piece))
        self._update(game, self.last_move)

    def place(self, color: str, piece: str, square: str) -> None:
        """Put a piece from your pocket on one of your pawns, or pay to use an empty square."""
        game = self._rules_for(color)
        game.place(_plain(piece), _plain(square))
        self._update(game, [square])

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
        opponent = "b" if self.turn == "w" else "w"
        if self._rules().cannot_mate(opponent):
            self.end_reason = "timeout vs insufficient material"
        else:
            self.winner = opponent
            self.end_reason = "timeout"
        return True

    # -- internals -------------------------------------------------------

    def _rules(self) -> rules.Game:
        return rules.Game(self.fen, self.points, self.pockets, self.positions)

    def _rules_for(self, color: str) -> rules.Game:
        """To act on. Nothing changes here until `_update`, so a refused action leaves no trace."""
        if self.is_over:
            raise IllegalAction("The game is over.")
        if color != self.turn:
            raise IllegalAction("It is not your turn.")
        return self._rules()

    def _update(self, game: rules.Game, last_move: list[str]) -> None:
        self.fen, self.positions = game.fen, game.positions
        self.points, self.pockets = game.points, game.pockets
        self.winner, self.end_reason = game.winner, game.end_reason
        self.last_move = last_move
