"""Hook script: write down that a handbrake box was put in front of the user.

Runs when Claude Code is about to ask the user for permission. It needs
neither the server nor a model, decides nothing and prints nothing, so the
box appears exactly as it would without this script. It only adds a line to
the record when the box is one the handbrake asked for:

  a box before a file change   the handbrake raised that change (drift, could not check, not running)
  the confirm box of a detour  before fidefaber's allow_detour

It proves the box was put up. It does not tell what the user answered.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> None:
    data = json.load(sys.stdin)
    if data.get("hook_event_name") != "PermissionRequest":
        return
    session = str(data.get("session_id", ""))
    folder = str(data.get("cwd", "") or os.environ.get("CLAUDE_PROJECT_DIR", ""))   # Claude's current folder: which track
    if not os.environ.get("CLAUDE_PROJECT_DIR"):   # the goal belongs to the folder the session started in (re-check, N1)
        os.environ["CLAUDE_PROJECT_DIR"] = folder
    import storage

    if not storage.fidefaber_folder().is_dir():
        return
    track = storage.track_for(folder)
    tool = str(data.get("tool_name", ""))
    given = data.get("tool_input") or {}
    seen = "Claude Code was about to ask the user for permission (its hook for that fired)"

    if tool in ("mcp__fidefaber__allow_detour", "mcp__plugin_fidefaber_fidefaber__allow_detour"):   # manual install, plugin
        storage.record("shown", session, track, outcome="detour box shown", seen=seen,
                       text=" ".join(str(given.get("detour", "")).split()))
        return

    file = str(given.get("file_path") or given.get("notebook_path") or "")
    answers = storage.take_box(session, file)
    if answers is None:   # the server asked for no box here; perhaps the not-running script did
        marker = storage.sessions_folder() / f"{session}.not-running"
        try:
            was = json.loads(storage.read_text(marker))
        except (OSError, ValueError, storage.StorageError):
            return
        if was.get("changes") != "asked" or was.get("file") != file or was.get("box_seen"):
            return
        storage.write_text(marker, json.dumps({**was, "box_seen": True}))
        answers = was.get("id") or ""
    storage.record("shown", session, track, answers=answers or None, outcome="box shown", seen=seen, tool=tool, file=file)


try:
    main()
except Exception:  # noqa: BLE001 - a note must never get in the way of the box
    pass
