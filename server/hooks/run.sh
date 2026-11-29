#!/bin/sh
# fidefaber's hook launcher (security review, high 1, with the condition of 28 Nov 2026).
#
# A hook that fails before a tool call blocks that call (onFailure "block"). A
# broken fidefaber must never block work in a folder without a goal, so every
# command hook starts here: where the project has no .fidefaber folder, this
# exits at once and says nothing, so it cannot fail there. Only where a goal
# can exist does it start the hook script, and a failure there blocks.
#
# It takes fixed values only, all written in the hook settings: the name of one
# of fidefaber's own hook scripts, the hook's event, and for a manual install
# the Python to run it with. It reads no hook input (what Claude Code hands the
# hook goes through to the script untouched), no file names and no tool input.
# The project folder is the one the session started in, which Claude Code puts
# in CLAUDE_PROJECT_DIR, the same folder the server works from; only when that
# is unset, the folder the hook runs in. Claude's current folder moves with `cd`
# and /add-dir, so it is not used to decide (re-check, N1). The variable is only
# ever a quoted path.
#
# Without uv (29 Nov 2026), it says so in plain words instead of failing:
#   in a goal folder      every step is refused, and the user is told at
#                         each prompt; Bash too, so uv is installed from a
#                         session in a folder without a goal
#   without a goal        one notice when a session starts (uv_notice), and
#                         nothing is ever blocked

case "$1" in
  check_running.py|confirm_detour.py|guard_files.py|hook_only.py|note_box.py|note_shell.py|show_words.py|uv_notice) ;;
  *) echo "fidefaber: not one of fidefaber's hook scripts" >&2; exit 1 ;;
esac
case "$2" in
  SessionStart|UserPromptSubmit|PreToolUse|PostToolUse|PermissionRequest|Stop) ;;
  *) echo "fidefaber: not one of the hook events fidefaber uses" >&2; exit 1 ;;
esac

# Where .fidefaber lives: the repository's main folder (shared by its worktrees),
# else the folder itself. The same rule as server/storage.py.
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE GIT_CEILING_DIRECTORIES
if [ -n "$CLAUDE_PROJECT_DIR" ]; then
  project="$CLAUDE_PROJECT_DIR"
else
  project=.
fi
common=$(git -C "$project" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)
case "$common" in
  */.git) main=${common%/.git} ;;
  *) main=$(cd "$project" 2>/dev/null && pwd -P) ;;
esac
goal=no
[ -n "$main" ] && [ -d "$main/.fidefaber" ] && goal=yes

uv_missing=no
[ -z "$3" ] && ! command -v uv >/dev/null 2>&1 && uv_missing=yes

if [ "$1" = uv_notice ]; then
  # never blocks: SessionStart cannot, and this always exits 0
  if [ "$goal" = no ] && [ "$uv_missing" = yes ]; then
    cat <<'EOF'
{"systemMessage": "fidefaber needs uv, and it is not installed. Ask Claude: 'install uv for me', then restart the session."}
EOF
  fi
  exit 0
fi

[ "$goal" = yes ] || exit 0

if [ "$uv_missing" = yes ]; then
  case "$2" in
    PreToolUse) cat <<'EOF'
{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "fidefaber needs uv, and it is not installed. Start a session in a folder without a fidefaber goal, ask Claude: 'install uv for me', then restart the session here."}}
EOF
      ;;
    UserPromptSubmit) cat <<'EOF'
{"systemMessage": "fidefaber needs uv, and it is not installed. Start a session in a folder without a fidefaber goal, ask Claude: 'install uv for me', then restart the session here."}
EOF
      ;;
  esac
  exit 0
fi

here=$(cd "$(dirname "$0")" && pwd -P) || exit 1
if [ -n "$3" ]; then
  exec "$3" "$here/$1"
fi
exec uv run --no-project --quiet --python 3.13 python "$here/$1"
