"""The `generate-token` command: `python -m app generate-token` prints one random API token."""

from __future__ import annotations

import argparse
import secrets
from collections.abc import Sequence
from typing import Final

COMMAND: Final = "generate-token"
_TOKEN_BYTES: Final = 32


def generate_token_command(args: Sequence[str]) -> None:
    """Print one random API token (64 hexadecimal characters) on stdout; exit code 2 on a bad argument."""
    parser = argparse.ArgumentParser(prog=f"python -m app {COMMAND}", allow_abbrev=False)
    # The value is read by resolve_env_path at build time: here it is only accepted.
    parser.add_argument("--env-file", metavar="PATH")
    parser.parse_args(args)
    print(secrets.token_hex(_TOKEN_BYTES))
