"""fidefaber MCP server.

Slice B, the goal: goal_interview, save_goal, get_goal.
Slice C, the handbrake: use_track, allow_detour, and the tools that hooks
call: note_prompt, note_change, note_stop, check_plan, check_change.
Slice D, the record: every one of these writes what it saw to the record. The only model call is the drift
judge (judge.py). All files are read and written through storage.py.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

import handbrake  # noqa: E402
import interview  # noqa: E402
import storage  # noqa: E402

INSTRUCTIONS = (
    "fidefaber keeps the goal of a build, one goal per track, stored with the project. "
    "Before planning work on a track, read its goal with get_goal. "
    "To capture or replace a goal, call goal_interview and follow its script. "
    "Never call save_goal unless the user has just said yes to the exact paragraph shown in the chat. "
    "fidefaber also has a handbrake: when it stops a plan, show its message to the user exactly as written. "
    "Never call allow_detour unless the user has just said, in the chat, that they allow that detour. "
    "Never say whether the handbrake fired unless fidefaber said so."
)

server = MCPServer(name="fidefaber", version="0.1.0", instructions=INSTRUCTIONS)

# Tools that only read are marked so: Plan mode then runs them without asking.
READ_ONLY = ToolAnnotations(readOnlyHint=True)


def tool(**options):
    """Register a tool of this server. Each call walks `.fidefaber/` for links once, afresh (re-check, N3)."""
    def register(function):
        if inspect.iscoroutinefunction(function):
            @functools.wraps(function)
            async def run(*arguments, **named):
                storage.begin_call()
                return await function(*arguments, **named)
        else:
            @functools.wraps(function)
            def run(*arguments, **named):
                storage.begin_call()
                return function(*arguments, **named)
        return server.tool(**options)(run)
    return register


@tool(annotations=READ_ONLY)
def goal_interview(track: str) -> str:
    """Get the script for the goal interview for one track. Stores nothing.

    Call this when the user asks to set, agree or change a goal for this project or folder,
    for example "Help me agree a goal for this project" or
    "Set a fidefaber goal for this folder", or to start the fidefaber goal interview.
    Then follow the script it returns. `track` is a short lowercase name such as
    garden-shed.
    """
    try:
        track = storage.check_track(track)
        current = storage.read_goal(track)
    except storage.StorageError as e:
        raise ToolError(str(e)) from e
    return interview.script(track, current.paragraph if current else None)


@tool()
def save_goal(track: str, paragraph: str) -> str:
    """Store the goal paragraph for one track and return the stored text word for word.

    Only call this after the user has said yes to this exact paragraph in the
    chat. An earlier goal for the same track is kept in a history file.
    """
    try:
        before = storage.goal_version(storage.check_track(track))
        goal, earlier_kept, changed = storage.save_goal(track, paragraph)
    except storage.StorageError as e:
        raise ToolError(str(e)) from e
    if changed:
        session = handbrake.session_now()
        storage.record("goal change", session, goal.track, goal_before=before, answers=handbrake.goal_changed(session) or None,
                       seen="save_goal stored a new paragraph", session_seen="the session this server last heard from through a hook" if session else "no hook had reached this server yet")

    if not changed:
        note = "This is the same text as the goal already stored. Nothing was changed."
    elif earlier_kept:
        note = f"The earlier goal was kept in: {storage.history_path(goal.track)}"
    else:
        note = "This is the first goal for this track."

    return (
        f'Stored goal for the track "{goal.track}", set {goal.set_at}.\n'
        f"File: {goal.path}\n"
        f"{note}\n"
        "The stored text, word for word:\n\n"
        f"{goal.paragraph}"
    )


@tool(annotations=READ_ONLY)
def get_goal(track: str) -> str:
    """Return the stored goal paragraph for one track, word for word.

    Show the paragraph to the user exactly as returned. Do not summarise or
    reword it.
    """
    try:
        goal = storage.read_goal(track)
        tracks = storage.list_tracks()
    except storage.StorageError as e:
        raise ToolError(str(e)) from e

    if goal is None:
        have = ", ".join(tracks) if tracks else "none"
        return (
            f'No goal is stored for the track "{track.strip()}". '
            f"Tracks that have a goal: {have}. "
            "To capture one, the user can ask to start the fidefaber goal interview."
        )

    return (
        f'Goal for the track "{goal.track}", set {goal.set_at}.\n'
        f"File: {goal.path}\n"
        "The stored text, word for word:\n\n"
        f"{goal.paragraph}"
    )


@tool()
def use_track(track: str, folder: str = "") -> str:
    """Tell the handbrake which track a folder works on.

    Give `folder` as the full path of the session's working folder. Leave it
    empty to make `track` the default for the whole repository. Sessions in a
    folder with no track are not checked by the handbrake.
    """
    try:
        path = storage.set_track(track, folder or None)
        tracks = storage.read_tracks()
    except storage.StorageError as e:
        raise ToolError(str(e)) from e
    where = f"the folder {Path(folder).expanduser().resolve()}" if folder else "every folder of this repository that has no track of its own"
    lines = [f"  {f} -> {t}" for f, t in sorted(tracks["folders"].items())] or ["  (no folders mapped)"]
    return (
        f'The handbrake now checks {where} against the goal for "{track.strip()}".\n'
        f"File: {path}\n"
        f"Default track: {tracks['default'] or 'none'}\n"
        "Folders:\n" + "\n".join(lines)
    )


@tool()
def allow_detour(track: str, detour: str) -> str:
    """Record a detour the user allows, so the handbrake does not raise it again.

    Only call this after the user has said in the chat that they allow this
    detour. `detour` is one plain sentence saying what is allowed.
    """
    session = handbrake.session_now()
    step = handbrake.detour_step(session)
    try:
        box = storage.take_detour_box(session, track, detour)
        path, _ = storage.add_detour(
            track, detour, session,
            answers=step.get("id"), step=step.get("step") or None,
            wording="by Claude; allowed by the user in the confirm box" if box else "by Claude",
            seen=("the confirm box was put up for this sentence, and the tool then ran" if box
                  else "the tool ran; fidefaber did not see a confirm box for this sentence"),
            session_seen="the session this server last heard from through a hook" if session else "no hook had reached this server yet",
        )
        handbrake.detour_recorded(session)
        detours = storage.allowed_detours(storage.check_track(track))
    except storage.StorageError as e:
        raise ToolError(str(e)) from e
    listed = "\n".join(f"  - {d}" for d in detours)
    return (
        f'Recorded as an allowed detour for the track "{track.strip()}".\n'
        f"File: {path}\n"
        f"All allowed detours for this track:\n{listed}\n"
        "If a plan was stopped for this, put it up again now."
    )


def file_or_notebook(file: str, notebook: str) -> str:
    """The changed file: NotebookEdit names it in notebook_path, the other file tools in file_path (review, medium 7)."""
    if file and not file.startswith("${"):
        return file
    return notebook if notebook and not notebook.startswith("${") else file


@tool()
def note_prompt(prompt: str = "", session_id: str = "", transcript: str = "") -> str:
    """Called by a hook when the user sends a prompt. Keeps it for this turn. Judges nothing."""
    return handbrake.note_prompt(prompt, session_id, transcript)


@tool()
def note_stop(session_id: str = "") -> str:
    """Called by a hook when a turn ends. Judges nothing; writes to the record what followed a raise."""
    return handbrake.note_stop(session_id)


@tool()
def note_change(session_id: str = "", file: str = "", tool: str = "", content: str = "", new_string: str = "",
                new_source: str = "", old_string: str = "", agent_id: str = "", notebook: str = "") -> str:
    """Called by a hook after a file change went through. Judges nothing; keeps the change for the turn-end review."""
    text = next((t for t in (content, new_string, new_source) if t and not t.startswith("${")), "")
    return handbrake.note_change(session_id, file_or_notebook(file, notebook), tool, text, old_string, agent_id)


@tool()
async def review_turn(session_id: str = "", folder: str = "", stop_active: str = "") -> str:
    """Called by a hook when a turn ends. Judges everything the turn changed, once. Returns the hook's answer."""
    return await asyncio.to_thread(handbrake.review_turn, session_id, folder, stop_active)


@tool()
async def check_plan(plan: str = "", plan_file: str = "", folder: str = "", session_id: str = "", tool_use: str = "") -> str:
    """Called by a hook when a plan is put up for approval. Returns the hook's answer."""
    received = time.time()
    answer = await asyncio.to_thread(handbrake.check_plan, plan, plan_file, folder, session_id)
    storage.note_answered(session_id, tool_use, received)   # so the waiting hook knows this answer was given
    return answer


@tool()
async def check_change(tool: str = "", file: str = "", folder: str = "", session_id: str = "",
                       content: str = "", new_string: str = "", new_source: str = "", old_string: str = "",
                       notebook: str = "", tool_use: str = "") -> str:
    """Called by a hook before a file is changed. Returns the hook's answer.

    `content`, `new_string` and `new_source` carry the text about to be
    written, whichever the tool in question uses.
    """
    received = time.time()
    text = next((t for t in (content, new_string, new_source) if t and not t.startswith("${")), "")
    answer = await asyncio.to_thread(handbrake.check_change, tool, file_or_notebook(file, notebook), folder, session_id, text, old_string)
    storage.note_answered(session_id, tool_use, received)   # so the waiting hook knows this answer was given, and when
    return answer


if __name__ == "__main__":
    if storage.test_mode() == "no-start":
        sys.exit("fidefaber: the test switch says no-start, so the server does not start.")
    storage.clean_sessions()   # session files older than 7 days (re-check, N3)
    server.run("stdio")
