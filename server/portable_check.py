"""Checks for slice G, step 3: fidefaber runs from wherever it is installed.

No model is called: where a judge is needed, a stand-in `claude` written by
this check answers instead. Proves:
- no shipped file holds a path of one person's machine;
- the settings, their defaults and their overrides (server/settings.py);
- the judge-call limit pauses judging and says so plainly, never passing a step;
- a missing `claude` command gives a clear error;
- setup_hooks.py fills in the hooks from where fidefaber sits.

Slice G, step 4, the plugin:
- the plugin manifest and the marketplace file follow Claude Code's documented rules;
- the hooks and the server resolve to the plugin's own folder, and are started with uv from the locked files;
- the plugin's hooks are the manual install's hooks, with only the plugin naming changed;
- the three settings reach the server from the plugin's user settings;
- in a plugin install the judge's folder is in the plugin's data folder;
- a folder with no goal stays untouched: no hook and no server tool writes anything there.
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from mcp import Client
from mcp.client.stdio import StdioServerParameters

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
GOAL = "A garden shed for me and my partner. When it is finished we can store two bikes, the tools and the lawnmower, dry and locked. Deliberately not part of it: no electricity, no windows. It is done when everything fits, it locks, and it stays dry through a rainy week."
ONE_OFFS = ["server/efix_run.py", "server/replay.py", "server/judge_proof.py", "server/judge_proof_server.py",
            "server/test_click.py", "server/session_check.py"]
# A home folder on a Mac or on Linux, written so this file does not hold one itself.
HOME_PATH = re.compile("/" + "Users/[A-Za-z0-9._-]+|/" + "home/[A-Za-z0-9._-]+")
results: list[tuple[str, bool]] = []

# The guard: in this check, and in every server it starts, nothing may start a real `claude`, whatever
# the code under test does. Only the stand-in this check writes may run. Each blocked start is written down.
GUARD = r'''
import os, subprocess
_real_popen = subprocess.Popen
class _Guarded(_real_popen):
    def __init__(self, args, *rest, **named):
        first = args[0] if isinstance(args, (list, tuple)) and args else str(args).split(" ")[0]
        allowed = os.environ.get("FIDEFABER_TEST_STAND_IN", "")
        real = os.path.realpath(str(first))
        claude_like = (os.path.basename(str(first)) == "claude" or "/claude/versions/" in real or "claude-code" in real)
        if claude_like and not (allowed and real == os.path.realpath(allowed)):
            with open(os.environ["FIDEFABER_TEST_BLOCKED"], "a") as f:
                f.write(str(first) + "\n")
            raise OSError("blocked by the test: only the stand-in claude may run")
        super().__init__(args, *rest, **named)
subprocess.Popen = _Guarded
'''
GUARD_FOLDER = Path(tempfile.mkdtemp(prefix="fidefaber-guard-"))
BLOCKED = GUARD_FOLDER / "blocked.txt"
os.environ["FIDEFABER_TEST_BLOCKED"] = str(BLOCKED)
os.environ["FIDEFABER_TEST_STAND_IN"] = ""
# No real claude on PATH or in a home folder, for this check and anything it starts.
os.environ["PATH"] = "/usr/bin:/bin"
os.environ["HOME"] = str(GUARD_FOLDER)
exec(GUARD)


def blocked() -> list[str]:
    return BLOCKED.read_text().splitlines() if BLOCKED.is_file() else []


def check(name: str, ok: bool) -> None:
    results.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name)


def shipped() -> list[str]:
    listing = ROOT / "ships.txt"
    if not listing.is_file():
        return []
    return [line.strip() for line in listing.read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]


def stand_in_claude(folder: Path, verdict: str = "fits") -> Path:
    """A stand-in for the `claude` command: answers like the judge, calls no model."""
    answer = {"does": "(stand-in claude) stores the bikes.", "must_not": [], "verdict": verdict, "gap": ""}
    path = folder / "claude"
    init = {"type": "system", "subtype": "init", "tools": ["StructuredOutput"], "mcp_servers": [], "slash_commands": [], "model": "x", "cwd": "."}
    path.write_text("#!/bin/sh\ncat > /dev/null\necho '" + json.dumps(init) + "'\necho '" + json.dumps({"type": "result", "structured_output": answer}) + "'\n")
    path.chmod(0o755)
    return path


def with_settings(**values: str):
    """Run a few lines with these environment settings, then put the environment back."""
    class Scope:
        def __enter__(self):
            self.before = {k: os.environ.get(k) for k in values}
            os.environ.update(values)

        def __exit__(self, *_):
            for k, v in self.before.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    return Scope()


def limit_words() -> None:
    """At the judge-call limit, the user is told the name of the setting they actually have."""
    import handbrake
    with with_settings(CLAUDE_PLUGIN_DATA="/tmp/fidefaber-data"):
        plugin = handbrake.raise_the_limit()
    with with_settings(CLAUDE_PLUGIN_DATA=""):
        manual = handbrake.raise_the_limit()
    check("at the limit, a plugin install names its judge_call_limit setting, not the server's variable",
          "judge_call_limit" in plugin and "FIDEFABER_JUDGE_LIMIT" not in plugin and "ask Claude" in plugin)
    check("at the limit, a manual install still names FIDEFABER_JUDGE_LIMIT", "FIDEFABER_JUDGE_LIMIT" in manual)


def files_and_settings() -> None:
    # ---- what ships
    listed = shipped()
    check("ships.txt lists the files that ship, and each one exists", bool(listed) and all((ROOT / f).exists() for f in listed))
    check("the one-off scripts for our own testing are not shipped", bool(listed) and not any(f in listed for f in ONE_OFFS))
    found = []
    for f in listed:
        path = ROOT / f
        for file in (sorted(path.rglob("*")) if path.is_dir() else [path]):
            if file.is_file():
                text = file.read_text(encoding="utf-8", errors="replace")
                found += [f"{file.relative_to(ROOT)}: {m}" for m in HOME_PATH.findall(text)]
    check("no shipped file holds a home-folder path such as one person's machine", bool(listed) and not found)
    for line in found[:5]:
        print(f"      | {line}")

    # ---- settings
    try:
        import settings
    except ImportError:
        check("server/settings.py exists", False)
        return
    settings.fallbacks = lambda: []   # block the usual places: only the stand-in may be found
    clean = {k: "" for k in ("FIDEFABER_JUDGE_MODEL", "FIDEFABER_JUDGE_LIMIT", "FIDEFABER_CLAUDE")}
    with with_settings(**clean):
        check("default judge model: claude-fable-5-2", settings.judge_model() == "claude-fable-5-2")
        check("default judge-call limit: 200", settings.judge_limit() == 200)
    with with_settings(FIDEFABER_JUDGE_MODEL="claude-other-1", FIDEFABER_JUDGE_LIMIT="7"):
        import judge
        check("FIDEFABER_JUDGE_MODEL and FIDEFABER_JUDGE_LIMIT override the defaults",
              settings.judge_model() == "claude-other-1" and settings.judge_limit() == 7)
        command = judge.command("/bin/claude")
        check("the judge is started with the model from the setting", command[command.index("--model") + 1] == "claude-other-1")
    with with_settings(FIDEFABER_JUDGE_LIMIT="lots"):
        try:
            settings.judge_limit()
            ok = False
        except settings.SettingsError as e:
            ok = "FIDEFABER_JUDGE_LIMIT" in str(e)
        check("a judge-call limit that is not a number is a clear error, naming the setting", ok)
    with tempfile.TemporaryDirectory() as top:
        fake = stand_in_claude(Path(top))
        with with_settings(FIDEFABER_CLAUDE=str(fake), FIDEFABER_TEST_STAND_IN=str(fake)):
            check("FIDEFABER_CLAUDE sets the path to the claude command", settings.claude_path() == str(fake))
        with with_settings(FIDEFABER_CLAUDE="", PATH=top):
            check("by default the claude command is found on PATH", settings.claude_path() == str(fake))

    # ---- a missing claude
    import judge
    with with_settings(FIDEFABER_CLAUDE="/nonexistent/claude"):
        v = judge.judge(GOAL, "a step")
        check("FIDEFABER_CLAUDE pointing at nothing: a clear error that names the setting and the path",
              "FIDEFABER_CLAUDE" in v.error and "/nonexistent/claude" in v.error and not v.verdict)
    with tempfile.TemporaryDirectory() as empty, with_settings(FIDEFABER_CLAUDE="", PATH=empty, HOME=empty):
        v = judge.judge(GOAL, "a step")
        check("no claude on PATH: a clear error saying to put it on PATH or set FIDEFABER_CLAUDE",
              "not found" in v.error and "PATH" in v.error and "FIDEFABER_CLAUDE" in v.error and not v.verdict)


async def call(client: Client, name: str, /, **arguments) -> str:
    result = await client.call_tool(name, arguments)
    return result.content[0].text if result.content else ""


async def through_the_server() -> None:
    with tempfile.TemporaryDirectory() as top:
        top = Path(top).resolve()
        project = top / "project"
        project.mkdir()
        fake = stand_in_claude(top)
        env = {"CLAUDE_PROJECT_DIR": str(project), "FIDEFABER_CLAUDE": str(fake), "FIDEFABER_JUDGE_LIMIT": "2",
               "FIDEFABER_TEST_STAND_IN": str(fake), "FIDEFABER_TEST_BLOCKED": str(BLOCKED),
               "FIDEFABER_TEST_SWITCH": str(top / "test-switch"), "HOME": str(GUARD_FOLDER), "PATH": "/usr/bin:/bin"}
        # The server starts behind the same guard: it cannot start a real claude, whatever its code does.
        boot = GUARD + f"\nimport runpy, sys\nsys.argv = [{str(HERE / 'server.py')!r}]\nsys.path.insert(0, {str(HERE)!r})\nrunpy.run_path(sys.argv[0], run_name='__main__')\n"
        server = StdioServerParameters(command=sys.executable, args=["-c", boot], env=env)
        async with Client(server) as client:
            await call(client, "save_goal", track="garden-shed", paragraph=GOAL)
            await call(client, "use_track", track="garden-shed")
            record = project / ".fidefaber" / "record.jsonl"
            # an older record with real judge calls does not count: the counter starts now
            with record.open("a") as f:
                for _ in range(5):
                    f.write(json.dumps({"kind": "verdict", "judge": {"verdict": "fits", "stand_in": False}}) + "\n")
            answers = []
            for i in range(3):
                await call(client, "note_prompt", prompt=f"step {i}", session_id=f"p{i}")
                answers.append(await call(client, "check_change", tool="Write", file=str(project / f"f{i}.md"),
                                          folder=str(project), session_id=f"p{i}", content="bikes"))
            first_two = [json.loads(a)["hookSpecificOutput"].get("permissionDecision", "") for a in answers[:2]]
            third = json.loads(answers[2])["hookSpecificOutput"] if answers and len(answers) == 3 else {}
            check("the counter starts fresh: an older record's judge calls do not count, so the first two steps are judged and pass",
                  first_two == ["", ""])
            reason = third.get("permissionDecisionReason", "")
            check("at the limit, judging pauses and the user is told plainly, with the box: nothing is passed as fine",
                  third.get("permissionDecision") == "ask" and reason.startswith("HANDBRAKE COULD NOT CHECK THIS: the judge-call limit")
                  and "FIDEFABER_JUDGE_LIMIT" in reason and "2" in reason)
            entries = [json.loads(line) for line in record.read_text().splitlines()]
            last = entries[-1]
            check("the record writes the paused step as 'could not check', not as a pass",
                  last.get("kind") == "failure" and last.get("verdict") == "could not check" and "limit" in (last.get("message") or ""))
            counter = project / ".fidefaber" / "judge-calls.json"
            counted = json.loads(counter.read_text()) if counter.is_file() else {}
            check("the counter is kept per project in .fidefaber/judge-calls.json, with when it started",
                  counted.get("calls") == 2 and bool(counted.get("since")))
            (top / "test-switch").write_text("fits")
            await call(client, "note_prompt", prompt="stand-in", session_id="p9")
            a = json.loads(await call(client, "check_change", tool="Write", file=str(project / "s.md"), folder=str(project),
                                      session_id="p9", content="bikes"))["hookSpecificOutput"]
            check("the test switch's stand-in judge is not a judge call: it neither counts nor is paused",
                  a.get("permissionDecision", "") == "" and counter.is_file() and json.loads(counter.read_text()).get("calls") == 2)


PLUGIN = "fidefaber"
SERVER = f"plugin:{PLUGIN}:{PLUGIN}"
TOOL_PREFIX = f"mcp__plugin_{PLUGIN}_{PLUGIN}__"
PLUGIN_FILES = [".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", "hooks/hooks.json"]
OPTION_KEYS = {"type", "title", "description", "required", "default", "options", "multiple", "sensitive", "min", "max"}
SETTING_FOR = {"FIDEFABER_JUDGE_MODEL": "judge_model", "FIDEFABER_JUDGE_LIMIT": "judge_call_limit", "FIDEFABER_CLAUDE": "claude_path"}


def read_json(relative: str) -> dict:
    try:
        return json.loads((ROOT / relative).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def plugin_root_path(value: str) -> Path | None:
    """A ${CLAUDE_PLUGIN_ROOT} path as it lands on disk; None if it is not one."""
    if not value.startswith("${CLAUDE_PLUGIN_ROOT}/"):
        return None
    return (ROOT / value.removeprefix("${CLAUDE_PLUGIN_ROOT}/")).resolve()


def inside_root(path: Path | None) -> bool:
    return path is not None and path.is_file() and path.is_relative_to(ROOT.resolve())


def plugin_files() -> None:
    manifest = read_json(".claude-plugin/plugin.json")
    options = manifest.get("userConfig") or {}
    check("the plugin manifest: name fidefaber, version 0.0.1, an author, MIT",
          manifest.get("name") == PLUGIN and manifest.get("version") == "0.0.1"
          and bool((manifest.get("author") or {}).get("name")) and manifest.get("license") == "MIT")
    version = '"' + manifest.get("version", "") + '"'
    check("the same version everywhere it is stated: pyproject, uv.lock, the stand-in server, the README, the CHANGELOG's top entry",
          f"\nversion = {version}" in (ROOT / "pyproject.toml").read_text()
          and f'name = "fidefaber"\nversion = {version}' in (ROOT / "uv.lock").read_text()
          and f'\\"version\\":\\"{manifest.get("version")}\\"' in (HERE / "stand_in.awk").read_text()
          and f"version {manifest.get('version')}." in (ROOT / "README.md").read_text()
          and (ROOT / "CHANGELOG.md").read_text().split("\n## ", 2)[1].startswith(manifest.get("version", "") + "\n"))
    check("the plugin's user settings: judge_model, judge_call_limit, claude_path, each in the documented shape",
          set(options) == set(SETTING_FOR.values())
          and all({"type", "title", "description"} <= set(o) and set(o) <= OPTION_KEYS
                  and o["type"] in {"string", "number", "boolean", "directory", "file"} and not o.get("sensitive")
                  for o in options.values())
          and options.get("judge_model", {}).get("default") == "claude-fable-5-2"
          and options.get("judge_call_limit", {}).get("default") == 200 and options.get("judge_call_limit", {}).get("min") == 0)
    market = read_json(".claude-plugin/marketplace.json")
    entries = market.get("plugins") or []
    check("the marketplace file: a name, an owner, and fidefaber at the repository root (source ./)",
          bool(market.get("name")) and bool((market.get("owner") or {}).get("name"))
          and len(entries) == 1 and entries[0].get("name") == PLUGIN and entries[0].get("source") == "./")
    check("the server is declared in the manifest only, not in a root .mcp.json that would load in this repository itself",
          not (ROOT / ".mcp.json").exists() and PLUGIN in (manifest.get("mcpServers") or {}))

    server = (manifest.get("mcpServers") or {}).get(PLUGIN) or {}
    args = server.get("args") or []
    env = server.get("env") or {}
    start = plugin_root_path(args[0]) if len(args) == 1 else None
    check("the server starts through fidefaber's own launcher in the plugin's folder (uv from the locked files, or the stand-in without uv)",
          server.get("command") == "/bin/sh" and inside_root(start) and start == (HERE / "start.sh").resolve()
          and "uv run --frozen --no-dev --quiet --project" in start.read_text())
    check("the server's Python environment lives in the plugin's data folder, never in its own folder",
          env.get("UV_PROJECT_ENVIRONMENT", "").startswith("${CLAUDE_PLUGIN_DATA}/")
          and env.get("CLAUDE_PLUGIN_DATA") == "${CLAUDE_PLUGIN_DATA}" and env.get("CLAUDE_PROJECT_DIR") == "${CLAUDE_PROJECT_DIR}")
    check("the three settings reach the server from the plugin's user settings",
          all(env.get(var) == "${user_config." + key + "}" for var, key in SETTING_FOR.items()))

    hooks = read_json("hooks/hooks.json").get("hooks") or {}
    every = [(event, g, h) for event, groups in hooks.items() for g in groups for h in g["hooks"]]
    commands = [h for _, _, h in every if h["type"] == "command"]
    launchers = [plugin_root_path(h.get("args", [""])[0]) for h in commands]
    check("14 command hooks, each started by fidefaber's launcher with no shell between (exec form), from the plugin's own folder, "
          "naming one of its scripts (or the uv notice) and the hook's own event",
          len(commands) == 14 and all(h["command"] == "/bin/sh" and len(h.get("args", [])) == 3 for h in commands)
          and all(inside_root(p) and p.name == "run.sh" and p.is_file() for p in launchers)
          and all(h["args"][1] == "uv_notice" or (HERE / "hooks" / h["args"][1]).is_file() for h in commands)
          and all(h["args"][2] == event for event, _, h in every if h["type"] == "command"))
    check("no hook puts a user setting through a shell", not any("${user_config" in h.get("command", "") for h in commands))
    tools = [h for _, _, h in every if h["type"] == "mcp_tool"]
    check("the 6 mcp_tool hooks name the plugin's server as plugin:fidefaber:fidefaber",
          len(tools) == 6 and all(h["server"] == SERVER for h in tools))

    # the plugin's hooks are the manual install's hooks, with only the naming changed
    template = read_json("server/hooks/settings.example.json").get("hooks") or {}

    def shape(groups_by_event: dict, plugin: bool) -> list:
        out = []
        for event, groups in groups_by_event.items():
            for g in groups:
                matcher = g.get("matcher", "")
                if not plugin:
                    matcher = matcher.replace("mcp__fidefaber__", TOOL_PREFIX)
                for h in g["hooks"]:
                    if h["type"] == "mcp_tool":
                        out.append((event, matcher, "tool", h["tool"], json.dumps(h["input"], sort_keys=True), h.get("timeout")))
                    else:
                        name = next((a for a in h.get("args", []) if re.fullmatch(r"\w+\.py", a)), "")
                        out.append((event, matcher, "command", name, "", h.get("timeout")))
        return out
    check("the plugin's hooks match the manual install's template, apart from the plugin naming",
          bool(template) and shape(hooks, True) == shape(template, False))

    listed = shipped()
    check("ships.txt lists the plugin files", all(f in listed for f in PLUGIN_FILES))

    # the judge's folder
    import judge
    with tempfile.TemporaryDirectory() as data, with_settings(CLAUDE_PLUGIN_DATA=data):
        in_plugin = judge.judge_folder() if hasattr(judge, "judge_folder") else None
    with with_settings(CLAUDE_PLUGIN_DATA=""):
        manual = judge.judge_folder() if hasattr(judge, "judge_folder") else None
    check("in a plugin install the judge's folder is in the plugin's data folder; a manual install keeps its place",
          in_plugin == Path(data) / "judge" and manual == ROOT / "judge")

    # the detour box is noted under the plugin's tool name too
    with tempfile.TemporaryDirectory() as top:
        project = Path(top).resolve()
        (project / ".fidefaber").mkdir()
        hook = {"hook_event_name": "PermissionRequest", "session_id": "s1", "cwd": str(project),
                "tool_name": TOOL_PREFIX + "allow_detour", "tool_input": {"detour": "a bike rack"}}
        subprocess.run([sys.executable, str(HERE / "hooks" / "note_box.py")], input=json.dumps(hook), text=True,
                       capture_output=True, timeout=20, env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)})
        record = project / ".fidefaber" / "record.jsonl"
        lines = [json.loads(x) for x in record.read_text().splitlines()] if record.is_file() else []
        check("the detour box is noted under the plugin's tool name as well",
              any(e.get("outcome") == "detour box shown" for e in lines))


async def unmapped() -> None:
    """A folder with no goal: every hook and server tool leaves it exactly as it was."""
    with tempfile.TemporaryDirectory() as top:
        project = Path(top).resolve() / "elsewhere"
        project.mkdir()
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        (project / "notes.md").write_text("old")
        before = sorted(str(p.relative_to(project)) for p in project.rglob("*") if ".git/" not in str(p) + "/")
        env = {"CLAUDE_PROJECT_DIR": str(project), "FIDEFABER_TEST_BLOCKED": str(BLOCKED), "FIDEFABER_TEST_STAND_IN": "",
               "HOME": str(GUARD_FOLDER), "PATH": "/usr/bin:/bin"}
        boot = GUARD + f"\nimport runpy, sys\nsys.argv = [{str(HERE / 'server.py')!r}]\nsys.path.insert(0, {str(HERE)!r})\nrunpy.run_path(sys.argv[0], run_name='__main__')\n"
        said = []
        async with Client(StdioServerParameters(command=sys.executable, args=["-c", boot], env=env)) as client:
            s = "u1"
            said.append(await call(client, "note_prompt", prompt="write notes", session_id=s))
            said.append(await call(client, "check_change", tool="Write", file=str(project / "notes.md"), folder=str(project),
                                   session_id=s, content="new"))
            said.append(await call(client, "note_change", session_id=s, file=str(project / "notes.md"), tool="Write", content="new"))
            said.append(await call(client, "note_stop", session_id=s))
            said.append(await call(client, "review_turn", session_id=s, folder=str(project), stop_active="false"))
        for name, event in [("check_running.py", {"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": str(project / "notes.md")}}),
                            ("guard_files.py", {"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": str(project / "notes.md")}}),
                            ("note_shell.py", {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}}),
                            ("note_shell.py", {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}}),
                            ("show_words.py", {"hook_event_name": "Stop", "stop_hook_active": False}),
                            ("note_box.py", {"hook_event_name": "PermissionRequest", "tool_name": "Write", "tool_input": {"file_path": str(project / "notes.md")}}),
                            ("confirm_detour.py", {"hook_event_name": "PreToolUse", "tool_name": TOOL_PREFIX + "allow_detour", "tool_input": {}})]:
            done = subprocess.run([sys.executable, str(HERE / "hooks" / name)], input=json.dumps({**event, "session_id": "u1", "cwd": str(project)}),
                                  text=True, capture_output=True, timeout=20, env={**os.environ, **env})
            said.append(done.stdout.strip())
        after = sorted(str(p.relative_to(project)) for p in project.rglob("*") if ".git/" not in str(p) + "/")
        check("a folder with no goal is left exactly as it was: no .fidefaber folder, no file written by any hook or tool",
              before == after and not (project / ".fidefaber").exists())
        for extra in sorted(set(after) - set(before))[:5]:
            print(f"      | written: {extra}")
        def says_something(x: str) -> bool:
            try:
                answer = json.loads(x) if x else {}
            except ValueError:
                return True
            inner = answer.get("hookSpecificOutput") or {}
            return bool(set(answer) - {"hookSpecificOutput"} or set(inner) - {"hookEventName"})
        quiet = [x for x in said[:-1] if says_something(x)]   # the last is confirm_detour: it runs only when Claude calls fidefaber's own tool
        check("and nothing is said there: no hook and no tool raises, asks or blocks", not quiet)
        for x in quiet[:3]:
            print(f"      | said: {x[:160]}")


def setup_script() -> None:
    script = HERE / "setup_hooks.py"
    if not script.is_file():
        check("server/setup_hooks.py exists", False)
        return
    done = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=20)
    try:
        printed = json.loads(done.stdout)
    except ValueError:
        printed = {}
    commands = [h for groups in printed.get("hooks", {}).values() for g in groups for h in g["hooks"] if h["type"] == "command"]
    scripts = [HERE / "hooks" / h["args"][1] for h in commands if len(h.get("args", [])) == 4 and h["args"][1] != "uv_notice"]
    check("setup_hooks.py prints the hooks with fidefaber's own folder filled in, every command script existing",
          len(commands) == 14 and "{{" not in done.stdout
          and all(h["command"] == "/bin/sh" and h["args"][0] == str(HERE / "hooks" / "run.sh") and h["args"][3] == str(ROOT / ".venv" / "bin" / "python") for h in commands)
          and len(scripts) == 13 and all(p.is_file() for p in scripts))
    template = (HERE / "hooks" / "settings.example.json").read_text(encoding="utf-8")
    check("the hooks template holds the placeholder, not a folder", "{{FIDEFABER}}" in template and not HOME_PATH.search(template))
    done = subprocess.run([sys.executable, str(script), "--mcp"], capture_output=True, text=True, timeout=20)
    check("setup_hooks.py --mcp prints the command that registers the server from this folder",
          done.stdout.startswith("claude mcp add fidefaber") and str(HERE / "server.py") in done.stdout)


def main() -> None:
    files_and_settings()
    try:
        limit_words()
    except Exception as e:  # noqa: BLE001 - a part that breaks is a failure
        check(f"limit_words ran to the end ({type(e).__name__}: {e})", False)
    asyncio.run(through_the_server())
    setup_script()
    plugin_files()
    asyncio.run(unmapped())
    starts = blocked()
    check("no real claude was started: every start of a claude other than the stand-in was blocked, and none was tried",
          not starts)
    for line in starts:
        print(f"      | blocked: {line}")
    failed = [name for name, ok in results if not ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} passed; real judge calls made: 0")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
