"""Hook script: show the user a box when Claude is about to change fidefaber's own files.

Runs before Edit, Write and NotebookEdit, and before shell commands that
mention .fidefaber. It needs neither the server nor a model. For shell
commands it is best effort: it looks for signs of writing, and a command
that only reads passes without a box.
"""

import json
import re
import sys

WRITING = re.compile(r">|\b(rm|mv|cp|tee|touch|mkdir|rmdir|chmod|ln|truncate|dd|install|rsync|sed\s+-i|perl\s+-i|python3?|node|git\s+(rm|mv|clean|checkout|restore|reset|stash))\b")


def decide(data: dict) -> str | None:
    tool = data.get("tool_name", "")
    given = data.get("tool_input") or {}
    if tool == "Bash":
        command = str(given.get("command", ""))
        # Sending errors or output to nowhere is not writing.
        visible = re.sub(r"\d?>&\d|\d?>\s*/dev/null", " ", command)
        if ".fidefaber" in command and WRITING.search(visible):
            return f"Handbrake: this command may change fidefaber's own files (the goal, the allowed detours or the log). {' '.join(command.split())[:300]}"
        return None
    path = str(given.get("file_path") or given.get("notebook_path") or "")
    if "/.fidefaber/" in path or path.startswith(".fidefaber/"):
        return f"Handbrake: Claude is about to change one of fidefaber's own files directly: {path}"
    return None


try:
    reason = decide(json.load(sys.stdin))
except Exception as e:  # noqa: BLE001 - never silent
    reason = f"Handbrake: could not check whether this changes fidefaber's own files ({type(e).__name__})."

if reason:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "ask",
        "permissionDecisionReason": reason + "\n\nAllow lets it through. Deny stops it.",
    }}))
