"""The `set-password` command: `python -m app set-password` sets the dashboard password."""

from __future__ import annotations

import argparse
import getpass
import sys
from collections.abc import Sequence
from typing import Final, NoReturn

from ..auth import AuthManager

COMMAND: Final = "set-password"
_MIN_LENGTH: Final = 8


class _SilentParser(argparse.ArgumentParser):
    """A parser whose errors never repeat the refused arguments: one of them may be a password."""

    def error(self, message: str) -> NoReturn:
        """Print the usage and a fixed message, then exit with code 2."""
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: invalid arguments, only --env-file PATH is accepted\n")


def set_password_command(auth: AuthManager, args: Sequence[str]) -> None:
    """Prompt twice for a new password and store it; exit code 1 if refused, 2 on a bad argument."""
    parser = _SilentParser(prog=f"python -m app {COMMAND}", allow_abbrev=False)
    # The value is read by resolve_env_path at build time: here it is only accepted.
    parser.add_argument("--env-file", metavar="PATH")
    parser.parse_args(args)
    try:
        password = getpass.getpass("Nuova password: ")
        confirmation = getpass.getpass("Conferma password: ")
    except (KeyboardInterrupt, EOFError):
        print(file=sys.stderr)
        raise SystemExit(1) from None
    if password != confirmation:
        _refuse("Le password non coincidono.")
    if len(password) < _MIN_LENGTH:
        _refuse(f"Password troppo corta (minimo {_MIN_LENGTH} caratteri).")
    auth.set_password(password)
    print("Password impostata.")
    print(auth.auth_file)
    # A running server keeps the credentials it loaded at startup.
    print("Riavvia l'app se è in esecuzione.")


def _refuse(message: str) -> NoReturn:
    """Print `message` on stderr and exit with code 1."""
    print(message, file=sys.stderr)
    raise SystemExit(1)
