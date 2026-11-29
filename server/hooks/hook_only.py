"""Hook script: refuse Claude's own calls to the tools that only fidefaber's hooks may call.

note_prompt, note_change, note_stop, check_plan, check_change and review_turn
are ordinary MCP tools, because that is how a hook reaches the server. Claude
must not call them itself: it could hand the judge a made-up request, reset a
turn, or run the turn-end review early (security review, medium 5). The hooks
call these tools directly, not through Claude's tool calls, so this script
never sees them; it sees only Claude's own calls, and refuses each one.

It needs neither the server nor a model.
"""

import json
import sys

HOOK_ONLY = {"note_prompt", "note_change", "note_stop", "check_plan", "check_change", "review_turn"}
PREFIXES = ("mcp__plugin_fidefaber_fidefaber__", "mcp__fidefaber__")   # plugin, manual install


def refuses(tool: str) -> bool:
    return any(tool.startswith(p) and tool[len(p):] in HOOK_ONLY for p in PREFIXES)


try:
    tool = str(json.load(sys.stdin).get("tool_name", ""))
except Exception:  # noqa: BLE001 - when in doubt, refuse
    tool = PREFIXES[0] + "note_prompt"

if refuses(tool):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": (f"fidefaber: {tool.rsplit('__', 1)[-1]} is called by fidefaber's own hooks only. "
                                     "Claude may not call it. Nothing was done."),
    }}))
