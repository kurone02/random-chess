"""Creating, joining and playing matches."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import sqlite3
import time
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import aclosing
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, model_validator
from starlette.concurrency import run_in_threadpool

from . import db, engine
from .auth import COOKIE, CurrentUser, optional_user, user_for_token
from .game import BUY_PRICES, DEFAULT_MINUTES, EMPTY_SQUARE_FEE, ROLL_PRICE, Game, IllegalAction
from .players import BotLevel

ELO_K = 32
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # No look-alikes such as 0/O or 1/I/L.
CODE_LENGTH = 6
BOT_SECONDS = 1.0  # The longest a bot thinks about one action.
BOT_PAUSE = 0.6  # The shortest, so that you can follow what it does.
PLAYERS = ("w", "b")
REFUSED = 4403  # Closes a socket for good: the browser does not try again.
SPENDING = ("roll", "buy")  # Actions that do not end the turn and that the opponent must not notice.
BOTS_AT_ONCE = max(1, (os.cpu_count() or 2) // 2)  # On one processor core each. Analysis needs some too.

logger = logging.getLogger("uvicorn.error")

SELECT_MATCH = """
SELECT matches.*,
       white.username AS white_name, white.elo AS white_elo,
       black.username AS black_name, black.elo AS black_elo
FROM matches
LEFT JOIN users AS white ON white.id = matches.white_id
LEFT JOIN users AS black ON black.id = matches.black_id
"""

router = APIRouter(prefix="/api")


class NewMatch(BaseModel):
    minutes: int = Field(default=DEFAULT_MINUTES, ge=1, le=180)
    bot: BotLevel | None = None
    color: Literal["w", "b"] = "w"

    @model_validator(mode="after")
    def _host_is_white(self) -> NewMatch:
        if self.color == "b" and not self.bot:
            raise ValueError("Playing Black is only possible against a bot.")
        return self


# -- storage -----------------------------------------------------------------


def find(connection: sqlite3.Connection, code: str) -> sqlite3.Row | None:
    return connection.execute(SELECT_MATCH + "WHERE code = ?", (code.upper(),)).fetchone()


def active_code(connection: sqlite3.Connection, user_id: int) -> str | None:
    row = connection.execute(
        "SELECT code FROM matches WHERE status IN ('waiting', 'playing') AND ? IN (white_id, black_id)",
        (user_id,),
    ).fetchone()
    return row["code"] if row else None


def _require_free(connection: sqlite3.Connection, user_id: int) -> None:
    if active_code(connection, user_id):
        raise HTTPException(409, "You are already in a match.")


def color_of(match: sqlite3.Row, user_id: int) -> str | None:
    return {match["white_id"]: "w", match["black_id"]: "b"}.get(user_id)


def _bot_color(match: sqlite3.Row) -> str | None:
    """The bot has the color that no user has."""
    if not match["bot"]:
        return None
    return "w" if match["white_id"] is None else "b"


def _record_result(connection: sqlite3.Connection, match: sqlite3.Row, winner: str | None) -> None:
    white_score = {"w": 1.0, "b": 0.0, None: 0.5}[winner]
    expected = 1 / (1 + 10 ** ((match["black_elo"] - match["white_elo"]) / 400))
    change = ELO_K * (white_score - expected)
    connection.execute("UPDATE matches SET white_change = ? WHERE code = ?", (change, match["code"]))
    for user_id, score, delta in (
        (match["white_id"], white_score, change),
        (match["black_id"], 1 - white_score, -change),
    ):
        connection.execute(
            "UPDATE users SET elo = elo + ?, wins = wins + ?, losses = losses + ?, draws = draws + ?"
            " WHERE id = ?",
            (delta, score == 1, score == 0, score == 0.5, user_id),
        )


def load_game(match: sqlite3.Row) -> Game:
    return Game.from_dict(json.loads(match["game"]))


def _save_game(connection: sqlite3.Connection, match: sqlite3.Row, game: Game) -> None:
    connection.execute(
        "UPDATE matches SET game = ?, status = ? WHERE code = ?",
        (json.dumps(game.to_dict()), "finished" if game.is_over else "playing", match["code"]),
    )
    if game.is_over:
        connection.execute("UPDATE matches SET finished_at = CURRENT_TIMESTAMP WHERE code = ?", (match["code"],))
    if game.is_over and not match["bot"]:
        _record_result(connection, match, game.winner)


def snapshot(game: Game) -> dict:
    """What a replay shows of one position."""
    return {
        "fen": game.fen,
        "last_move": list(game.last_move),
        "check": game.check,
        "points": dict(game.points),
        "pockets": {color: dict(pocket) for color, pocket in game.pockets.items()},
        "seconds": game.clock and dict(game.clock),
    }


def _keep_step(connection: sqlite3.Connection, code: str, before: dict, after: dict) -> None:
    """Add to the replay. It begins with the position before the first action."""
    count = connection.execute("SELECT COUNT(*) FROM steps WHERE code = ?", (code,)).fetchone()[0]
    for number, step in enumerate([after] if count else [before, after], count):
        connection.execute("INSERT INTO steps (code, number, data) VALUES (?, ?, ?)", (code, number, json.dumps(step)))


def act(code: str, color: str, action: dict) -> dict:
    """Apply one player action in a single transaction. Returns what to tell that player."""
    reply = {}
    with db.connect() as connection:
        match = find(connection, code)
        kind = action.get("type")

        if kind == "cancel":
            if match["status"] != "waiting":
                raise IllegalAction("The match has already started.")
            connection.execute("UPDATE matches SET status = 'cancelled' WHERE code = ?", (match["code"],))
            return reply
        if match["status"] != "playing":
            raise IllegalAction("The match is not being played.")

        now = time.time()
        game = load_game(match)
        if game.end_if_out_of_time(now):
            _save_game(connection, match, game)
            return reply  # Too late: the time ran out before this action arrived.

        before = snapshot(game)
        # Spending points does not end the turn, so it leaves the clock running.
        # Nothing is saved if the action turns out to be illegal.
        if kind not in SPENDING:
            game.stop_clock(now)
        if kind == "move":
            game.move(color, str(action.get("uci")))
        elif kind == "roll":
            reply = {"type": "rolled", "piece": game.roll(color)}
        elif kind == "buy":
            game.buy(color, str(action.get("piece")))
            reply = {"type": "bought", "piece": action["piece"]}
        elif kind == "place":
            game.place(color, str(action.get("piece")), str(action.get("square")))
        elif kind == "resign":
            game.resign(color)
        else:
            raise IllegalAction("Unknown action.")

        if kind not in SPENDING:
            game.start_clock(now)
        if kind != "resign":
            done = {"type": kind}
            if kind == "move":
                done["uci"] = action["uci"]
            else:
                done["piece"] = reply["piece"] if kind == "roll" else action["piece"]
            if kind == "place":
                done["square"] = action["square"]
            _keep_step(connection, match["code"], before, {**snapshot(game), "by": color, "action": done})
        _save_game(connection, match, game)
    return reply


def players(match: sqlite3.Row) -> dict:
    found = {
        side: match[f"{side}_name"] and {"username": match[f"{side}_name"], "elo": round(match[f"{side}_elo"])}
        for side in ("white", "black")
    }
    if bot := _bot_color(match):
        found["white" if bot == "w" else "black"] = {"username": f"{match['bot'].capitalize()} bot", "elo": None}
    return found


def choices(game: Game, may_act: bool = True) -> dict:
    """What the player to move can do, and what it costs."""
    return {
        "roll_price": ROLL_PRICE,
        "buy_prices": BUY_PRICES,
        "empty_square_fee": EMPTY_SQUARE_FEE,
        "legal_moves": game.legal_moves() if may_act else [],
        "placeable": game.placeable_squares() if may_act else [],
        "empty_squares": game.empty_squares() if may_act else [],
    }


def view(match: sqlite3.Row, seat: str) -> dict:
    """What someone may see. The points and pockets of a player stay private, except to analysts."""
    now = time.time()
    game = load_game(match)
    seen = {
        "type": "state",
        "code": match["code"],
        "status": match["status"],
        **players(match),
        "rated": match["bot"] is None,
        "fen": game.fen,
        "turn": game.turn,
        "check": game.check,
        "last_move": game.last_move,
        "seconds_left": game.clock and {side: game.time_left(side, now) for side in PLAYERS},
        "winner": game.winner,
        "end_reason": game.end_reason,
    }
    if seat == "spectator":
        return seen
    if seat == "analyst":
        return {**seen, "both": {"points": game.points, "pockets": game.pockets}}
    my_turn = match["status"] == "playing" and game.turn == seat
    return {
        **seen,
        "color": seat,
        "points": game.points[seat],
        "pocket": game.pockets[seat],
        **choices(game, my_turn),
    }


# -- live updates ------------------------------------------------------------


class Hub:
    """Open sockets per match. Lives in memory, so the server runs as one process.

    A seat is "w" or "b" for a player, "spectator", or "analyst" for a spectator who may see
    what both players have in hand.
    """

    def __init__(self) -> None:
        self.sockets: dict[str, dict[WebSocket, tuple[str, int]]] = defaultdict(dict)  # Seat and user id.
        self.sending: set[asyncio.Task] = set()

    def add(self, code: str, socket: WebSocket, seat: str, user_id: int) -> None:
        self.sockets[code][socket] = (seat, user_id)

    def remove(self, code: str, socket: WebSocket) -> None:
        self.sockets[code].pop(socket, None)
        if not self.sockets[code]:
            del self.sockets[code]

    async def broadcast(self, code: str, only: str | None = None) -> None:
        """Send everyone their view, or after a roll or purchase only those who may know of it."""
        for socket, (seat, _) in list(self.sockets.get(code, {}).items()):
            if only not in (None, seat) and seat != "analyst":
                continue
            if seat in PLAYERS:
                await self._send(code, socket, seat)
            else:  # The players never wait for a spectator with a slow connection.
                task = asyncio.create_task(self._send(code, socket, seat))
                self.sending.add(task)
                task.add_done_callback(self.sending.discard)

    async def _send(self, code: str, socket: WebSocket, seat: str) -> None:
        # Read again for each socket: sending can pause here while another action
        # is played, and an older state must never follow a newer one.
        with db.connect() as connection:
            match = find(connection, code)
        try:
            await socket.send_json(view(match, seat))
        except (WebSocketDisconnect, RuntimeError):
            pass  # That socket is closing; its own handler removes it.

    async def disconnect_user(self, user_id: int, reason: str = "You were signed out.") -> None:
        await self._disconnect(
            [socket for sockets in self.sockets.values() for socket, (_, user) in sockets.items() if user == user_id],
            reason,
        )

    async def disconnect_spectators(self, code: str, reason: str) -> None:
        sockets = self.sockets.get(code, {})
        await self._disconnect([socket for socket, (seat, _) in sockets.items() if seat not in PLAYERS], reason)

    async def _disconnect(self, sockets: list[WebSocket], reason: str) -> None:
        for socket in sockets:
            try:
                await socket.close(code=REFUSED, reason=reason)
            except (WebSocketDisconnect, RuntimeError):
                pass  # It was closing already.


hub = Hub()


class Timekeeper:
    """Ends matches when a clock runs out, even if neither player is connected."""

    def __init__(self) -> None:
        self.timers: dict[str, asyncio.Task] = {}

    def watch(self, code: str) -> None:
        """Call after anything that starts, switches or stops the clock."""
        self.forget(code)
        with db.connect() as connection:
            match = find(connection, code)
        game = load_game(match)
        if match["status"] == "playing" and game.turn_started is not None:
            seconds = game.time_left(game.turn, time.time())
            self.timers[code] = asyncio.create_task(self._expire(code, seconds))

    def forget(self, code: str) -> None:
        if timer := self.timers.pop(code, None):
            timer.cancel()

    async def _expire(self, code: str, seconds: float) -> None:
        ended = False
        while not ended:
            await asyncio.sleep(seconds)
            with db.connect() as connection:
                match = find(connection, code)
                if match["status"] != "playing":
                    break
                game = load_game(match)
                now = time.time()
                if ended := game.end_if_out_of_time(now):
                    _save_game(connection, match, game)
                else:
                    seconds = game.time_left(game.turn, now) + 0.01
        # Done with the timer: from here on, forget() must not cancel the broadcast.
        self.timers.pop(code, None)
        await hub.broadcast(code)

    def stop_all(self) -> None:
        for code in list(self.timers):
            self.forget(code)


timekeeper = Timekeeper()


async def engine_answers(program: Path, question: str) -> AsyncIterator[dict]:
    """Let a separate process think about a position. It may give better answers as it goes."""
    process = await asyncio.create_subprocess_exec(
        program,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        start_new_session=True,  # Ctrl+C is for the server, not for the engine.
    )
    try:
        process.stdin.write(question.encode())
        process.stdin.close()
        async for line in process.stdout:
            yield json.loads(line)
        await process.wait()
    finally:
        if process.returncode is None:
            process.kill()
    if process.returncode:
        raise RuntimeError(f"{program.name} ended with code {process.returncode}")


async def bot_action(position: dict) -> dict:
    """What a bot does. The position only has what the bot may know, and the level to play at."""
    question = engine.bot_question(**position, seed=secrets.randbits(32))
    async with aclosing(engine_answers(engine.BOT, question)) as answers:
        async for action in answers:
            pass
    return action


class Bots:
    """Plays the bot's side in bot matches.

    Each turn is thought out in its own short-lived process. That keeps the server
    responsive, and leaves nothing behind however the server is stopped.
    """

    def __init__(self) -> None:
        self.free = asyncio.Semaphore(BOTS_AT_ONCE)
        self.turns: dict[str, asyncio.Task] = {}

    def wake(self, code: str) -> None:
        """Call after anything that may have made it the bot's turn."""
        if code in self.turns:
            return
        with db.connect() as connection:
            match = find(connection, code)
        if match["status"] == "playing" and load_game(match).turn == _bot_color(match):
            self.turns[code] = asyncio.create_task(self._play(code))

    async def _play(self, code: str) -> None:
        try:
            started = time.monotonic()
            while True:
                with db.connect() as connection:
                    match = find(connection, code)
                color = _bot_color(match)
                game = load_game(match)
                left = game.time_left(color, time.time())
                seconds = BOT_SECONDS if left is None else min(BOT_SECONDS, left / 20)
                async with self.free:
                    action = await bot_action(
                        {
                            "fen": game.fen,
                            "pocket": game.pockets[color],
                            "points": game.points[color],
                            "positions": game.positions,
                            "level": match["bot"],
                            "seconds": seconds,
                        }
                    )
                if action["type"] not in SPENDING:
                    break
                act(code, color, action)  # Then think again with the new piece.
            await asyncio.sleep(started + min(BOT_PAUSE, seconds) - time.monotonic())
            act(code, color, action)
        except IllegalAction:
            pass  # The match ended while the bot was thinking.
        except Exception:
            logger.exception("The bot failed in match %s. It will lose on time.", code)
            return
        finally:
            del self.turns[code]
        await after_action(code)

    async def stop_all(self) -> None:
        turns = list(self.turns.values())
        for turn in turns:
            turn.cancel()
        await asyncio.gather(*turns, return_exceptions=True)


bots = Bots()


async def after_action(code: str, only: str | None = None) -> None:
    """Bring the clock, the bot and the players' screens up to date with the stored match."""
    timekeeper.watch(code)
    bots.wake(code)
    await hub.broadcast(code, only)


async def cancel(code: str) -> bool:
    """End an open match without a winner and without changing ratings."""
    code = code.upper()
    with db.connect() as connection:
        cancelled = connection.execute(
            "UPDATE matches SET status = 'cancelled' WHERE code = ? AND status IN ('waiting', 'playing')", (code,)
        ).rowcount
    if cancelled:
        await after_action(code)
    return bool(cancelled)


def resume_all() -> None:
    """After a restart, continue every match without charging the clocks for the downtime."""
    with db.connect() as connection:
        matches = connection.execute(SELECT_MATCH + "WHERE status = 'playing'").fetchall()
        for match in matches:
            game = load_game(match)
            game.start_clock(time.time())
            _save_game(connection, match, game)
    for match in matches:
        timekeeper.watch(match["code"])
        bots.wake(match["code"])


async def stop_all() -> None:
    timekeeper.stop_all()
    await bots.stop_all()


# -- routes ------------------------------------------------------------------


@router.get("/me")
def me(user: Annotated[sqlite3.Row | None, Depends(optional_user)]) -> dict | None:
    if user is None:
        return None
    with db.connect() as connection:
        active = active_code(connection, user["id"])
    return {
        "username": user["username"],
        "elo": round(user["elo"]),
        "wins": user["wins"],
        "losses": user["losses"],
        "draws": user["draws"],
        "active_match": active,
        "is_admin": bool(user["is_admin"]),
        "is_analyst": bool(user["is_analyst"]),
        "password_is_temporary": bool(user["password_is_temporary"]),
    }


@router.post("/matches", status_code=201)
async def create_match(user: CurrentUser, options: NewMatch = NewMatch()) -> dict:
    seconds = options.minutes * 60.0
    game = Game(clock={"w": seconds, "b": seconds})
    if options.bot:
        game.start_clock(time.time())
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    with db.connect() as connection:
        _require_free(connection, user["id"])
        connection.execute(
            "INSERT INTO matches (code, white_id, black_id, game, bot, status) VALUES (?, ?, ?, ?, ?, ?)",
            (
                code,
                user["id"] if options.color == "w" else None,
                user["id"] if options.color == "b" else None,
                json.dumps(game.to_dict()),
                options.bot,
                "playing" if options.bot else "waiting",
            ),
        )
    await after_action(code)
    return {"code": code}


@router.get("/matches/{code}")
def match_info(code: str, user: CurrentUser) -> dict:
    with db.connect() as connection:
        match = find(connection, code)
    is_player = match is not None and color_of(match, user["id"]) is not None
    if match is None or (match["assisted"] and not is_player):
        raise HTTPException(404, "There is no match with that code.")
    return {
        "code": match["code"],
        "status": match["status"],
        "host": match["white_name"],
        "seconds_each": (clock := load_game(match).clock) and clock["w"],
        "is_player": is_player,
    }


@router.post("/matches/{code}/join")
async def join_match(code: str, user: CurrentUser) -> dict:
    with db.connect() as connection:
        match = find(connection, code)
        if match is None:
            raise HTTPException(404, "There is no match with that code.")
        if color_of(match, user["id"]) is None:
            _require_free(connection, user["id"])
            if match["status"] != "waiting":
                raise HTTPException(409, "That match is no longer open.")
            game = load_game(match)
            game.start_clock(time.time())
            connection.execute(
                "UPDATE matches SET black_id = ?, status = 'playing', game = ? WHERE code = ?",
                (user["id"], json.dumps(game.to_dict()), match["code"]),
            )
    await after_action(match["code"])
    return {"code": match["code"]}


@router.websocket("/matches/{code}/ws")
async def play(socket: WebSocket, code: str) -> None:
    """For the players, and for everyone else who is signed in to watch."""
    user = await run_in_threadpool(user_for_token, socket.cookies.get(COOKIE))
    with db.connect() as connection:
        match = find(connection, code)
    seat = color_of(match, user["id"]) if user and match else None
    await socket.accept()
    if seat is None:
        if not user or not match or match["assisted"] or match["status"] not in ("playing", "finished"):
            await socket.close(code=REFUSED, reason="You cannot watch this match.")
            return
        seat = "analyst" if user["is_analyst"] else "spectator"

    code = match["code"]
    hub.add(code, socket, seat, user["id"])
    try:
        with db.connect() as connection:
            match = find(connection, code)
        await socket.send_json(view(match, seat))
        while True:
            try:
                action = json.loads(await socket.receive_text())
                if not isinstance(action, dict):
                    raise ValueError
                if seat not in PLAYERS:
                    raise IllegalAction("You are only watching.")
                reply = act(code, seat, action)
            except ValueError:
                await socket.send_json({"type": "error", "message": "Malformed message."})
            except IllegalAction as error:
                await socket.send_json({"type": "error", "message": str(error)})
            else:
                if reply:
                    await socket.send_json(reply)
                # The opponent must not notice a roll or purchase, not even as an update without news.
                await after_action(code, only=seat if reply else None)
    except WebSocketDisconnect:
        pass
    finally:
        hub.remove(code, socket)
