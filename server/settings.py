"""fidefaber's settings: the one place they are read.

Each setting is an environment variable of the server. Set them when the
server is registered, for example:

    claude mcp add fidefaber -s local -e FIDEFABER_JUDGE_LIMIT=300 -- <python> <folder>/server/server.py

  FIDEFABER_JUDGE_MODEL   the model the judge runs on.
                          Default: claude-fable-5-2.
  FIDEFABER_JUDGE_LIMIT   how many judge calls one project may make before
                          judging pauses. Counted per project from when the
                          counter starts (.fidefaber/judge-calls.json). At the
                          limit every check says plainly that it could not
                          check, and the user decides; nothing is passed as
                          fine. Raise the number to go on. Default: 200.
  FIDEFABER_CLAUDE        the full path to the `claude` command.
                          Default: found on PATH, then in its usual places.

An empty value counts as not set.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

DEFAULT_MODEL = "claude-fable-5-2"
DEFAULT_LIMIT = 200


class SettingsError(Exception):
    """A setting has a value fidefaber cannot use. The message says which, in plain words."""


def _value(name: str) -> str:
    return os.environ.get(name, "").strip()


def judge_model() -> str:
    return _value("FIDEFABER_JUDGE_MODEL") or DEFAULT_MODEL


def judge_limit() -> int:
    value = _value("FIDEFABER_JUDGE_LIMIT")
    if not value:
        return DEFAULT_LIMIT
    try:
        limit = int(value)
    except ValueError:
        raise SettingsError(f'FIDEFABER_JUDGE_LIMIT is "{value}", which is not a whole number') from None
    if limit < 0:
        raise SettingsError(f"FIDEFABER_JUDGE_LIMIT is {limit}; it must be 0 or more")
    return limit


def fallbacks() -> list[Path]:
    """Where `claude` is usually installed, tried after PATH. The checks set this to nothing."""
    return [Path.home() / ".local/bin/claude", Path("/usr/local/bin/claude"), Path("/opt/homebrew/bin/claude")]


def claude_path() -> str | None:
    """The `claude` command to start the judge with; None when it is not found.

    Raises SettingsError when FIDEFABER_CLAUDE is set to something that is not there.
    """
    given = _value("FIDEFABER_CLAUDE")
    if given:
        if not Path(given).is_file():
            raise SettingsError(f"FIDEFABER_CLAUDE is set to {given}, but there is no such file")
        return given
    found = shutil.which("claude")
    if found:
        return found
    for candidate in fallbacks():
        if candidate.is_file():
            return str(candidate)
    return None
