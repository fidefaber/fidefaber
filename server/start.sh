#!/bin/sh
# fidefaber's server launcher for the plugin (29 Nov 2026).
#
# With uv there, it starts the real server from the locked files, exactly as
# the plugin did before. Without uv, the real server cannot start, and every
# hook that calls it would fail and show an error each turn, even in a folder
# without a goal. So it starts a stand-in instead (stand_in.awk): it offers only
# the six hook-only tools and answers each with nothing. The stand-in never
# counts as a check: in a folder with a goal the command hooks still refuse
# every step (run.sh), and nothing is written anywhere.
#
# It takes no values at all and reads no input; what Claude Code sends the
# server goes to the server or the stand-in untouched.

[ "$#" -eq 0 ] || { echo "fidefaber: the server launcher takes no values" >&2; exit 1; }
here=$(cd "$(dirname "$0")" && pwd -P) || exit 1
root=$(cd "$here/.." && pwd -P) || exit 1
if command -v uv >/dev/null 2>&1; then
  exec uv run --frozen --no-dev --quiet --project "$root" python "$here/server.py"
fi
exec /usr/bin/awk -f "$here/stand_in.awk"
