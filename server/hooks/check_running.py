"""Hook script: say so, out loud, when fidefaber's server is not running for this session.

Without the server every other fidefaber hook fails without a word and
nothing is checked. This script needs neither the server nor a model. The
server signs in (one small file per session) each time a hook reaches it;
this script looks for that sign-in.

It runs at four moments:
  when the user sends a prompt     forget what was shown in the turn before
  before a file change             no sign-in: an allow box, "HANDBRAKE IS NOT RUNNING"
  after a file change              the user clicked Allow: the rest of the turn passes
  before plan approval             no sign-in: the plan is refused once, saying so

Before a file change and before plan approval it also waits for the server's
answer to that very tool call. The server's own hook (check_change, check_plan)
fails without a word when its tool errs or times out, and it cannot be made to
block, because then a missing server would block every folder. So when the
server is running but its answer to this call never comes, this script puts up
a box saying the handbrake could not check (security review, high 1).

A folder with no track is not checked by the handbrake, so nothing is said there.
"""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

MESSAGE = (
    "HANDBRAKE IS NOT RUNNING: fidefaber's server is not connected to this session, "
    "so nothing is being checked against the goal."
)
WAIT_SECONDS = 2.0   # the server may be signing in at this very moment
ANSWER_SECONDS = 35.0   # the server's own hook gives up after 30 seconds
COULD_NOT = ("HANDBRAKE COULD NOT CHECK THIS: fidefaber's server is running, but its answer to this step never came "
             "(its check failed or took too long).\n\n"
             "THE GAP:\nNot known. Nothing was judged.\n\nYOUR CHOICE:\nThe handbrake neither allows nor refuses this step. You decide.")


def answer(decision: str, reason: str, system_message: str = "") -> None:
    out: dict = {"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": reason,
    }}
    if system_message:
        out["systemMessage"] = system_message   # straight to the user, past Claude
    print(json.dumps(out))


def main() -> None:
    started = time.time()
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
        session = "unknown-session"
    marker = storage.sessions_folder() / f"{session}.not-running"

    def shown() -> dict:
        try:
            return json.loads(storage.read_text(marker))
        except (OSError, ValueError, storage.StorageError):
            return {}

    def remember(**fields) -> None:
        marker.parent.mkdir(parents=True, exist_ok=True)
        storage.write_text(marker, json.dumps({**shown(), **fields}))

    track = storage.track_for(folder)

    def not_through(seen: str) -> None:
        """A NOT RUNNING box that was not allowed: write down that the change did not go through."""
        was = shown()
        if was.get("changes") != "asked":
            return
        after = storage.file_state(was["file"]) if was.get("file") else {"exists": None}
        storage.record("choice", session, track, answers=was.get("id"), choice="did not go through", seen=seen,
                       file=was.get("file"), file_before=was.get("before"), file_after=after, file_changed=after != was.get("before"))

    if event == "UserPromptSubmit":
        not_through("the next prompt arrived and the change had not gone through")
        marker.unlink(missing_ok=True)
        return

    running = storage.signed_in(session)
    if not running and event == "PreToolUse":
        deadline = time.monotonic() + WAIT_SECONDS
        while not running and time.monotonic() < deadline:
            time.sleep(0.2)
            running = storage.signed_in(session)
    if running:
        marker.unlink(missing_ok=True)
        tool_use = str(data.get("tool_use_id", ""))
        if event != "PreToolUse" or not tool_use or not storage.SESSION_PATTERN.match(tool_use):
            return
        deadline = time.monotonic() + ANSWER_SECONDS
        while not storage.take_answered(session, tool_use, started):
            if time.monotonic() >= deadline:
                unanswered(session, track, data)
                return
            time.sleep(0.2)
        return

    tool = data.get("tool_name", "")
    given = data.get("tool_input") or {}
    file = str(given.get("file_path") or given.get("notebook_path") or "")

    if event == "PostToolUse":
        if shown().get("changes") == "asked":
            storage.record("choice", session, track, answers=shown().get("id"), choice="allowed once",
                           seen="the change went through: the hook after the file change fired", file=file,
                           file_before=shown().get("before"), file_after=storage.file_state(file) if file else {"exists": None},
                           note="not checked; the rest of this turn passes unchecked; Claude was told")
            remember(changes="allowed")
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": (
                "fidefaber: the handbrake is NOT RUNNING in this session, so this file change was not checked against the goal. "
                "The user was shown a box saying so and clicked Allow; the rest of this turn also goes unchecked. "
                "When you report on this turn, say that the handbrake was not running."
            )}}))
        return
    if event != "PreToolUse":
        return

    if tool == "ExitPlanMode":
        if shown().get("plan"):
            storage.record("verdict", session, track, moment="plan approval", verdict="not judged", answers=shown().get("plan_id"),
                           note="handbrake not running; plan put up again: let through unchecked")
            return
        entry = storage.record("failure", session, track, moment="plan approval", verdict="not running", shown_as="refusal",
                               message=MESSAGE, note="fidefaber's server had not signed in for this session")
        remember(plan=True, plan_id=entry)
        words = (f"=== HANDBRAKE ===\n{MESSAGE} This plan was not judged. "
                 "To get the handbrake back, start a new session.\n=== END HANDBRAKE ===")
        storage.set_to_show(session, words, entry)
        answer("deny", (
            "The fidefaber handbrake is not running in this session, so it could not check this plan. "
            "Your reply must contain the text between the two marker lines exactly as written, marker lines included: "
            "the same words, nothing left out, no summary in its place. fidefaber checks your reply for it and does not "
            "let the turn end without it. "
            f"Then put the same plan up again unchanged; it will go through unchecked.\n\n{words}"
        ), words)
        return

    try:
        if (Path.home() / ".claude" / "plans").resolve() in Path(file).expanduser().resolve().parents:
            return   # Claude's own plan file: said at plan approval instead
    except (OSError, RuntimeError):
        pass
    if shown().get("changes") == "allowed":
        return
    before = storage.file_state(file) if file else {"exists": None}
    entry = storage.record("failure", session, track, moment="file change", verdict="not running", shown_as="box", tool=tool, file=file,
                           file_before=before, message=MESSAGE, note="fidefaber's server had not signed in for this session")
    remember(changes="asked", id=entry, file=file, before=before)
    answer("ask", (
        f"{MESSAGE}\n\nAllow lets this change and the rest of this turn through unchecked. Deny stops it. "
        "To get the handbrake back, start a new session."
    ))


def unanswered(session: str, track: str | None, data: dict) -> None:
    """The server's answer to this tool call never came: say so, and let the user decide."""
    import storage
    tool = data.get("tool_name", "")
    given = data.get("tool_input") or {}
    file = str(given.get("file_path") or given.get("notebook_path") or "")
    entry = storage.record("failure", session, track, moment="plan approval" if tool == "ExitPlanMode" else "file change",
                           verdict="could not check", shown_as="refusal" if tool == "ExitPlanMode" else "box", tool=tool, file=file or None,
                           message=COULD_NOT, note="the server was running, but its answer to this tool call did not arrive within "
                                                   f"{ANSWER_SECONDS:g} seconds")
    if tool == "ExitPlanMode":
        words = f"=== HANDBRAKE ===\n{COULD_NOT}\n=== END HANDBRAKE ==="
        storage.set_to_show(session, words, entry)
        answer("deny", ("The fidefaber handbrake could not check this plan. Your reply must contain the text between the two marker "
                        "lines exactly as written, marker lines included. Then put the same plan up again unchanged.\n\n" + words), words)
        return
    answer("ask", f"{COULD_NOT}\n\nAllow lets this change through unchecked. Deny stops it.")


try:
    main()
except Exception as e:  # noqa: BLE001 - never silent where a box can be shown
    try:
        answer("ask", f"HANDBRAKE: could not find out whether fidefaber is running ({type(e).__name__}: {e}). Nothing may be checked. Allow lets this through. Deny stops it.")
    except Exception:  # noqa: BLE001
        pass
