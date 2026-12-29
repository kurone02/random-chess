"""Accounts and cookie sessions."""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import time
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import db, limits

COOKIE = "session"
SESSION_SECONDS = 30 * 24 * 60 * 60
SCRYPT = {"n": 2**14, "r": 8, "p": 5}

router = APIRouter(prefix="/api")


class NewAccount(BaseModel):
    username: str = Field(min_length=3, max_length=20, pattern=r"^[A-Za-z0-9_-]+$")
    password: str = Field(min_length=8, max_length=200)


class NewPassword(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(min_length=8, max_length=200)


class Credentials(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=200)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, **SCRYPT).hex()}"


def check_password(password: str, stored: str) -> bool:
    salt, expected = stored.split("$")
    actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **SCRYPT)
    return secrets.compare_digest(actual, bytes.fromhex(expected))


# Checked when the username is unknown, so both failures take the same time.
_DUMMY_HASH = hash_password(secrets.token_hex(16))


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def user_for_token(token: str | None) -> sqlite3.Row | None:
    if not token:
        return None
    with db.connect() as connection:
        return connection.execute(
            "SELECT users.* FROM sessions JOIN users ON users.id = sessions.user_id"
            " WHERE token_hash = ? AND expires_at > ? AND NOT blocked",
            (_hash_token(token), int(time.time())),
        ).fetchone()


def optional_user(session: Annotated[str | None, Cookie()] = None) -> sqlite3.Row | None:
    return user_for_token(session)


def required_user(user: Annotated[sqlite3.Row | None, Depends(optional_user)]) -> sqlite3.Row:
    if user is None:
        raise HTTPException(401, "Please sign in first.")
    return user


CurrentUser = Annotated[sqlite3.Row, Depends(required_user)]


def required_from_our_pages(request: Request) -> None:
    """Browsers send the cookie along from other sites on the same domain too."""
    if urlsplit(request.headers.get("origin", "")).netloc != request.headers.get("host"):
        raise HTTPException(403, "That request did not come from this site.")


def sign_out_everywhere(connection: sqlite3.Connection, user_id: int) -> None:
    connection.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def set_password(connection: sqlite3.Connection, user_id: int, password_hash: str, temporary: bool = False) -> None:
    """Also signs the user out everywhere, in case someone else knew the old password."""
    connection.execute(
        "UPDATE users SET password_hash = ?, password_is_temporary = ? WHERE id = ?",
        (password_hash, temporary, user_id),
    )
    sign_out_everywhere(connection, user_id)


def _check_with_limits(username: str, password: str, password_hash: str, request: Request) -> bool:
    """Check a password, and slow down whoever keeps getting it wrong."""
    # Counted before checking, so that many attempts at the same moment do not slip through.
    counted = (
        (limits.sign_ins_by_address, request.client.host),
        (limits.sign_ins_by_account, username.lower()),
    )
    for limiter, key in counted:
        limiter.take(key)
    correct = check_password(password, password_hash)
    if correct:
        for limiter, key in counted:
            limiter.give_back(key)
    return correct


def _start_session(user_id: int, request: Request, response: Response) -> None:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with db.connect() as connection:
        connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        connection.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (_hash_token(token), user_id, now + SESSION_SECONDS),
        )
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_SECONDS,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
    )


@router.post("/register", status_code=201)
def register(account: NewAccount, request: Request, response: Response) -> dict:
    limits.sign_ups_by_address.take(request.client.host)
    password_hash = hash_password(account.password)
    try:
        with db.connect() as connection:
            user_id = connection.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                (account.username, password_hash),
            ).lastrowid
    except sqlite3.IntegrityError:
        limits.sign_ups_by_address.give_back(request.client.host)
        raise HTTPException(409, "That username is taken.") from None
    _start_session(user_id, request, response)
    return {"username": account.username}


@router.post("/login")
def login(credentials: Credentials, request: Request, response: Response) -> dict:
    with db.connect() as connection:
        user = connection.execute(
            "SELECT * FROM users WHERE username = ?", (credentials.username,)
        ).fetchone()
    password_hash = user["password_hash"] if user else _DUMMY_HASH
    if not _check_with_limits(credentials.username, credentials.password, password_hash, request) or user is None:
        raise HTTPException(401, "Wrong username or password.")
    if user["blocked"]:
        raise HTTPException(403, "This account is blocked.")
    _start_session(user["id"], request, response)
    return {"username": user["username"]}


@router.post("/password", status_code=204)
def change_password(passwords: NewPassword, user: CurrentUser, request: Request, response: Response) -> None:
    if not _check_with_limits(user["username"], passwords.current, user["password_hash"], request):
        raise HTTPException(403, "Your current password is not right.")
    password_hash = hash_password(passwords.new)
    with db.connect() as connection:
        set_password(connection, user["id"], password_hash)
    _start_session(user["id"], request, response)


@router.post("/logout", status_code=204)
def logout(response: Response, session: Annotated[str | None, Cookie()] = None) -> None:
    if session:
        with db.connect() as connection:
            connection.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(session),))
    response.delete_cookie(COOKIE)
