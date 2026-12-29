"""Manage administrators. Run this on the server; the website cannot do it.

    uv run admin.py list
    uv run admin.py grant <username>
    uv run admin.py revoke <username>
    uv run admin.py reset-password <username>
"""

from __future__ import annotations

import argparse
import secrets
import sys

from backend import db
from backend.auth import hash_password, set_password


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage the administrators of Random Chess.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="show who is an administrator")
    for name, text in (
        ("grant", "make an existing user an administrator"),
        ("revoke", "make an administrator a normal user again"),
        ("reset-password", "give any user a temporary password"),
    ):
        commands.add_parser(name, help=text).add_argument("username")
    args = parser.parse_args()

    db.init()
    with db.connect() as connection:
        if args.command == "list":
            names = [row["username"] for row in connection.execute("SELECT username FROM users WHERE is_admin")]
            print("\n".join(names) or "There are no administrators yet.")
            return
        user = connection.execute("SELECT * FROM users WHERE username = ?", (args.username,)).fetchone()
        if user is None:
            sys.exit(f"There is no user named {args.username}. Create the account on the website first.")
        if args.command == "reset-password":
            password = secrets.token_urlsafe(9)
            set_password(connection, user["id"], hash_password(password), temporary=True)
            print(f"Temporary password for {user['username']}: {password}")
        else:
            granted = args.command == "grant"
            connection.execute("UPDATE users SET is_admin = ? WHERE id = ?", (granted, user["id"]))
            print(f"{user['username']} is {'now' if granted else 'no longer'} an administrator.")


if __name__ == "__main__":
    main()
