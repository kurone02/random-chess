"""Watching live matches, replaying past ones, and judging positions from either.

Who may see an evaluation:

- Of a finished match, everyone who is signed in.
- Of a live match, only analysts, because it takes both players' secrets into account.
- Never of your own live match against a person. Against a bot it is allowed, but then
  the match stops counting for the leaderboards and only you can see it.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Annotated

import chess
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import analysis, db, matches
from .auth import CurrentUser, optional_user, required_from_our_pages
from .game import Game, legal_moves, position_key

ANALYSIS_SECONDS = 30.0
SHARED_SECONDS = 3.0  # What everyone gets at least when others are waiting for their turn.
ANALYSES_AT_ONCE = max(1, (os.cpu_count() or 1) // (2 * analysis.WORKERS))

router = APIRouter(prefix="/api")


class Analyses:
    """Runs the analysis engine, on one position at a time per user."""

    def __init__(self) -> None:
        self.free = asyncio.Semaphore(ANALYSES_AT_ONCE)
        self.waiting = 0
        self.running: dict[int, asyncio.Task] = {}

    async def _think(self, position: dict, answers: asyncio.Queue) -> None:
        self.waiting += 1
        try:
            await self.free.acquire()
        finally:
            self.waiting -= 1
        try:
            async with aclosing(matches.engine_answers("backend.analysis", position)) as found:
                async for answer in found:
                    answers.put_nowait(answer)
        finally:
            self.free.release()

    async def ask(self, user_id: int, position: dict, request: Request) -> AsyncIterator[dict]:
        """Better and better answers, until the time is up or the user is gone.

        Asking again ends the previous question, as when someone steps through a match quickly.
        """
        if previous := self.running.get(user_id):
            previous.cancel()
        answers: asyncio.Queue[dict | None] = asyncio.Queue()
        task = self.running[user_id] = asyncio.create_task(self._think(position, answers))
        task.add_done_callback(lambda _: answers.put_nowait(None))
        first_at = None
        try:
            while True:
                try:
                    answer = await asyncio.wait_for(answers.get(), 0.5)
                except TimeoutError:
                    if await request.is_disconnected():
                        return
                    if self.waiting and first_at and time.monotonic() - first_at > SHARED_SECONDS:
                        return
                    continue
                if answer is None:
                    if not task.cancelled():
                        task.result()  # Raises what went wrong, if anything.
                    return
                first_at = first_at or time.monotonic()
                yield answer
        finally:
            task.cancel()
            if self.running.get(user_id) is task:
                del self.running[user_id]


analyses = Analyses()


def _visible(connection: sqlite3.Connection, code: str, user: sqlite3.Row | None) -> tuple[sqlite3.Row, str | None]:
    """A match and the color this user has in it. Matches with hints are only there for their player."""
    match = matches.find(connection, code)
    color = matches.color_of(match, user["id"]) if match and user else None
    if match is None or (match["assisted"] and color is None):
        raise HTTPException(404, "There is no match with that code.")
    return match, color


def _players(match: sqlite3.Row) -> dict:
    return {**matches.players(match), "rated": match["bot"] is None}


@router.get("/live")
def live(user: CurrentUser) -> list[dict]:
    """Matches being played now that anyone may watch, latest first."""
    with db.connect() as connection:
        rows = connection.execute(
            matches.SELECT_MATCH + "WHERE status = 'playing' AND NOT assisted ORDER BY created_at DESC LIMIT 100"
        ).fetchall()
    found = []
    for row in rows:
        game = matches.load_game(row)
        found.append(
            {
                "code": row["code"],
                **_players(row),
                "fen": game.fen,
                "move": game.board.fullmove_number,
                "is_player": matches.color_of(row, user["id"]) is not None,
            }
        )
    return found


def _steps(connection: sqlite3.Connection, match: sqlite3.Row) -> list[dict]:
    """Every position of a match. Of matches from before these were kept, only the last one."""
    rows = connection.execute("SELECT data FROM steps WHERE code = ? ORDER BY number", (match["code"],)).fetchall()
    return [json.loads(row["data"]) for row in rows] or [matches.snapshot(matches.load_game(match))]


@router.get("/matches/{code}/replay")
def replay(code: str, user: Annotated[sqlite3.Row | None, Depends(optional_user)]) -> dict:
    """A finished match, including what both players had in hand."""
    with db.connect() as connection:
        match, color = _visible(connection, code, user)
        if match["status"] != "finished":
            raise HTTPException(409, "That match is not finished.")
        steps = _steps(connection, match)
    game = matches.load_game(match)
    return {
        "code": match["code"],
        **_players(match),
        "color": color or "w",
        "winner": game.winner,
        "end_reason": game.end_reason,
        "played_at": (match["finished_at"] or match["created_at"]).replace(" ", "T") + "Z",
        "steps": steps,
    }


class Question(BaseModel):
    step: int | None = Field(default=None, ge=0)  # Which position of a finished match.


def _finished_position(steps: list[dict], number: int) -> dict:
    if number >= len(steps):
        raise HTTPException(404, "That match has no such position.")
    earlier: list[str] = []  # Positions that could still come back, for spotting repetitions.
    for step in steps[: number + 1]:
        action = step.get("action", {}).get("type")
        if action in matches.SPENDING:
            continue
        board = chess.Board(step["fen"])
        if action == "place" or board.halfmove_clock == 0:
            earlier.clear()
        earlier.append(position_key(board))
    step = steps[number]
    return {"fen": step["fen"], "points": step["points"], "pockets": step["pockets"], "positions": earlier}


@router.post("/matches/{code}/analysis", dependencies=[Depends(required_from_our_pages)])
async def analyse(code: str, question: Question, user: CurrentUser, request: Request) -> StreamingResponse:
    """One answer per line, each from looking further ahead than the one before."""
    now_assisted = False
    with db.connect() as connection:
        match, color = _visible(connection, code, user)
        if match["status"] == "finished":
            steps = _steps(connection, match)
            position = _finished_position(steps, len(steps) - 1 if question.step is None else question.step)
        elif match["status"] == "playing":
            if not user["is_analyst"]:
                raise HTTPException(403, "Only analysts can analyze a match that is being played.")
            game: Game = matches.load_game(match)
            if color and not match["bot"]:
                raise HTTPException(403, "You cannot analyze your own match against another player.")
            if color and game.turn != color:
                raise HTTPException(409, "In your own match, analysis is for your own turn.")
            if color and not match["assisted"]:
                connection.execute("UPDATE matches SET assisted = 1 WHERE code = ?", (match["code"],))
                now_assisted = True
            position = {"fen": game.fen, "points": game.points, "pockets": game.pockets, "positions": game.positions}
        else:
            raise HTTPException(409, "There is nothing to analyze in that match.")
    if now_assisted:
        await matches.hub.disconnect_spectators(match["code"], "This match is now private.")
    if next(legal_moves(chess.Board(position["fen"])), None) is None:
        raise HTTPException(409, "The match is over in this position.")
    answers = analyses.ask(user["id"], {**position, "seconds": ANALYSIS_SECONDS}, request)
    first = await anext(answers, None)  # Before that, a proper error is still possible.
    if first is None:
        raise HTTPException(409, "You asked for another analysis in the meantime.")

    async def lines() -> AsyncIterator[str]:
        async with aclosing(answers):
            yield json.dumps(first) + "\n"
            async for answer in answers:
                yield json.dumps(answer) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")
