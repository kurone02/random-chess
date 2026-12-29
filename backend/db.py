"""SQLite storage: users, sessions and matches."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "random_chess.db"

FLAG = "INTEGER NOT NULL DEFAULT 0"
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    elo           REAL NOT NULL DEFAULT 1200,
    wins          INTEGER NOT NULL DEFAULT 0,
    losses        INTEGER NOT NULL DEFAULT 0,
    draws         INTEGER NOT NULL DEFAULT 0,
    is_admin      INTEGER NOT NULL DEFAULT 0,
    blocked       INTEGER NOT NULL DEFAULT 0,
    password_is_temporary INTEGER NOT NULL DEFAULT 0,
    is_analyst    INTEGER NOT NULL DEFAULT 0  -- May see evaluations of matches that are being played.
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS matches (
    code       TEXT PRIMARY KEY,
    white_id   INTEGER REFERENCES users(id),
    black_id   INTEGER REFERENCES users(id),
    status     TEXT NOT NULL DEFAULT 'waiting'
               CHECK (status IN ('waiting', 'playing', 'finished', 'cancelled')),
    game       TEXT NOT NULL,
    bot        TEXT,  -- Level of the bot, which plays the color that has no user. NULL without a bot.
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at  TEXT,  -- NULL while open, and for matches from before this was kept.
    white_change REAL,  -- How much White's rating went up. Black's went down by as much.
    assisted     INTEGER NOT NULL DEFAULT 0  -- The player used hints. Left out of the leaderboards, and private.
);
CREATE TABLE IF NOT EXISTS steps (  -- For replays: the position after every action.
    code   TEXT NOT NULL,
    number INTEGER NOT NULL,
    data   TEXT NOT NULL,
    PRIMARY KEY (code, number)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS verdicts (  -- How good the actions of a finished match were, see `review.py`.
    code    TEXT NOT NULL,
    number  INTEGER NOT NULL,  -- Of the step that the action led to.
    version INTEGER NOT NULL,
    data    TEXT NOT NULL,
    PRIMARY KEY (code, number)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS matches_white ON matches(white_id, status);
CREATE INDEX IF NOT EXISTS matches_black ON matches(black_id, status);
"""


def path() -> Path:
    return Path(os.environ.get("RANDOM_CHESS_DB", DEFAULT_PATH))


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """One transaction: commits on success, rolls back on any error."""
    connection = sqlite3.connect(path(), isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        # Take the write lock up front so read-then-write steps cannot interleave.
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.execute("COMMIT")
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()


def _add_columns(connection: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    existing = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
    for name, kind in columns.items():
        if name not in existing:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")


def _upgrade_users(connection: sqlite3.Connection) -> None:
    """Older databases have no administrators, blocked users or temporary passwords."""
    columns = ("is_admin", "blocked", "password_is_temporary", "is_analyst")
    _add_columns(connection, "users", dict.fromkeys(columns, FLAG))


def _upgrade_matches(connection: sqlite3.Connection) -> None:
    """Older databases have no bot column, or insist that White is a user."""
    columns = {row[1]: row for row in connection.execute("PRAGMA table_info(matches)")}
    white_required = columns["white_id"][3]
    if "bot" in columns and not white_required:
        return
    bot = "bot" if "bot" in columns else "NULL"
    # SQLite cannot relax a column, so copy the rows to a new table. All or nothing.
    connection.executescript(f"""
        BEGIN IMMEDIATE;
        ALTER TABLE matches RENAME TO old_matches;
        DROP INDEX matches_white;
        DROP INDEX matches_black;
        {SCHEMA}
        INSERT INTO matches (code, white_id, black_id, status, game, bot, created_at)
            SELECT code, white_id, black_id, status, game, {bot}, created_at FROM old_matches;
        DROP TABLE old_matches;
        COMMIT;
    """)


def init() -> None:
    path().parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path())
    try:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(SCHEMA)
        _upgrade_users(connection)
        _upgrade_matches(connection)
        _add_columns(connection, "matches", {"finished_at": "TEXT", "white_change": "REAL", "assisted": FLAG})
    finally:
        connection.close()
