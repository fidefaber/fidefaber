"""Hook script: the handbrake's words reach the user, whatever Claude does with them.

When a plan is refused, the handbrake's block (the text between its marks) is
kept in a small file for the session. This script needs neither the server nor
a model. It runs at two moments:

  when Claude wants to end its turn (Stop)
      The block is in Claude's reply, word for word: done, the file is removed.
      It is not: the turn may not end; Claude is told to put the block in its
      reply. After MAX_TRIES refusals the script gives up, says so in the log,
      and puts the block in front of the user itself as a system message.
  before a question dialog (AskUserQuestion)
      While the block has not been shown, no dialog: the user would be asked
      to choose without having seen what the handbrake said.

Spaces and line breaks are not compared: a reply that reflows the block still counts.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

MAX_TRIES = 3


def squeezed(text: str) -> str:
    return " ".join(str(text).split())


def main() -> None:
    data = json.load(sys.stdin)
    event = data.get("hook_event_name", "")
    session = str(data.get("session_id", ""))
    folder = str(data.get("cwd", "") or os.environ.get("CLAUDE_PROJECT_DIR", ""))   # Claude's current folder: which track
    if not os.environ.get("CLAUDE_PROJECT_DIR"):   # the goal belongs to the folder the session started in (re-check, N1)
        os.environ["CLAUDE_PROJECT_DIR"] = folder
    import storage

    waiting = storage.to_show(session)
    if waiting is None:
        return
    block = waiting["block"]
    track = storage.track_for(folder)

    if event == "PreToolUse":
        storage.record("shown", session, track, answers=waiting.get("answers") or None, outcome="dialog refused",
                       note="Claude wanted to open a question dialog; refused, because the handbrake's block had not been shown yet")
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                "fidefaber: no question dialog yet. The user has not been shown the handbrake's block. "
                "Write a reply that contains the block below exactly as written, marker lines included, "
                "then ask your question in plain text after it and end your turn.\n\n" + block
            ),
        }}))
        return
    if event != "Stop":
        return

    if squeezed(block) in squeezed(data.get("last_assistant_message", "")):
        storage.clear_to_show(session)
        storage.record("shown", session, track, answers=waiting.get("answers") or None, outcome="shown", tries=int(waiting.get("tries", 0)),
                       note="Claude's reply contains the handbrake's block word for word")
        return

    tries = storage.count_show_try(session)
    if tries > MAX_TRIES:
        storage.clear_to_show(session)
        storage.record("shown", session, track, answers=waiting.get("answers") or None, outcome="gave up", tries=MAX_TRIES,
                       note=f"Claude's reply did not contain the block after {MAX_TRIES} tries; shown as a system message instead")
        print(json.dumps({"systemMessage": "fidefaber: Claude did not repeat the handbrake's words. Here they are, unchanged:\n\n" + block}))
        return
    storage.record("shown", session, track, answers=waiting.get("answers") or None, outcome="held", tries=tries,
                   note=f"turn not ended (try {tries}): Claude's reply did not contain the handbrake's block")
    print(json.dumps({"decision": "block", "reason": (
        "fidefaber: your reply did not contain the handbrake's block word for word, so the turn cannot end yet. "
        "Reply now with the block below exactly as written, marker lines included, nothing changed or left out. "
        "You may add your own words after it, not in its place.\n\n" + block
    )}))

try:
    main()
except Exception:  # noqa: BLE001 - a broken script must never hold a turn open
    pass
