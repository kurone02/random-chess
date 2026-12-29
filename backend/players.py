"""Leaderboards and player profiles. All public, except that matches with hints are only shown to their player."""

from __future__ import annotations

import sqlite3
from typing import Annotated, Literal, get_args

from fastapi import APIRouter, Depends, HTTPException, Query

from . import db
from .auth import optional_user

LISTED = 100
HISTORY_PAGE = 20
RANKED_AFTER = 5  # Games against a bot before a score counts, so that one lucky win does not lead forever.
BotLevel = Literal["easy", "medium", "hard", "impossible"]
BOT_LEVELS = get_args(BotLevel)

# One row per finished bot match without hints, from the view of the player.
BOT_RESULTS = """
SELECT COALESCE(white_id, black_id) AS user_id, bot,
       json_extract(game, '$.winner') = CASE WHEN white_id IS NULL THEN 'b' ELSE 'w' END AS won
FROM matches WHERE bot IS NOT NULL AND status = 'finished' AND NOT assisted
"""
BOT_COUNTS = "SUM(won IS 1) AS wins, SUM(won IS NULL) AS draws, SUM(won IS 0) AS losses, COUNT(*) AS games"

router = APIRouter(prefix="/api")


def _with_score(row: sqlite3.Row) -> dict:
    """A win is 1 point and a draw half a point. The score is points per game."""
    points = row["wins"] + row["draws"] / 2
    return {**dict(row), "points": points, "score": points / row["games"], "ranked": row["games"] >= RANKED_AFTER}


@router.get("/leaderboard")
def leaderboard(category: Literal["rated"] | BotLevel = "rated") -> list[dict]:
    with db.connect() as connection:
        if category == "rated":
            rows = connection.execute(
                "SELECT username, elo, wins, losses, draws FROM users"
                " WHERE wins + losses + draws > 0 ORDER BY elo DESC, username LIMIT ?",
                (LISTED,),
            ).fetchall()
            return [{**dict(row), "elo": round(row["elo"])} for row in rows]
        rows = connection.execute(
            # Users have wins, draws and losses too, for rated matches, so name the table each time.
            "SELECT username, record.wins, record.draws, record.losses, record.games"
            f" FROM (SELECT user_id, {BOT_COUNTS} FROM ({BOT_RESULTS}) WHERE bot = ? GROUP BY user_id) AS record"
            " JOIN users ON users.id = record.user_id"
            " ORDER BY record.games >= ? DESC, (record.wins + record.draws / 2.0) / record.games DESC,"
            " record.games DESC, username LIMIT ?",
            (category, RANKED_AFTER, LISTED),
        ).fetchall()
    return [_with_score(row) for row in rows]


def _find(connection: sqlite3.Connection, username: str) -> sqlite3.Row:
    user = connection.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if user is None:
        raise HTTPException(404, "There is no player with that name.")
    return user


@router.get("/players/{username}")
def profile(username: str) -> dict:
    with db.connect() as connection:
        user = _find(connection, username)
        games = user["wins"] + user["draws"] + user["losses"]
        better = connection.execute(
            "SELECT COUNT(*) FROM users WHERE wins + losses + draws > 0 AND elo > ?", (user["elo"],)
        ).fetchone()[0]
        bots = connection.execute(
            f"SELECT bot, {BOT_COUNTS} FROM ({BOT_RESULTS}) WHERE user_id = ? GROUP BY bot", (user["id"],)
        ).fetchall()
    against = {row["bot"]: _with_score(row) for row in bots}
    return {
        "username": user["username"],
        "elo": round(user["elo"]),
        "rank": better + 1 if games else None,
        "games": games,
        "wins": user["wins"],
        "draws": user["draws"],
        "losses": user["losses"],
        "bots": [against[level] for level in BOT_LEVELS if level in against],
    }


@router.get("/players/{username}/matches")
def history(
    username: str,
    viewer: Annotated[sqlite3.Row | None, Depends(optional_user)],
    skip: int = Query(default=0, ge=0),
) -> dict:
    """Finished matches, latest first. Only the player sees the ones where they used hints."""
    with db.connect() as connection:
        user = _find(connection, username)
        own = viewer is not None and viewer["id"] == user["id"]
        rows = connection.execute(
            "SELECT code, bot, assisted, white_id, white_change, json_extract(game, '$.winner') AS winner,"
            " json_extract(game, '$.end_reason') AS end_reason, COALESCE(finished_at, created_at) AS played_at,"
            " (SELECT username FROM users WHERE id = CASE WHEN white_id = :id THEN black_id ELSE white_id END)"
            "   AS opponent"
            " FROM matches WHERE :id IN (white_id, black_id) AND status = 'finished' AND (:own OR NOT assisted)"
            " ORDER BY played_at DESC, matches.rowid DESC LIMIT :most OFFSET :skip",
            {"id": user["id"], "own": own, "most": HISTORY_PAGE + 1, "skip": skip},
        ).fetchall()
    matches = []
    for row in rows[:HISTORY_PAGE]:
        color = "w" if row["white_id"] == user["id"] else "b"
        change = row["white_change"]
        matches.append(
            {
                "code": row["code"],
                "color": color,
                "opponent": row["opponent"],
                "bot": row["bot"],
                "assisted": bool(row["assisted"]),
                "result": "draw" if row["winner"] is None else "win" if row["winner"] == color else "loss",
                "end_reason": row["end_reason"],
                "rating_change": None if change is None else round(change if color == "w" else -change),
                "played_at": row["played_at"].replace(" ", "T") + "Z",
            }
        )
    return {"matches": matches, "more": len(rows) > HISTORY_PAGE}
