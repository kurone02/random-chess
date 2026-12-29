"""What administrators can see and do. Who is one is decided on the server, with admin.py."""

from __future__ import annotations

import json
import logging
import secrets
import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from . import db, matches
from .auth import CurrentUser, hash_password, required_from_our_pages, set_password, sign_out_everywhere

LISTED = 50

logger = logging.getLogger("uvicorn.error")


def required_admin(user: CurrentUser, request: Request) -> sqlite3.Row:
    if not user["is_admin"]:
        raise HTTPException(403, "Only administrators can do that.")
    if request.method != "GET":
        required_from_our_pages(request)
    return user


Admin = Annotated[sqlite3.Row, Depends(required_admin)]
router = APIRouter(prefix="/api/admin", dependencies=[Depends(required_admin)])


@router.get("/overview")
def overview() -> dict:
    with db.connect() as connection:
        users = connection.execute("SELECT COUNT(*) AS users, COALESCE(SUM(blocked), 0) AS blocked FROM users")
        counts = connection.execute(
            "SELECT COALESCE(SUM(status = 'playing'), 0) AS playing, COALESCE(SUM(status = 'waiting'), 0) AS waiting,"
            " COALESCE(SUM(date(created_at, 'localtime') = date('now', 'localtime')), 0) AS today FROM matches"
        )
        return {**dict(users.fetchone()), **dict(counts.fetchone())}


@router.get("/users")
def list_users(search: str = "") -> list[dict]:
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT username, elo, wins, losses, draws, is_admin, is_analyst, blocked,"
            " (SELECT code FROM matches WHERE status IN ('waiting', 'playing')"
            "  AND users.id IN (white_id, black_id)) AS active_match"
            " FROM users WHERE instr(lower(username), lower(?)) ORDER BY id DESC LIMIT ?",
            (search.strip(), LISTED),
        ).fetchall()
    flags = ("is_admin", "is_analyst", "blocked")
    return [{**dict(row), "elo": round(row["elo"]), **{flag: bool(row[flag]) for flag in flags}} for row in rows]


def _target(connection: sqlite3.Connection, username: str) -> sqlite3.Row:
    user = connection.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if user is None:
        raise HTTPException(404, "There is no user with that name.")
    if user["is_admin"]:
        raise HTTPException(409, "Administrator accounts can only be changed on the server, with admin.py.")
    return user


@router.post("/users/{username}/reset-password")
async def reset_password(username: str, admin: Admin) -> dict:
    password = secrets.token_urlsafe(9)
    password_hash = await run_in_threadpool(hash_password, password)
    with db.connect() as connection:
        user = _target(connection, username)
        set_password(connection, user["id"], password_hash, temporary=True)
    await matches.hub.disconnect_user(user["id"])
    logger.info("Admin %s reset the password of %s.", admin["username"], user["username"])
    return {"password": password}


@router.post("/users/{username}/sign-out", status_code=204)
async def sign_out(username: str, admin: Admin) -> None:
    with db.connect() as connection:
        user = _target(connection, username)
        sign_out_everywhere(connection, user["id"])
    await matches.hub.disconnect_user(user["id"])
    logger.info("Admin %s signed out %s everywhere.", admin["username"], user["username"])


@router.post("/users/{username}/block", status_code=204)
async def block(username: str, admin: Admin) -> None:
    with db.connect() as connection:
        user = _target(connection, username)
        connection.execute("UPDATE users SET blocked = 1 WHERE id = ?", (user["id"],))
        sign_out_everywhere(connection, user["id"])
        code = matches.active_code(connection, user["id"])
    await matches.hub.disconnect_user(user["id"])
    if code:
        await matches.cancel(code)
    logger.info("Admin %s blocked %s.", admin["username"], user["username"])


@router.post("/users/{username}/unblock", status_code=204)
def unblock(username: str, admin: Admin) -> None:
    with db.connect() as connection:
        user = _target(connection, username)
        connection.execute("UPDATE users SET blocked = 0 WHERE id = ?", (user["id"],))
    logger.info("Admin %s unblocked %s.", admin["username"], user["username"])


async def _set_analyst(username: str, admin: sqlite3.Row, analyst: bool) -> None:
    with db.connect() as connection:
        user = connection.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if user is None:
            raise HTTPException(404, "There is no user with that name.")
        connection.execute("UPDATE users SET is_analyst = ? WHERE id = ?", (analyst, user["id"]))
    # What a connection may see is decided when it opens.
    await matches.hub.disconnect_user(user["id"], "Your role changed. Reload the page.")
    change = "an" if analyst else "no longer an"
    logger.info("Admin %s made %s %s analyst.", admin["username"], user["username"], change)


@router.post("/users/{username}/make-analyst", status_code=204)
async def make_analyst(username: str, admin: Admin) -> None:
    """Unlike the other changes this also works on administrators, themselves included."""
    await _set_analyst(username, admin, True)


@router.post("/users/{username}/remove-analyst", status_code=204)
async def remove_analyst(username: str, admin: Admin) -> None:
    await _set_analyst(username, admin, False)


@router.get("/matches")
def list_matches() -> list[dict]:
    """Every open match, then the latest others."""
    with db.connect() as connection:
        rows = connection.execute(
            matches.SELECT_MATCH + "ORDER BY status IN ('waiting', 'playing') DESC, created_at DESC LIMIT"
            " (SELECT COUNT(*) FROM matches WHERE status IN ('waiting', 'playing')) + ?",
            (LISTED,),
        ).fetchall()
    listed = []
    for row in rows:
        game = json.loads(row["game"])
        bot = f"{row['bot'].capitalize()} bot" if row["bot"] else None
        listed.append(
            {
                "code": row["code"],
                "status": row["status"],
                "white": row["white_name"] or bot,
                "black": row["black_name"] or bot,
                "winner": game["winner"],
                "end_reason": game["end_reason"],
                "created_at": row["created_at"].replace(" ", "T") + "Z",
            }
        )
    return listed


@router.post("/matches/{code}/cancel", status_code=204)
async def cancel_match(code: str, admin: Admin) -> None:
    if not await matches.cancel(code):
        raise HTTPException(409, "There is no open match with that code.")
    logger.info("Admin %s cancelled match %s.", admin["username"], code.upper())
