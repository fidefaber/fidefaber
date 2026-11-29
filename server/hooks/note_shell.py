"""Hook script: note which files a shell command changed, for the turn-end review.

The handbrake's check before a change runs only for Claude Code's file tools.
A shell command can write files too, and nothing can tell from its text
alone what it will write. So this script notes, after the command, which
files changed, and the turn-end review judges them. Shell edits are thereby
REPORTED AFTER THE FACT: they are already written and are not prevented.

  before a shell command   remember the moment
  after a shell command    the files changed since then: from Claude Code's own
                           change list (tool_response.bashEditDiff) where it is
                           given, and from the files' times in the whole project,
                           also when Claude has moved to another folder (and in
                           that folder too, up to OUTSIDE_LIMIT files, and never
                           the home folder or above); their text after the
                           command is kept

It needs neither the server nor a model, and decides nothing.
"""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SKIP = {".git", ".fidefaber", ".claude", "node_modules", ".venv", "__pycache__", ".build", "DerivedData"}
MAX_FILES = 50
MAX_TEXT = 60000
OUTSIDE_LIMIT = 5000   # files looked at in Claude's current folder outside the project, the same cap as all_files


def changed_since(folder: Path, since: float, cut: list | None = None) -> list[str]:
    """The files changed since a moment. With `cut` given, at most OUTSIDE_LIMIT files are looked at,
    and the folder is added to `cut` when there were more (the final check: never silently)."""
    found = []
    seen = 0
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP]
        for name in files:
            seen += 1
            if cut is not None and seen > OUTSIDE_LIMIT:
                cut.append(str(folder))
                return found
            path = Path(root) / name
            try:
                if path.stat().st_mtime >= since:
                    found.append(str(path))
            except OSError:
                continue
            if len(found) >= MAX_FILES:
                return found
    return found


def skipped(path: Path, roots: list[Path]) -> bool:
    """True when the file sits in a folder that is never scanned, seen from the closest folder that holds it."""
    for root in sorted(roots, key=lambda r: len(r.resolve().parts), reverse=True):
        parts = inside(path, root)
        if parts != path.parts:
            return any(part in SKIP for part in parts)
    return any(part in SKIP for part in path.parts)


def inside(path: Path, folder: Path) -> tuple[str, ...]:
    """The parts of the path below the project folder.

    Only these are checked against SKIP: an app worktree itself lives under
    `<repository>/.claude/worktrees/`, so the whole path always holds `.claude`.
    A file outside the project folder keeps its whole path.
    """
    try:
        return path.resolve().relative_to(folder.resolve()).parts
    except (ValueError, OSError):
        return path.parts


def home_or_above(folder: Path) -> bool:
    """True for the user's home folder itself and every folder above it: never scanned."""
    try:
        home, here = Path.home().resolve(), folder.resolve()
    except (OSError, RuntimeError):
        return True
    return home == here or here in home.parents


def all_files(folder: Path, limit: int = OUTSIDE_LIMIT) -> list[str]:
    found = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP]
        found += [str(Path(root) / name) for name in files]
        if len(found) >= limit:
            break
    return found


def main() -> None:
    data = json.load(sys.stdin)
    event = data.get("hook_event_name", "")
    session = str(data.get("session_id", ""))
    folder = str(data.get("cwd", "") or os.environ.get("CLAUDE_PROJECT_DIR", ""))   # Claude's current folder: which track
    if not os.environ.get("CLAUDE_PROJECT_DIR"):   # the goal belongs to the folder the session started in (re-check, N1)
        os.environ["CLAUDE_PROJECT_DIR"] = folder
    import storage

    if not storage.fidefaber_folder().is_dir() or storage.track_for(folder) is None:
        return
    if not storage.SESSION_PATTERN.match(session):
        return
    key = str(data.get("tool_use_id") or "last")
    # the whole project, and Claude's current folder when that lies elsewhere (an added folder, a worktree)
    project = Path(os.environ["CLAUDE_PROJECT_DIR"])
    here = Path(folder)
    below = inside(here, project)
    elsewhere = below == here.parts or any(part in SKIP for part in below)   # outside the project, or in a folder it never scans
    home_skipped = [str(here)] if elsewhere and home_or_above(here) else []   # never the home folder or above (final check),
    elsewhere = elsewhere and not home_skipped                               # and said so at the turn's end
    roots = [project] + ([here] if elsewhere else [])
    marker = storage.sessions_folder() / f"{session}.shell-start.json"
    if event == "PreToolUse":
        try:
            starts = json.loads(storage.read_text(marker))
        except (OSError, ValueError, storage.StorageError):
            starts = {}
        starts[key] = time.time()
        starts["files:" + key] = [f for root in roots for f in all_files(root)]   # to see, afterwards, which files the command deleted
        marker.parent.mkdir(parents=True, exist_ok=True)
        storage.write_text(marker, json.dumps(starts))
        return
    if event != "PostToolUse":
        return
    try:
        starts = json.loads(storage.read_text(marker))
    except (OSError, ValueError, storage.StorageError):
        starts = {}
    start = float(starts.pop(key, starts.get("last", time.time() - 600))) - 1.0
    before = starts.pop("files:" + key, [])
    storage.write_text(marker, json.dumps(starts))

    listed = {}
    diff = (data.get("tool_response") or {}).get("bashEditDiff") if isinstance(data.get("tool_response"), dict) else None
    for f in (diff or {}).get("changedFiles", []) or []:
        listed[str(f)] = "Claude Code's change list"
    cut: list[str] = []
    for root in roots:
        for f in changed_since(root, start, cut if root is not project else None):
            listed.setdefault(f, "the files' times in the project folder")
    for f in before:
        if not Path(f).exists():
            listed.setdefault(f, "the project folder before and after the command")
    files = []
    for f, source in listed.items():
        path = Path(f)
        if skipped(path, roots):
            continue
        try:
            text = path.read_text(encoding="utf-8")[:MAX_TEXT] if path.is_file() else "(the file was deleted)"
        except (OSError, UnicodeDecodeError):
            text = "(not readable as text)"
        files.append({"file": f, "text": text, "source": source, "deleted": not path.exists()})
    if files or cut or home_skipped:
        storage.note_shell_change(session, {"at": start + 1.0, "agent": str(data.get("agent_id") or ""),
                                            "command": str((data.get("tool_input") or {}).get("command", ""))[:2000],
                                            "change_list_given": diff is not None, "files": files,
                                            **({"cut_short": cut} if cut else {}),
                                            **({"home_skipped": home_skipped} if home_skipped else {})})


try:
    main()
except Exception:  # noqa: BLE001 - a note must never get in the way of the command
    pass
