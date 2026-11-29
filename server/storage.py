"""Storage layer for fidefaber.

Everything fidefaber reads or writes goes through this file. It keeps plain
files in one `.fidefaber/` folder per repository: in the repository's main
folder, whichever worktree the session is in. A project that is not a git
repository keeps it in the project folder itself. This is the place where
arborize plugs in later.

Goals are kept per track:
    .fidefaber/goals/<track>.md           the current goal
    .fidefaber/goals/<track>-history.md   every earlier goal, oldest first

For the handbrake:
    .fidefaber/tracks.json           which folder works on which track
    .fidefaber/record.jsonl          the record: every verdict, choice, detour, goal change
                                     and failure, one line each, only ever added to
    .fidefaber/RECORD.md             the same record in plain sentences, newest first;
                                     written by fidefaber, rebuilt after every new line
    .fidefaber/handbrake-log.jsonl   the log of slice C; closed, kept, never written again
    .fidefaber/judge-calls.json      the judge-call counter: real judge calls since it started
    .fidefaber/sessions/             one sign-in per session the server has heard from,
                                     and the handbrake's words still to be shown in a session

fidefaber refuses to work while `.fidefaber/` or anything in it is a symbolic
link, and no write ever follows one (security review, high 3).
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import re
import secrets
import subprocess
import time
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

TRACK_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


class StorageError(Exception):
    """A problem the user should be told about in plain words."""


@dataclass
class Goal:
    track: str
    paragraph: str
    set_at: str
    path: Path


def project_folder() -> Path:
    """The folder of the project being built, as Claude Code tells the server.

    There is no fallback on purpose: guessing a folder could put a goal in
    the wrong project.
    """
    value = os.environ.get("CLAUDE_PROJECT_DIR", "").strip()
    if not value:
        raise StorageError(
            "fidefaber was not told which project folder it is working in "
            "(CLAUDE_PROJECT_DIR is not set), so it stored and read nothing."
        )
    folder = Path(value)
    if not folder.is_dir():
        raise StorageError(f"The project folder fidefaber was given does not exist: {folder}")
    return folder


def storage_folder() -> Path:
    """The folder that holds `.fidefaber/`.

    For a git repository this is the main folder: the one that holds the
    repository's shared `.git` folder. Every worktree of the repository leads
    to the same place, and that place outlives the worktrees.

    A project that is not a git repository uses the project folder itself. So
    does a repository with no ordinary main folder (for example a bare one).
    """
    project = project_folder()
    environment = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        answer = subprocess.run(
            ["git", "-C", str(project), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True,
            text=True,
            timeout=5,
            env=environment,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return project
    if answer.returncode != 0:
        return project
    shared_git = Path(answer.stdout.strip())
    if shared_git.name == ".git" and shared_git.parent.is_dir():
        return shared_git.parent
    return project


def check_track(track: str) -> str:
    track = track.strip()
    if not TRACK_PATTERN.match(track):
        raise StorageError(
            f"'{track}' is not a usable track name. Use lowercase letters, digits "
            "and single hyphens only, for example: garden-shed"
        )
    if track.endswith("-history"):
        raise StorageError("A track name cannot end in '-history'; that name is kept for history files.")
    return track


def check_paragraph(paragraph: str) -> str:
    paragraph = paragraph.strip()
    if not paragraph:
        raise StorageError("The goal is empty, so nothing was stored.")
    if "\n" in paragraph:
        raise StorageError(
            "The goal must be one paragraph. This text has line breaks in it, so nothing was stored."
        )
    return paragraph


def goals_folder() -> Path:
    return fidefaber_folder() / "goals"


def goal_path(track: str) -> Path:
    return goals_folder() / f"{track}.md"


def history_path(track: str) -> Path:
    return goals_folder() / f"{track}-history.md"


def list_tracks() -> list[str]:
    folder = goals_folder()
    if not folder.is_dir():
        return []
    return sorted(p.stem for p in folder.glob("*.md") if not p.stem.endswith("-history"))


def read_goal(track: str) -> Goal | None:
    track = check_track(track)
    path = goal_path(track)
    if not path.is_file():
        return None
    lines = _read(path).split("\n")
    # Layout written by save_goal: title, blank, "Set: ...", blank, paragraph.
    if len(lines) < 5 or not lines[2].startswith("Set: "):
        raise StorageError(f"The goal file is not in the shape fidefaber wrote it: {path}")
    return Goal(track=track, paragraph=lines[4], set_at=lines[2][len("Set: "):], path=path)


def _open_no_link(path: Path, append: bool, exclusive: bool = False):
    """Open a file for writing without ever following a symbolic link at its place."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (os.O_APPEND if append else os.O_TRUNC) | (os.O_EXCL if exclusive else 0)
    return os.fdopen(os.open(path, flags, 0o644), "a" if append else "w", encoding="utf-8")


def _write(path: Path, text: str) -> None:
    """Write a whole file: a fresh temporary file next to it, then moved into place. Follows no link."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.unlink(missing_ok=True)   # removes a link itself, never what it points to
    with _open_no_link(temporary, append=False, exclusive=True) as f:
        f.write(text)
    temporary.replace(path)   # a rename replaces a link at `path` itself, never its target


def write_text(path: Path, text: str) -> None:
    """For the hook scripts: write one of fidefaber's small files, following no link."""
    _write(path, text)


def save_goal(track: str, paragraph: str) -> tuple[Goal, bool, bool]:
    """Store the goal for a track.

    Returns the stored goal, whether an earlier goal was moved to history,
    and whether anything changed at all.
    """
    track = check_track(track)
    paragraph = check_paragraph(paragraph)
    earlier = read_goal(track)

    if earlier is not None and earlier.paragraph == paragraph:
        return earlier, False, False

    now = datetime.now().astimezone().isoformat(timespec="seconds")

    if earlier is not None:
        history = history_path(track)
        existing = _read(history) if history.is_file() else f"# Earlier goals: {track}\n"
        entry = f"\n## Set {earlier.set_at}, replaced {now}\n\n{earlier.paragraph}\n"
        _write(history, existing + entry)

    path = goal_path(track)
    _write(path, f"# Goal: {track}\n\nSet: {now}\n\n{paragraph}\n")

    stored = read_goal(track)
    if stored is None or stored.paragraph != paragraph:
        raise StorageError(f"The goal was written but did not read back the same. Check the file: {path}")
    return stored, earlier is not None, True


# ---------------------------------------------------------------------------
# The handbrake's files
# ---------------------------------------------------------------------------

def _read(path: Path) -> str:
    """Read one of fidefaber's files without ever following a symbolic link at its place (high 3, re-check N3)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise StorageError(f"fidefaber's folder holds a symbolic link, so fidefaber reads and writes nothing until it is removed: {path}") from e
        raise
    with os.fdopen(fd, encoding="utf-8") as f:
        return f.read()


def read_text(path: Path) -> str:
    """For the hook scripts: read one of fidefaber's small files, following no link."""
    return _read(path)


# The walk for links runs once per tool call in the server and once per hook process (re-check, N3).
# Every read and write of fidefaber's files also refuses a link at its own place, so a link
# planted during a call is still refused when the file is opened.
_checked_in_call: ContextVar[set | None] = ContextVar("fidefaber_checked_in_call", default=None)
_checked_in_process: set[str] = set()


def begin_call() -> None:
    """The server starts a tool call: the next use of `.fidefaber/` walks it for links again."""
    _checked_in_call.set(set())


def _refuse_links(folder: Path) -> None:
    """Stop when `.fidefaber/` is, or holds, a symbolic link: a link could make fidefaber read or overwrite
    a file outside it (security review, high 3)."""
    if folder.is_symlink():
        raise StorageError(f"fidefaber's folder is a symbolic link, so fidefaber reads and writes nothing until it is replaced by a real folder: {folder}")
    if not folder.is_dir():
        return
    for root, dirs, files in os.walk(folder):
        for name in dirs + files:
            if (Path(root) / name).is_symlink():
                raise StorageError(f"fidefaber's folder holds a symbolic link, so fidefaber reads and writes nothing until it is removed: {Path(root) / name}")


def fidefaber_folder() -> Path:
    folder = storage_folder() / ".fidefaber"
    checked = _checked_in_call.get()
    if checked is None:
        checked = _checked_in_process
    if str(folder) not in checked:
        _refuse_links(folder)
        if folder.is_dir():   # a folder made later in the call is walked when it is next used
            checked.add(str(folder))
    return folder


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _append_line(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _open_no_link(path, append=True) as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _read_lines(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    entries = []
    for line in _read(path).splitlines():
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue  # a damaged line never stops the handbrake
    return entries


def read_tracks() -> dict:
    path = fidefaber_folder() / "tracks.json"
    if not path.is_file():
        return {"default": None, "folders": {}}
    try:
        data = json.loads(_read(path))
    except ValueError as e:
        raise StorageError(f"The tracks file cannot be read: {path}") from e
    return {"default": data.get("default"), "folders": dict(data.get("folders") or {})}


def set_track(track: str, folder: str | None) -> Path:
    """Map a folder to a track, or with no folder set the default track for the repository."""
    track = check_track(track)
    if read_goal(track) is None:
        raise StorageError(f'No goal is stored for the track "{track}", so it cannot be used yet.')
    tracks = read_tracks()
    if folder:
        resolved = Path(folder).expanduser().resolve()
        if not resolved.is_dir():
            raise StorageError(f"That folder does not exist: {resolved}")
        tracks["folders"][str(resolved)] = track
    else:
        tracks["default"] = track
    path = fidefaber_folder() / "tracks.json"
    _write(path, json.dumps(tracks, indent=1, ensure_ascii=False) + "\n")
    return path


def track_for(folder: str | None) -> str | None:
    """The track a session in this folder works on, or None: then nothing is checked."""
    tracks = read_tracks()
    if folder:
        here = Path(folder).expanduser().resolve()
        best = None
        for mapped, track in tracks["folders"].items():
            mapped_path = Path(mapped)
            if here == mapped_path or mapped_path in here.parents:
                if best is None or len(mapped) > len(best[0]):
                    best = (mapped, track)
        if best:
            return best[1]
    return tracks["default"]


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def goal_version(track: str | None) -> dict | None:
    """Which goal an entry was made under: its "Set" time and a fingerprint of its words."""
    try:
        goal = read_goal(track) if track else None
    except StorageError:
        return None
    return {"set": goal.set_at, "print": fingerprint(goal.paragraph)} if goal else None


def record_path() -> Path:
    return fidefaber_folder() / "record.jsonl"


def read_record() -> list[dict]:
    return _read_lines(record_path())


def record(kind: str, session: str | None, track: str | None, **fields) -> str:
    """Add one line to the record and rebuild RECORD.md. Returns the new line's id.

    Lines are only ever added. Several sessions may write at once, so the
    write happens under a lock. A problem here never stops a check: the id
    comes back empty.
    """
    try:
        folder = fidefaber_folder()
        if track is None and not folder.is_dir():
            return ""   # a folder with no goal: fidefaber writes nothing there
        folder.mkdir(parents=True, exist_ok=True)
        with _open_no_link(folder / "record.lock", append=True) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            path = record_path()
            old_log = folder / "handbrake-log.jsonl"
            if old_log.is_file() and not any(e.get("kind") == "log closed" for e in _read_lines(path)):
                _append_line(path, {"id": _new_id(), "time": now(), "session": None, "track": None, "goal": None,
                                    "kind": "log closed", "file": str(old_log),
                                    "note": "From here on everything is written to this record. The earlier log is kept as it is and not written to again."})
            entry = {"id": _new_id(), "time": now(), "session": session or None, "track": track or None,
                     "goal": goal_version(track), "kind": kind, **fields}
            _append_line(path, entry)
            try:
                import record_view
                _write(folder / "RECORD.md", record_view.render(_read_lines(path), _read_lines(old_log)))
            except Exception:  # noqa: BLE001 - the record itself is written; the view can be rebuilt
                pass
            return entry["id"]
    except (OSError, StorageError):
        return ""


def judge_calls() -> dict:
    """The judge-call counter of this project: {"since": when it started, "calls": how many since}.

    It starts at 0 the first time it is needed: judge calls in an older record do not count.
    """
    path = fidefaber_folder() / "judge-calls.json"
    try:
        counted = json.loads(_read(path))
        return {"since": str(counted.get("since") or ""), "calls": int(counted.get("calls") or 0)}
    except (OSError, ValueError, TypeError, AttributeError):
        return {"since": "", "calls": 0}


def count_judge_call() -> int:
    """Add one real judge call to the counter, under the record's lock. Returns the new count."""
    folder = fidefaber_folder()
    folder.mkdir(parents=True, exist_ok=True)
    with _open_no_link(folder / "record.lock", append=True) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        counted = judge_calls()
        counted = {"since": counted["since"] or now(), "calls": counted["calls"] + 1}
        _write(folder / "judge-calls.json", json.dumps(counted, indent=1) + "\n")
        return counted["calls"]


def _new_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)


def detours_in_force(track: str) -> list[dict]:
    """The detours that count now: allowed for this track under the goal as it stands.

    A detour lapses when the goal changes. Lines from before slice D carry no
    goal version; they count if they were allowed after the current goal was set.
    """
    goal = goal_version(track)
    if goal is None:
        return []
    found = []
    for e in read_record():
        if e.get("kind") != "detour" or e.get("track") != track or not e.get("text"):
            continue
        under = e.get("goal")
        if under == goal or (under is None and str(e.get("time", "")) >= goal["set"]):
            found.append(e)
    return found


def allowed_detours(track: str) -> list[str]:
    return [e["text"] for e in detours_in_force(track)]


def add_detour(track: str, text: str, session: str | None = None, **fields) -> tuple[Path, str]:
    track = check_track(track)
    if read_goal(track) is None:
        raise StorageError(f'No goal is stored for the track "{track}".')
    text = " ".join(text.split())
    if not text:
        raise StorageError("The detour is empty, so nothing was recorded.")
    entry = record("detour", session, track, text=text, **fields)
    if not entry:
        raise StorageError("The detour could not be written to the record, so nothing was recorded.")
    return record_path(), entry


def file_state(file: str) -> dict:
    """What fidefaber itself sees of a file: whether it exists, and a fingerprint of what is in it."""
    try:
        path = Path(file).expanduser()
        if not path.is_file():
            return {"exists": False}
        return {"exists": True, "print": hashlib.sha256(path.read_bytes()).hexdigest()[:16]}
    except OSError:
        return {"exists": None}


def test_mode() -> str:
    """The test switch, for fidefaber's own tests only: read from the file FIDEFABER_TEST_SWITCH names.

    Never from the project: a file in a cloned repository must not be able to fake a pass
    (security review, high 2). Empty when the variable is unset or the file is missing.
    """
    switch = os.environ.get("FIDEFABER_TEST_SWITCH", "").strip()
    if not switch:
        return ""
    try:
        return Path(switch).read_text(encoding="utf-8").strip().lower()
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# Sign-in: proof, readable without the server, that the server hears a session
# ---------------------------------------------------------------------------

SESSION_PATTERN = re.compile(r"\A[A-Za-z0-9_-]{1,100}\Z")


def sessions_folder() -> Path:
    return fidefaber_folder() / "sessions"


def sign_in(session_id: str) -> None:
    """Called by the server whenever a hook reaches it. Never stops a check."""
    if not SESSION_PATTERN.match(session_id or ""):
        return
    try:
        if not fidefaber_folder().is_dir():
            return   # a folder with no goal: fidefaber writes nothing there
        _write(sessions_folder() / f"{session_id}.json", json.dumps({"pid": os.getpid(), "time": now()}) + "\n")
    except (OSError, StorageError):
        pass


def _answered_path(session_id: str, tool_use: str) -> Path | None:
    if not (SESSION_PATTERN.match(session_id or "") and SESSION_PATTERN.match(tool_use or "")):
        return None
    return sessions_folder() / f"{session_id}.answered.{tool_use}"


# Claude Code gives up on the server's own hook after 30 seconds; an answer after that came too late (re-check, N2).
ANSWER_LIMIT = 29.0


def note_answered(session_id: str, tool_use: str, received: float) -> None:
    """The server answered the check of this very tool call: when the call came, and when it answered.
    Read by hooks/check_running.py. Never stops a check."""
    try:
        path = _answered_path(session_id, tool_use)
        if path is not None and fidefaber_folder().is_dir():
            _write(path, json.dumps({"received": received, "answered": time.time()}) + "\n")
    except (OSError, StorageError):
        pass


def take_answered(session_id: str, tool_use: str, waiting_since: float) -> bool:
    """True when the server answered the check of this tool call in time; the note is then removed.

    In time means within ANSWER_LIMIT seconds of the call reaching the server, and within the
    same limit of the waiting hook's own start. A late answer is removed and does not count.
    """
    try:
        path = _answered_path(session_id, tool_use)
        if path is None or not path.is_file():
            return False
        note = json.loads(_read(path))
        path.unlink(missing_ok=True)
        answered, received = float(note["answered"]), float(note["received"])
        return answered - received <= ANSWER_LIMIT and answered - waiting_since <= ANSWER_LIMIT + 1.0
    except (OSError, ValueError, KeyError, TypeError, StorageError):
        return False


SESSION_DAYS = 7


def clean_sessions(days: int = SESSION_DAYS) -> int:
    """Remove session files older than `days` (re-check, N3). Removes links themselves, never what they point to."""
    removed = 0
    try:
        folder = sessions_folder()
        if not folder.is_dir():
            return 0
        cutoff = time.time() - days * 86400
        for path in folder.iterdir():
            try:
                if not path.is_dir() and path.lstat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError:
                continue
    except (OSError, StorageError):
        pass
    return removed


def signed_in(session_id: str) -> bool:
    """True when a server that is still running has heard from this session."""
    if not SESSION_PATTERN.match(session_id or ""):
        return False
    try:
        pid = int(json.loads(_read(sessions_folder() / f"{session_id}.json"))["pid"])
        os.kill(pid, 0)
    except PermissionError:
        return True   # the process exists but belongs to someone else
    except (OSError, ValueError, KeyError, TypeError, StorageError):
        return False
    return True


# ---------------------------------------------------------------------------
# Words still to be shown: the handbrake's block after a refused plan. Kept in
# a file so a hook script can check, without the server, that the user got it.
# ---------------------------------------------------------------------------

def _show_path(session_id: str) -> Path | None:
    if not SESSION_PATTERN.match(session_id or ""):
        return None
    return sessions_folder() / f"{session_id}.show"


def set_to_show(session_id: str, block: str, answers: str = "") -> None:
    """Remember the block the user must be shown. Never stops a check."""
    try:
        path = _show_path(session_id)
        if path is not None:
            _write(path, json.dumps({"block": block, "tries": 0, "time": now(), "answers": answers}, ensure_ascii=False) + "\n")
    except (OSError, StorageError):
        pass


def to_show(session_id: str) -> dict | None:
    try:
        path = _show_path(session_id)
        data = json.loads(_read(path)) if path is not None else None
    except (OSError, ValueError, StorageError):
        return None
    return data if isinstance(data, dict) and data.get("block") else None


def count_show_try(session_id: str) -> int:
    data = to_show(session_id)
    if data is None:
        return 0
    data["tries"] = int(data.get("tries", 0)) + 1
    try:
        _write(_show_path(session_id), json.dumps(data, ensure_ascii=False) + "\n")
    except (OSError, StorageError):
        pass
    return data["tries"]


def clear_to_show(session_id: str) -> None:
    try:
        path = _show_path(session_id)
        if path is not None:
            path.unlink(missing_ok=True)
    except (OSError, StorageError):
        pass


# ---------------------------------------------------------------------------
# A box the handbrake asked for: kept so a hook script can write down, without
# the server, that Claude Code was then about to put it in front of the user.
# ---------------------------------------------------------------------------

def set_box(session_id: str, answers: str, file: str) -> None:
    try:
        if SESSION_PATTERN.match(session_id or ""):
            _write(sessions_folder() / f"{session_id}.box", json.dumps({"answers": answers, "file": file}) + "\n")
    except (OSError, StorageError):
        pass


def take_box(session_id: str, file: str) -> str | None:
    """The id of the raise whose box is about to be shown for this file. Used once; None when there is none."""
    try:
        if not SESSION_PATTERN.match(session_id or ""):
            return None
        path = sessions_folder() / f"{session_id}.box"
        data = json.loads(_read(path))
        if data.get("file") != file:
            return None
        path.unlink(missing_ok=True)
        return data.get("answers") or ""
    except (OSError, ValueError, StorageError):
        return None


# ---------------------------------------------------------------------------
# The confirm box for a detour: proof, kept by the hook script that puts the
# box up, that the user was shown the sentence before it was recorded.
# ---------------------------------------------------------------------------

def _box_path(session_id: str) -> Path | None:
    if not SESSION_PATTERN.match(session_id or ""):
        return None
    return sessions_folder() / f"{session_id}.detour-box"


def note_detour_box(session_id: str, track: str, detour: str) -> None:
    try:
        path = _box_path(session_id)
        if path is not None and fidefaber_folder().is_dir():   # a folder with no goal: nothing is written there
            _write(path, json.dumps({"track": track, "detour": detour, "time": now()}, ensure_ascii=False) + "\n")
    except (OSError, StorageError):
        pass


def take_detour_box(session_id: str, track: str, detour: str) -> bool:
    """True when the confirm box was put up in this session for this very sentence. Used once."""
    try:
        path = _box_path(session_id)
        data = json.loads(_read(path)) if path is not None else {}
        path.unlink(missing_ok=True)
    except (OSError, ValueError, AttributeError, StorageError):
        return False
    return data.get("track") == " ".join(track.split()) and data.get("detour") == " ".join(detour.split())


# ---------------------------------------------------------------------------
# Shell edits: noted by hooks/note_shell.py, read by the turn-end review
# ---------------------------------------------------------------------------

def shell_path(session_id: str) -> Path | None:
    if not SESSION_PATTERN.match(session_id or ""):
        return None
    return sessions_folder() / f"{session_id}.shell.jsonl"


def note_shell_change(session_id: str, entry: dict) -> None:
    try:
        path = shell_path(session_id)
        if path is not None:
            _append_line(path, entry)
    except (OSError, StorageError):
        pass


def shell_cut_short(session_id: str, since: float) -> list[dict]:
    """Folders outside the project that a shell note looked at only in part (more than its cap of files, "cap"),
    or not at all (the home folder or above, "home")."""
    try:
        path = shell_path(session_id)
        entries = _read_lines(path) if path is not None else []
    except StorageError:
        return []
    return [{"folder": str(folder), "at": float(e.get("at", 0)), "why": why} for e in entries if float(e.get("at", 0)) >= since
            for why, key in (("cap", "cut_short"), ("home", "home_skipped")) for folder in e.get(key) or []]


def shell_changes(session_id: str, since: float) -> list[dict]:
    """Files changed by shell commands in this session since a moment, newest text per file."""
    try:
        path = shell_path(session_id)
        entries = _read_lines(path) if path is not None else []
    except StorageError:
        return []
    found: dict[str, dict] = {}
    for e in entries:
        if float(e.get("at", 0)) >= since:
            for f in e.get("files", []):
                found[f["file"]] = {"file": f["file"], "tool": "Bash", "how": "shell command", "agent": e.get("agent", ""),
                                    "text": f.get("text", ""), "old": "", "judged": False, "source": f.get("source", ""),
                                    "deleted": bool(f.get("deleted"))}
    return list(found.values())
