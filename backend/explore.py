"""Any position of a finished match, and what could have been played from there instead.

The browser keeps the branches. The server only follows one from the match to its end, so
it does not have to remember or trust anything.
"""

from __future__ import annotations

from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from .engine import rules
from .game import Game, IllegalAction
from .matches import SPENDING, choices, snapshot

LONGEST_LINE = 300


class Action(BaseModel):
    type: Literal["move", "place", "buy", "roll"]
    uci: str = Field(default="", max_length=5)
    piece: str = Field(default="", max_length=1)  # Of a roll: what it is supposed to bring.
    square: str = Field(default="", max_length=2)


class Spot(BaseModel):
    step: int | None = Field(default=None, ge=0)  # Which position of the match. None is the last one.
    line: list[Action] = Field(default=[], max_length=LONGEST_LINE)  # What is played from there.


def game_at(steps: list[dict], spot: Spot) -> Game:
    number = len(steps) - 1 if spot.step is None else spot.step
    if number >= len(steps):
        raise HTTPException(404, "That match has no such position.")
    earlier: list[str] = []  # Positions that could still come back, for spotting repetitions.
    for step in steps[: number + 1]:
        action = step.get("action", {}).get("type")
        if action in SPENDING:
            continue
        if action and rules.is_final(action, step["fen"]):
            earlier.clear()
        earlier.append(rules.position(step["fen"]))
    step = steps[number]
    game = Game(step["fen"], dict(step["points"]), step["pockets"], earlier, step["last_move"])
    for action in spot.line:
        play(game, action)
    return game


def play(game: Game, action: Action) -> None:
    color = game.turn
    try:
        if not game.legal_moves():
            raise IllegalAction("The game is over in this position.")
        if action.type == "move":
            game.move(color, action.uci)
        elif action.type == "place":
            game.place(color, action.piece, action.square)
        elif action.type == "buy":
            game.buy(color, action.piece)
        else:
            game.roll(color, action.piece)
    except IllegalAction as error:
        raise HTTPException(409, str(error)) from None


def position_view(steps: list[dict], spot: Spot) -> dict:
    """The end of a branch: what a replay shows of a position, how it was reached, and what is possible there."""
    game = game_at(steps, Spot(step=spot.step, line=spot.line[:-1]))
    reached = {}
    if spot.line:
        action = spot.line[-1]
        reached = {"by": game.turn, "action": {**action.model_dump(exclude_defaults=True), "type": action.type}}
        before = Game.from_dict(game.to_dict())
        play(game, action)
        reached["action"]["notation"] = before.notation(reached["action"])
    return {
        **snapshot(game),
        **reached,
        "turn": game.turn,
        "winner": game.winner,
        "end_reason": game.end_reason,
        **choices(game),
    }


def with_notation(steps: list[dict]) -> list[dict]:
    written = [steps[0]]
    for before, step in zip(steps, steps[1:], strict=False):
        notation = Game(before["fen"], before["points"], before["pockets"]).notation(step["action"])
        written.append({**step, "action": {**step["action"], "notation": notation}})
    return written
