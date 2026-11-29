"""Hook script: always put a real allow box in front of the user before a detour is recorded.

Runs before fidefaber's allow_detour tool. It needs neither the server nor a
model. A hook's "ask" box appears in Auto mode too, so Claude cannot allow a
detour by itself.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    data = json.load(sys.stdin)
    given = data.get("tool_input") or {}
    track = " ".join(str(given.get("track", "")).split()) or "(no track given)"
    detour = " ".join(str(given.get("detour", "")).split()) or "(no description given)"
    try:   # for the record: this box was put up, in this session, for this sentence
        if not os.environ.get("CLAUDE_PROJECT_DIR"):   # the goal belongs to the folder the session started in (re-check, N1)
            os.environ["CLAUDE_PROJECT_DIR"] = str(data.get("cwd", ""))
        import storage
        storage.note_detour_box(str(data.get("session_id", "")), track, detour)
    except Exception:  # noqa: BLE001 - the box matters more than the note
        pass
    reason = (
        f"Handbrake: allow this detour for {track}? {detour}\n\n"
        "Allow records it: the handbrake will not raise this again for this track while the goal stays as it is. "
        "Deny records nothing."
    )
except Exception as e:  # noqa: BLE001 - never silent
    reason = f"Handbrake: a detour is about to be recorded, but its text could not be read ({type(e).__name__}). Allow records it; Deny records nothing."

print(json.dumps({"hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "ask",
    "permissionDecisionReason": reason,
}}))
