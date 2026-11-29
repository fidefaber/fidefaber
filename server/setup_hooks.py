"""Print fidefaber's hooks and server registration for this install.

The hooks template (hooks/settings.example.json) holds the placeholder
{{FIDEFABER}} where fidefaber's own folder goes. This script fills in the
folder it sits in, so nothing is tied to one machine. The hooks are in exec
form (a command and its arguments, no shell), so no folder name, however odd,
is ever read by a shell (re-check, N4).

    python server/setup_hooks.py          the settings block, to put in a project's .claude/settings.local.json
    python server/setup_hooks.py --mcp    the command that registers the server for a project

Both use the Python in fidefaber's .venv (made by `uv sync`), unless
--python names another.
"""

import argparse
import json
import shlex
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TEMPLATE = HERE / "hooks" / "settings.example.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--mcp", action="store_true", help="print the server registration command instead")
    parser.add_argument("--python", default=str(ROOT / ".venv" / "bin" / "python"), help="the Python to run fidefaber with")
    args = parser.parse_args()
    if args.mcp:
        print(f"claude mcp add fidefaber -s local -- {shlex.quote(args.python)} {shlex.quote(str(HERE / 'server.py'))}")
        return
    settings = json.loads(TEMPLATE.read_text(encoding="utf-8"))

    def filled(value):
        if isinstance(value, dict):
            return {k: filled(v) for k, v in value.items()}
        if isinstance(value, list):
            return [filled(v) for v in value]
        if isinstance(value, str):   # filled in after the JSON is read: each value stays one whole argument
            return value.replace("{{FIDEFABER}}/.venv/bin/python", args.python).replace("{{FIDEFABER}}", str(ROOT))
        return value
    print(json.dumps(filled(settings), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
