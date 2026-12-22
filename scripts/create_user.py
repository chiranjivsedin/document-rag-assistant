"""CLI: add a user who can sign in to the app.

Usage: python scripts/create_user.py USERNAME --name "Display Name" [--role user|admin]
Asks for the password twice without showing it (never pass a password on the command line: it would stay in the
shell history). Uses the database from DATABASE_URL and creates the users tables if they don't exist yet.
"""

import argparse
import getpass
import sys
from collections.abc import Callable, Sequence

from rag.auth.passwords import WeakPassword, check_password, hash_password
from rag.auth.store import ROLES, InvalidUser, UserExists, UserStore, check_display_name, check_role, check_username
from rag.config import get_settings


def main(argv: Sequence[str] | None = None, ask: Callable[[str], str] = getpass.getpass,
         store_factory: Callable[[str], UserStore] = UserStore) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("username")
    parser.add_argument("--name", required=True, help="the name shown in the app, e.g. \"Asha Rao\"")
    parser.add_argument("--role", choices=ROLES, default="user")
    args = parser.parse_args(argv)

    try:
        username, display_name, role = check_username(args.username), check_display_name(args.name), check_role(args.role)
    except InvalidUser as error:
        print(error, file=sys.stderr)
        return 1
    settings = get_settings()
    if not settings.database_url:
        print("DATABASE_URL is not set (see .env.example).", file=sys.stderr)
        return 1

    password = ask(f"Password for {username}: ")
    try:
        check_password(password, username)
    except WeakPassword as error:
        print(error, file=sys.stderr)
        return 1
    if ask("Type it again: ") != password:
        print("The two passwords don't match; nothing was changed.", file=sys.stderr)
        return 1

    store = store_factory(settings.database_url)
    try:
        store.create_tables()
        store.add_user(username, display_name, role, hash_password(password))
    except UserExists as error:
        print(error, file=sys.stderr)
        return 1
    except Exception as error:  # e.g. the database is unreachable; no details that could hold a password
        print(f"Couldn't add the user: {type(error).__name__}. Is the database running (docker compose up -d)?",
              file=sys.stderr)
        return 1
    print(f"Added {role} '{username}' ({display_name}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
