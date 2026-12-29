"""How good each action of a finished match was, in the words that Chess.com made popular.

What counts is how much of the chance to win an action gives away, compared with the best
one. That is fairer than counting pawns: losing one hurts in an even game, and hardly
matters with a queen more. A roll is judged by what it brings on average, because deciding
to roll is up to the player and what comes up is not. That part is shown as luck.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from . import db, engine, matches
from .auth import CurrentUser, required_from_our_pages
from .explore import Action, Spot, game_at, position_view
from .game import Game
from .watch import ANALYSES_AT_ONCE, analyses, finished_steps

SECONDS = 0.5  # For each action.
VERSION = 1  # Of the stored verdicts. Raise it when the engine judges differently, to have them worked out again.

# The most that may be given away of the chance to win.
LIMITS = (("best", 0.01), ("good", 0.05), ("inaccuracy", 0.10), ("mistake", 0.20), ("blunder", 1.0))
GREAT_LEAD = 0.10  # A great move is the only good one: the next best gives away at least this much.
STILL_FINE = 0.5  # A brilliant sacrifice does not leave its player worse off...
ALREADY_WON = 0.95  # ...and was not made with a win at hand anyway.

router = APIRouter(prefix="/api")


def rating(verdict: dict) -> str | None:
    """None if there was no choice. The verdict is described in `cpp/analysis.cpp`."""
    best, played, second = verdict["best"], verdict["played"], verdict["second"]
    lost = best - played
    if verdict["forced"]:
        return None
    if lost <= LIMITS[0][1] and second is not None:
        if verdict["sacrifice"] and played >= STILL_FINE and second < ALREADY_WON:
            return "brilliant"
        if played - second >= GREAT_LEAD and not verdict["obvious"]:
            return "great"
    return next(name for name, limit in LIMITS if lost <= limit)


async def _verdict(game: Game, action: Action, patient: bool = False) -> dict:
    question = engine.question(
        game.fen, game.points, game.pockets, game.positions, SECONDS, played=engine.played(action.model_dump())
    )
    async with analyses.room(patient), aclosing(matches.engine_answers(engine.ANALYSIS, question)) as answers:
        async for answer in answers:
            pass
    return answer["verdict"]


def _shown(verdict: dict) -> dict:
    """The chance that was given away, and for a roll how much it was better than average, both from 0 to 1."""
    return {
        "rating": rating(verdict),
        "lost": max(0.0, verdict["best"] - verdict["played"]),
        "luck": verdict["luck"],
    }


def _stored(code: str) -> dict[int, dict]:
    with db.connect() as connection:
        rows = connection.execute("SELECT number, data FROM verdicts WHERE code = ? AND version = ?", (code, VERSION))
        return {row["number"]: json.loads(row["data"]) for row in rows}


def _store(code: str, number: int, verdict: dict) -> None:
    with db.connect() as connection:
        connection.execute(
            "INSERT OR REPLACE INTO verdicts (code, number, version, data) VALUES (?, ?, ?, ?)",
            (code, number, VERSION, json.dumps(verdict)),
        )


Steps = Annotated[tuple[str, list[dict]], Depends(finished_steps)]


@router.get("/matches/{code}/review")
def stored_review(found: Steps) -> dict[int, dict]:
    """What is known already, by number of the step. Everyone who may see the match may see it."""
    return {number: _shown(verdict) for number, verdict in _stored(found[0]).items()}


_working: dict[tuple[str, int], asyncio.Task[dict]] = {}


async def _work_out(code: str, steps: list[dict], number: int) -> dict:
    action = {name: value for name, value in steps[number]["action"].items() if name in Action.model_fields}
    # Whole matches are rated in the background, which must not cut short what someone is analyzing.
    verdict = await _verdict(game_at(steps, Spot(step=number - 1)), Action(**action), patient=True)
    _store(code, number, verdict)
    return verdict


async def _shared(code: str, steps: list[dict], number: int) -> dict:
    """People who ask about the same match at once share the work. It is finished even if they leave."""
    key = (code, number)
    if key not in _working:
        task = _working[key] = asyncio.create_task(_work_out(code, steps, number))
        task.add_done_callback(lambda _: _working.pop(key, None))
    return await asyncio.shield(_working[key])


@router.post("/matches/{code}/review", dependencies=[Depends(required_from_our_pages)])
async def review(found: Steps, user: CurrentUser, first: Annotated[int, Query(ge=1)] = 1) -> StreamingResponse:
    """Works out what is missing, starting with the step `first`, which is the one being looked at.

    A line per action. They are kept, so this can be left and continued.
    """
    code, steps = found

    async def lines() -> AsyncIterator[str]:
        known = _stored(code)
        for number, verdict in known.items():
            yield json.dumps({"step": number, **_shown(verdict)}) + "\n"
        missing = [number for number in range(1, len(steps)) if number not in known]
        missing.sort(key=lambda number: (number < first, number))
        for start in range(0, len(missing), ANALYSES_AT_ONCE):
            some = missing[start : start + ANALYSES_AT_ONCE]
            verdicts = await asyncio.gather(*(_shared(code, steps, number) for number in some))
            for number, verdict in zip(some, verdicts, strict=True):
                yield json.dumps({"step": number, **_shown(verdict)}) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")


@router.post("/matches/{code}/explore", dependencies=[Depends(required_from_our_pages)])
def explore(found: Steps, spot: Spot, user: CurrentUser) -> dict:
    """The position at the end of a branch, or of the match itself, with everything that is possible there."""
    return position_view(found[1], spot)


@router.post("/matches/{code}/rate", dependencies=[Depends(required_from_our_pages)])
async def rate(found: Steps, spot: Spot, user: CurrentUser) -> dict:
    """How good the last action of a branch is."""
    if not spot.line:
        return {"rating": None, "lost": 0.0, "luck": None}
    game = game_at(found[1], Spot(step=spot.step, line=spot.line[:-1]))
    game_at(found[1], spot)  # Refuses what is not allowed.
    return _shown(await _verdict(game, spot.line[-1]))
