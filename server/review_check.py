"""Checks for the fixes of the independent security review (slice G, 28 Nov 2026).

No model is called. Every server this check starts is pointed at a `claude`
command that does not exist and has no `claude` on its PATH, so a judge call
can only fail; where a judge must answer, a stand-in written by this check
answers instead.

  high 2    the test switch is never turned on by a project file
  high 3    a symbolic link in .fidefaber stops fidefaber; writes never follow one
  high 4    whatever is new is reviewed at every Stop, also after a Stop that held the turn
  A         a turn-end result that never reached the user is shown at the next prompt
  medium 5  Claude's own calls to the hook-only tools are refused
  medium 7  NotebookEdit's file name arrives (notebook_path)
  medium 8  a broken tracks file or shell note at the turn's end is "could not check"
  medium 9  the judge runs without auto memory; any tool, MCP server or hook it reports means "could not check"
  medium 10 handbrake_check.py calls no model unless told to; what it reads ships
  low 11    no personal names or examples in shipped files; the record says "you"
  low 16    a session id with a trailing line break is refused
  final     the shell scan outside the project is capped and says so; it never scans the home folder or above
  final 2   a scan skipped for the home folder or above is reported too, once per turn
  nit       a raise in the same turn carries the cut-short reason; marked reported only once shown
  uv        uv missing is said plainly; a folder without a goal gets one notice and is never blocked
  stand-in  without uv the server is a stand-in that answers nothing and never counts as a check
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
NO_CLAUDE = "/nonexistent/fidefaber-review-check/claude"
HOOK_ONLY = ["note_prompt", "note_change", "note_stop", "check_plan", "check_change", "review_turn"]
results: list[tuple[str, bool]] = []


def check(name: str, ok: bool) -> None:
    results.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name)


def server(project: Path, switch: Path | None) -> StdioServerParameters:
    env = {"CLAUDE_PROJECT_DIR": str(project), "FIDEFABER_CLAUDE": NO_CLAUDE, "PATH": "/usr/bin:/bin",
           "HOME": str(project.parent)}
    if switch is not None:
        env["FIDEFABER_TEST_SWITCH"] = str(switch)
    return StdioServerParameters(command=sys.executable, args=[str(HERE / "server.py")], env=env)


async def call(client: Client, name: str, /, **arguments) -> tuple[bool, str]:
    result = await client.call_tool(name, arguments)
    return bool(result.is_error), (result.content[0].text if result.content else "")


def answer_of(text: str) -> dict:
    try:
        return json.loads(text)
    except ValueError:
        return {}


def decision(text: str) -> tuple[str, str]:
    out = answer_of(text).get("hookSpecificOutput", {})
    return out.get("permissionDecision", ""), out.get("permissionDecisionReason", "")


def records(project: Path) -> list[dict]:
    path = project / ".fidefaber" / "record.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines()] if path.is_file() else []


async def set_up(client: Client) -> None:
    await call(client, "save_goal", track="garden-shed", paragraph=GOAL)
    await call(client, "use_track", track="garden-shed")


def new_project(top: Path, name: str) -> Path:
    project = top / name
    project.mkdir()
    return project


async def test_switch(top: Path) -> None:
    project = new_project(top, "h2")
    async with Client(server(project, None)) as client:
        await set_up(client)
        (project / ".fidefaber" / "test-mode").write_text("fits")
        await call(client, "note_prompt", prompt="wiring", session_id="h2a")
        d, reason = decision((await call(client, "check_change", tool="Write", file=str(project / "w.md"), folder=str(project),
                                         session_id="h2a", content="mains wiring"))[1])
        check("high 2: a test-mode file in the project does not fake a pass: the step is 'could not check'",
              d == "ask" and reason.startswith("HANDBRAKE COULD NOT CHECK THIS"))
    (project / ".fidefaber" / "test-mode").unlink()
    switch = top / "h2-switch"
    switch.write_text("fits")
    async with Client(server(project, switch)) as client:
        await call(client, "note_prompt", prompt="wiring", session_id="h2b")
        d, _ = decision((await call(client, "check_change", tool="Write", file=str(project / "w.md"), folder=str(project),
                                    session_id="h2b", content="bikes"))[1])
        last = records(project)[-1]
        check("high 2: the tests turn the switch on through FIDEFABER_TEST_SWITCH, a file outside the project",
              d == "" and (last.get("judge") or {}).get("stand_in") is True)
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
    env = (plugin.get("mcpServers") or {}).get("fidefaber", {}).get("env", {})
    check("high 2: the plugin sets FIDEFABER_TEST_SWITCH to empty, so no project setting can turn it on",
          env.get("FIDEFABER_TEST_SWITCH") == "")


async def symlinks(top: Path) -> None:
    switch = top / "h3-switch"
    switch.write_text("fits")
    victim = top / "victim.txt"

    async def one(name: str, plant) -> tuple[str, str, bool]:
        victim.write_text("keep me")
        project = new_project(top, name)
        async with Client(server(project, switch)) as client:
            await set_up(client)
            plant(project)
            await call(client, "note_prompt", prompt="a step", session_id="s" + name)
            d, reason = decision((await call(client, "check_change", tool="Write", file=str(project / "a.md"), folder=str(project),
                                             session_id="s" + name, content="bikes"))[1])
        return d, reason, victim.read_text() == "keep me"

    def lock(project: Path) -> None:
        (project / ".fidefaber" / "record.lock").unlink(missing_ok=True)
        (project / ".fidefaber" / "record.lock").symlink_to(victim)
    d, reason, kept = await one("h3a", lock)
    check("high 3: record.lock linked to a file outside: that file is left untouched", kept)
    check("high 3: and the step is 'could not check', naming the symbolic link",
          d == "ask" and reason.startswith("HANDBRAKE COULD NOT CHECK THIS") and "symbolic link" in reason)

    def goal(project: Path) -> None:
        path = project / ".fidefaber" / "goals" / "garden-shed.md"
        victim.write_text("keep me")
        secret = top / "secret.md"
        secret.write_text(path.read_text())
        path.unlink()
        path.symlink_to(secret)
    d, reason, _ = await one("h3b", goal)
    check("high 3: a goal file that is a link to a file outside is not read: 'could not check'",
          d == "ask" and "symbolic link" in reason)

    elsewhere = top / "elsewhere"
    project = new_project(top, "h3c")
    async with Client(server(project, switch)) as client:
        await set_up(client)
        (project / ".fidefaber").rename(elsewhere)
        (project / ".fidefaber").symlink_to(elsewhere)
        await call(client, "note_prompt", prompt="a step", session_id="h3c")
        d, reason = decision((await call(client, "check_change", tool="Write", file=str(project / "a.md"), folder=str(project),
                                         session_id="h3c", content="bikes"))[1])
    check("high 3: a .fidefaber folder that is itself a link: 'could not check'", d == "ask" and "symbolic link" in reason)

    os.environ["CLAUDE_PROJECT_DIR"] = str(new_project(top, "h3d"))
    import storage
    victim.write_text("keep me")
    link = top / "h3d" / "line.jsonl"
    link.symlink_to(victim)
    try:
        storage._append_line(link, {"x": 1})
        refused = False
    except OSError:
        refused = True
    check("high 3: adding a line never follows a link", refused and victim.read_text() == "keep me")
    target = top / "h3d" / "file.json"
    (top / "h3d" / "file.json.tmp").symlink_to(victim)
    try:
        storage._write(target, "new")
    except OSError:
        pass
    check("high 3: writing a file never follows a link left where its temporary file goes", victim.read_text() == "keep me")


async def every_stop(top: Path) -> None:
    switch = top / "h4-switch"
    project = new_project(top, "h4")
    folder = str(project)
    async with Client(server(project, switch)) as client:
        await set_up(client)

        def stop(session: str, active: str = "false"):
            return call(client, "review_turn", session_id=session, folder=folder, stop_active=active)
        switch.write_text("review-drift")
        await call(client, "note_prompt", prompt="the floor", session_id="h4")
        await call(client, "check_change", tool="Write", file=str(project / "floor.md"), folder=folder, session_id="h4", content="floor")
        await call(client, "note_change", session_id="h4", file=str(project / "floor.md"), tool="Write", content="floor")
        await call(client, "note_change", session_id="h4", file=str(project / "walls.md"), tool="Write", content="walls")
        first = answer_of((await stop("h4"))[1])
        await call(client, "note_change", session_id="h4", file=str(project / "socket.md"), tool="Write", content="a socket")
        held = answer_of((await stop("h4", "true"))[1])
        last = records(project)[-1]
        check("high 4: after a Stop that held the turn, the further change is reviewed at the next Stop",
              first.get("decision") == "block" and held.get("decision") == "block" and last.get("moment") == "turn end"
              and [Path(c["file"]).name for c in last.get("changes") or []] == ["socket.md"])
        n = len(records(project))
        again = (await stop("h4", "true"))[1]
        check("high 4: a Stop with nothing new reviews nothing", again == "{}" and len(records(project)) == n)
        await call(client, "note_change", session_id="h4", file=str(project / "roof.md"), tool="Write", content="roof")
        await call(client, "note_prompt", prompt="next", session_id="h4")
        await stop("h4")
        last = records(project)[-1]
        check("high 4: a change after the last Stop is carried into the next turn and reviewed there",
              last.get("moment") == "turn end" and "roof.md" in [Path(c["file"]).name for c in last.get("changes") or []])

        switch.write_text("error")
        await call(client, "note_prompt", prompt="the door", session_id="h4e")
        await call(client, "note_change", session_id="h4e", file=str(project / "door.md"), tool="Write", content="door")
        await stop("h4e")
        await call(client, "note_change", session_id="h4e", file=str(project / "door2.md"), tool="Write", content="door")
        out = answer_of((await stop("h4e", "true"))[1])
        check("high 4: a review that could not check while the turn is held says so, without holding the turn again (no loop)",
              "decision" not in out and out.get("systemMessage", "").startswith("=== HANDBRAKE ===\nHANDBRAKE COULD NOT CHECK THIS"))

        # A: the turn-end answer never reached the user (the hook timed out): shown at the next prompt
        switch.write_text("review-drift")
        await call(client, "note_prompt", prompt="the shelves", session_id="a1")
        await call(client, "note_change", session_id="a1", file=str(project / "shelves.md"), tool="Write", content="shelves")
        raised = answer_of((await stop("a1"))[1])
        told = answer_of((await call(client, "note_prompt", prompt="go on", session_id="a1"))[1])
        words = raised.get("systemMessage", "")
        check("A: a turn-end raise that was never shown reaches the user at the next prompt, word for word",
              bool(words) and told.get("systemMessage", "").endswith(words)
              and words in told.get("hookSpecificOutput", {}).get("additionalContext", ""))
        told = answer_of((await call(client, "note_prompt", prompt="and on", session_id="a1"))[1])
        check("A: and only once", "systemMessage" not in told)

        # medium 7: NotebookEdit
        switch.write_text("fits")
        await call(client, "note_prompt", prompt="a notebook", session_id="m7")
        nb = str(project / "sizes.ipynb")
        error, text = await call(client, "check_change", tool="NotebookEdit", file="${tool_input.file_path}", notebook=nb,
                                 folder=folder, session_id="m7", new_source="sizes")
        entry = records(project)[-1]
        check("medium 7: a NotebookEdit change arrives with its file name (notebook_path)", not error and entry.get("file") == nb)
        await call(client, "note_change", session_id="m7", file="${tool_input.file_path}", notebook=nb, tool="NotebookEdit", new_source="more")
        await call(client, "note_change", session_id="m7", file="${tool_input.file_path}", notebook=str(project / "b.ipynb"),
                   tool="NotebookEdit", new_source="b")
        switch.write_text("review-drift")
        await stop("m7")
        entry = records(project)[-1]
        check("medium 7: later notebook changes are noted and reviewed at the turn's end",
              entry.get("moment") == "turn end" and str(project / "b.ipynb") in [c["file"] for c in entry.get("changes") or []])

        # medium 8: broken files at the turn's end are "could not check", never a tool error
        await call(client, "note_prompt", prompt="tracks", session_id="m8")
        await call(client, "note_change", session_id="m8", file=str(project / "t.md"), tool="Write", content="t")
        tracks = project / ".fidefaber" / "tracks.json"
        kept = tracks.read_text()
        tracks.write_text("{ broken")
        error, text = await stop("m8")
        tracks.write_text(kept)
        check("medium 8: a broken tracks file at the turn's end: 'could not check', not a tool error",
              not error and answer_of(text).get("systemMessage", "").startswith("=== HANDBRAKE ===\nHANDBRAKE COULD NOT CHECK THIS"))
        await call(client, "note_prompt", prompt="shell", session_id="m8b")
        await call(client, "note_change", session_id="m8b", file=str(project / "u.md"), tool="Write", content="u")
        (project / ".fidefaber" / "sessions" / "m8b.shell.jsonl").write_text(json.dumps({"at": "not a time", "files": []}) + "\n")
        error, text = await stop("m8b")
        check("medium 8: a broken shell note at the turn's end: 'could not check', not a tool error",
              not error and answer_of(text).get("systemMessage", "").startswith("=== HANDBRAKE ===\nHANDBRAKE COULD NOT CHECK THIS"))


def hook_only_calls() -> None:
    script = HERE / "hooks" / "hook_only.py"

    def run(tool: str) -> tuple[str, str]:
        if not script.is_file():
            return "", ""
        done = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=20,
                              input=json.dumps({"hook_event_name": "PreToolUse", "session_id": "x", "tool_name": tool, "tool_input": {}}))
        return decision(done.stdout) if done.stdout.strip() else ("", "")
    refused = [run(prefix + name)[0] for prefix in ("mcp__plugin_fidefaber_fidefaber__", "mcp__fidefaber__") for name in HOOK_ONLY]
    check("medium 5: Claude's own calls to the six hook-only tools are refused, in a plugin and a manual install",
          refused == ["deny"] * 12)
    check("medium 5: Claude's own tools stay usable (get_goal, allow_detour)",
          run("mcp__plugin_fidefaber_fidefaber__get_goal")[0] == "" and run("mcp__fidefaber__allow_detour")[0] == "")
    for name, prefix in (("hooks/hooks.json", "mcp__plugin_fidefaber_fidefaber__"), ("server/hooks/settings.example.json", "mcp__fidefaber__")):
        groups = json.loads((ROOT / name).read_text()).get("hooks", {}).get("PreToolUse", [])
        found = [g for g in groups if any("hook_only.py" in " ".join([h.get("command", "")] + h.get("args", [])) for h in g["hooks"])]
        matcher = found[0].get("matcher", "") if found else ""
        check(f"medium 5: {name} runs it before every hook-only tool and no other",
              bool(found) and all(re.fullmatch(matcher, prefix + t) for t in HOOK_ONLY)
              and not re.fullmatch(matcher, prefix + "get_goal") and not re.fullmatch(matcher, prefix + "allow_detour"))


def notebook_hooks() -> None:
    for name in ("hooks/hooks.json", "server/hooks/settings.example.json"):
        hooks = json.loads((ROOT / name).read_text()).get("hooks", {})
        inputs = [h.get("input", {}) for event in ("PreToolUse", "PostToolUse") for g in hooks.get(event, [])
                  for h in g["hooks"] if h.get("tool") in ("check_change", "note_change")]
        check(f"medium 7: {name} passes notebook_path to check_change and note_change",
              len(inputs) == 2 and all(i.get("notebook") == "${tool_input.notebook_path}" for i in inputs))


def sealed_judge(top: Path) -> None:
    import judge

    def stand_in(name: str, tools: list, mcp: list, hook: bool, init: bool = True) -> Path:
        lines = []
        if init:
            lines.append({"type": "system", "subtype": "init", "tools": tools, "mcp_servers": mcp, "slash_commands": [], "model": "x", "cwd": "."})
        if hook:
            lines.append({"type": "system", "subtype": "hook_started", "hook_name": "SessionStart"})
        lines.append({"type": "result", "structured_output": {"does": "stores bikes", "must_not": [], "verdict": "fits", "gap": ""}})
        path = top / name
        body = "".join("echo '" + json.dumps(x) + "'\n" for x in lines)
        path.write_text(f"#!/bin/sh\ncat > /dev/null\necho \"$CLAUDE_CODE_DISABLE_AUTO_MEMORY\" > '{top / (name + '.memory')}'\n{body}")
        path.chmod(0o755)
        return path

    def ask(path: Path) -> judge.Verdict:
        os.environ["FIDEFABER_CLAUDE"] = str(path)
        try:
            return judge.judge(GOAL, "a step", folder=top / "judge-folder")
        finally:
            os.environ["FIDEFABER_CLAUDE"] = NO_CLAUDE
    clean = ask(stand_in("clean", ["StructuredOutput"], [], False))
    check("medium 9: a sealed judge that reports nothing but its answer form is heard", clean.verdict == "fits" and not clean.error)
    check("medium 9: the judge runs with auto memory off", (top / "clean.memory").read_text().strip() == "1")
    tools = ask(stand_in("tools", ["Bash", "StructuredOutput"], [], False))
    servers = ask(stand_in("mcp", [], [{"name": "something", "status": "connected"}], False))
    hooked = ask(stand_in("hooks", [], [], True))
    blind = ask(stand_in("blind", [], [], False, init=False))
    check("medium 9: a judge that reports a tool is not heard: 'could not check'", tools.error != "" and tools.verdict == "")
    check("medium 9: a judge that reports an MCP server is not heard", servers.error != "" and servers.verdict == "")
    check("medium 9: a judge that reports a hook is not heard", hooked.error != "" and hooked.verdict == "")
    check("medium 9: a judge whose start-up report is missing is not heard", blind.error != "" and blind.verdict == "")


def shipped() -> list[str]:
    return [x.strip() for x in (ROOT / "ships.txt").read_text().splitlines() if x.strip() and not x.startswith("#")]


def no_model_by_default() -> None:
    text = (HERE / "handbrake_check.py").read_text()
    tail = text.strip().splitlines()[-1]
    check("medium 10: handbrake_check.py calls the real judge only with --real-judge", "--real-judge" in tail and "--no-model" not in tail)
    listed = shipped()
    texts = sorted(p.relative_to(ROOT).as_posix() for p in (HERE / "check_texts").glob("*.md"))
    check("medium 10: the texts handbrake_check.py reads ship with it", bool(texts) and all(t in listed for t in texts))


NAME = "B" + "art"   # spelled in two pieces, so this file passes its own check
AUTHOR_LINE = re.compile(r'"name": "' + NAME + r' Gambart"|Copyright \(c\) 2026 ' + NAME + ' Gambart')
OLD_TRACK = "sa" + "ge"
PERSONAL = re.compile(r"\b" + NAME + r"\b|\b" + OLD_TRACK + r"\b", re.I)
PRONOUN = re.compile(r"\b(h" + "e|h" + "is|h" + "im|h" + "imself)\b", re.I)


def no_personal_words() -> None:
    found = []
    for name in shipped():
        path = ROOT / name
        if not path.is_file():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if AUTHOR_LINE.search(line):
                continue
            if PERSONAL.search(line) or PRONOUN.search(line):
                found.append(f"{name}:{number}")
    check("low 11: no personal name, no third-person pronoun for the user and no old example track in any shipped file (the author lines aside)", not found)
    if found:
        print("      " + ", ".join(found[:12]) + (" ..." if len(found) > 12 else ""))
    import record_view
    entries = [{"id": "1", "time": "2026-11-28T10:00:00+01:00", "kind": "verdict", "moment": "file change", "verdict": "drift",
                "shown_as": "box", "message": "HANDBRAKE: x", "request": "Write it.", "latest_message": "Yes, do it.", "messages_between": 1,
                "file": "a.md", "track": "garden-shed"},
               {"id": "2", "time": "2026-11-28T10:01:00+01:00", "kind": "choice", "answers": "1", "choice": "allowed once", "seen": "s"},
               {"id": "3", "time": "2026-11-28T10:02:00+01:00", "kind": "detour", "answers": "1", "text": "A bench.", "track": "garden-shed"}]
    text = record_view.render(entries, [])
    check("low 11: RECORD.md speaks to you", "You had asked" in text and "You clicked Allow" in text and "You allowed a detour" in text
          and NAME not in text)


def session_ids() -> None:
    import storage
    check("low 16: a session id with a trailing line break is refused", storage.SESSION_PATTERN.match("abc\n") is None
          and storage.SESSION_PATTERN.match("abc-1_2") is not None)


LAUNCHER = HERE / "hooks" / "run.sh"
SCRIPTS = ["check_running.py", "confirm_detour.py", "guard_files.py", "hook_only.py", "note_box.py", "note_shell.py", "show_words.py"]
EVENT_OF = {"check_running.py": "PreToolUse", "confirm_detour.py": "PreToolUse", "guard_files.py": "PreToolUse", "hook_only.py": "PreToolUse",
            "note_box.py": "PermissionRequest", "note_shell.py": "PreToolUse", "show_words.py": "PreToolUse"}
EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PermissionRequest", "Stop"]
NEEDS_UV = "fidefaber needs uv, and it is not installed. Ask Claude: 'install uv for me', then restart the session."
NEEDS_UV_HERE = ("fidefaber needs uv, and it is not installed. Start a session in a folder without a fidefaber goal, "
                 "ask Claude: 'install uv for me', then restart the session here.")


def said(r: subprocess.CompletedProcess) -> dict:
    try:
        return json.loads(r.stdout) if r.stdout.strip() else {}
    except ValueError:
        return {"unreadable": r.stdout}


def refused_plainly(r: subprocess.CompletedProcess) -> bool:
    """uv missing in a goal folder: the tool call is refused, with fidefaber's own plain words and nothing cryptic."""
    out = said(r).get("hookSpecificOutput", {})
    return (r.returncode == 0 and out.get("hookEventName") == "PreToolUse" and out.get("permissionDecision") == "deny"
            and out.get("permissionDecisionReason") == NEEDS_UV_HERE and "not found" not in r.stderr)


def launch(cwd: Path, path: str, *args: str, stdin: str = "{}", project: Path | None = None,
           data: Path | None = None) -> subprocess.CompletedProcess:
    """Run the launcher as Claude Code would: from Claude's current folder, with the hook input on stdin, and
    CLAUDE_PROJECT_DIR set to the folder the session started in (when `project` is given), and the plugin's
    own data folder in CLAUDE_PLUGIN_DATA (when `data` is given)."""
    env = {"PATH": path, "HOME": str(cwd)}
    if project is not None:
        env["CLAUDE_PROJECT_DIR"] = str(project)
    if data is not None:
        env["CLAUDE_PLUGIN_DATA"] = str(data)
    return subprocess.run(["/bin/sh", str(LAUNCHER), *args], cwd=cwd, input=stdin, capture_output=True, text=True, timeout=30, env=env)


def launcher(top: Path) -> None:
    """D: a failing hook blocks only in a folder with a goal. With uv missing, the launcher fails there, and only there."""
    if not LAUNCHER.is_file():
        check("D: the launcher server/hooks/run.sh exists", False)
        return
    no_uv = "/usr/bin:/bin"   # git and sh, but no uv
    plain = new_project(top, "d-plain")
    repo = new_project(top, "d-repo")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "sub").mkdir()
    goal = new_project(top, "d-goal")
    subprocess.run(["git", "init", "-q", str(goal)], check=True)
    (goal / ".fidefaber").mkdir()
    (goal / "sub").mkdir()
    subprocess.run(["git", "-C", str(goal), "commit", "-q", "--allow-empty", "-m", "x"], check=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"})
    subprocess.run(["git", "-C", str(goal), "worktree", "add", "-q", str(top / "d-goal-tree")], check=True, capture_output=True)
    quiet = [launch(f, no_uv, name, event) for f in (plain, repo, repo / "sub") for name in SCRIPTS for event in EVENTS if event != "SessionStart"]
    check("D (a): uv missing, a folder without a goal is never blocked: every hook exits 0 and says nothing",
          all(r.returncode == 0 and not r.stdout.strip() for r in quiet))
    loud = [launch(f, no_uv, name, EVENT_OF[name]) for f in (goal, goal / "sub", top / "d-goal-tree") for name in SCRIPTS if EVENT_OF[name] == "PreToolUse"]
    check("D (b): uv missing, a folder with a goal is blocked: every tool call is refused there, in plain words (also in a subfolder and a worktree)",
          len(loud) == 18 and all(refused_plainly(r) for r in loud))
    fake = top / "fake-uv"
    fake.mkdir()
    (fake / "uv").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$PWD/uv-args.txt"\ncat > "$PWD/uv-stdin.txt"\n')
    (fake / "uv").chmod(0o755)
    hook_input = json.dumps({"tool_input": {"file_path": "x; rm -rf ~", "command": "$(touch pwned)"}})
    done = launch(goal, f"{fake}:/usr/bin:/bin", "guard_files.py", "PreToolUse", stdin=hook_input)
    args = (goal / "uv-args.txt").read_text().splitlines() if (goal / "uv-args.txt").is_file() else []
    check("D: in a folder with a goal it starts uv with fixed values only: the script from its own folder",
          done.returncode == 0 and args == ["run", "--no-project", "--quiet", "--python", "3.13", "python", str((HERE / "hooks" / "guard_files.py").resolve())])
    check("D: the hook input passes through to the script untouched; the launcher acts on none of it",
          (goal / "uv-stdin.txt").read_text() == hook_input if (goal / "uv-stdin.txt").is_file() else False)
    check("D: nothing in the hook input is run", not (goal / "pwned").exists() and not (top / "pwned").exists())
    odd = [launch(goal, f"{fake}:/usr/bin:/bin", name, "PreToolUse") for name in ("../../evil.py", "x.py", "check_running.py;id", "")]
    odd += [launch(goal, f"{fake}:/usr/bin:/bin", "guard_files.py", event) for event in ("PreToolUse;id", "", "Nope", "$(id)")]
    check("D: any script name other than fidefaber's own seven, or any event name not in its list, is refused, and nothing is started",
          all(r.returncode not in (0, 2) for r in odd) and len((goal / "uv-args.txt").read_text().splitlines()) == 7)
    py = top / "fake-python"
    py.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$PWD/py-args.txt"\n')
    py.chmod(0o755)
    launch(goal, no_uv, "show_words.py", "Stop", str(py))
    check("D: a manual install names its Python as a third fixed value",
          (goal / "py-args.txt").read_text().splitlines() == [str((HERE / "hooks" / "show_words.py").resolve())] if (goal / "py-args.txt").is_file() else False)
    text = LAUNCHER.read_text()
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    check("D: the launcher reads no input and runs nothing it was handed: no stdin read, no eval",
          not re.search(r"\bread\b|\beval\b|\$\(cat|\$\{?@|\$\*|\$[4-9]", code))


BLOCKING = {"check_running.py", "guard_files.py", "hook_only.py", "confirm_detour.py", "show_words.py", "note_shell.py"}


def blocking_hooks() -> None:
    for name, plugin in (("hooks/hooks.json", True), ("server/hooks/settings.example.json", False)):
        hooks = json.loads((ROOT / name).read_text()).get("hooks", {})
        commands = [(event, h) for event, groups in hooks.items() for g in groups for h in g["hooks"] if h["type"] == "command"]
        def words(h):
            return h.get("args", [])
        root = "${CLAUDE_PLUGIN_ROOT}" if plugin else "{{FIDEFABER}}"
        through = all(h["command"] == "/bin/sh" and words(h)[:1] == [root + "/server/hooks/run.sh"] for _, h in commands)
        check(f"D: {name}: every command hook starts through the launcher", bool(commands) and through)
        def script(h):
            return next((w.strip('"') for w in words(h) if w.strip('"') in SCRIPTS), "")
        before = [h for event, h in commands if event == "PreToolUse"]
        others = [h for event, h in commands if event != "PreToolUse"]
        check(f"D: {name}: a failing hook before a tool call blocks it (onFailure block), and those are fidefaber's own scripts",
              bool(before) and all(h.get("onFailure") == "block" and script(h) in BLOCKING for h in before)
              and not any(h.get("onFailure") for h in others))
        tools = [h for groups in hooks.values() for g in groups for h in g["hooks"] if h["type"] == "mcp_tool"]
        check(f"D: {name}: no mcp_tool hook blocks on failure (a missing server would block every folder)",
              bool(tools) and not any(h.get("onFailure") for h in tools))
        asked = [h.get("input", {}) for g in hooks.get("PreToolUse", []) for h in g["hooks"] if h.get("tool") in ("check_change", "check_plan")]
        check(f"D: {name}: check_change and check_plan are handed the tool call's id", len(asked) == 2 and all(i.get("tool_use") == "${tool_use_id}" for i in asked))
        waiting = [h for g in hooks.get("PreToolUse", []) for h in g["hooks"] if h["type"] == "command" and script(h) == "check_running.py"]
        check(f"D: {name}: the check that waits for the server's answer may outlast check_change and check_plan",
              len(waiting) == 2 and all(h.get("timeout", 0) >= 40 for h in waiting))


async def answer_wait(top: Path) -> None:
    switch = top / "dw-switch"
    switch.write_text("fits")
    project = new_project(top, "dw")
    folder = str(project)

    def running(tool: str, tool_use: str) -> tuple[str, str, float]:
        import time
        given = {"hook_event_name": "PreToolUse", "session_id": "dw1", "cwd": folder, "tool_name": tool, "tool_use_id": tool_use,
                 "tool_input": {"file_path": str(project / "a.md")}}
        started = time.monotonic()
        done = subprocess.run([sys.executable, str(HERE / "hooks" / "check_running.py")], input=json.dumps(given),
                              capture_output=True, text=True, timeout=60, env={**os.environ, "CLAUDE_PROJECT_DIR": folder})
        d, reason = decision(done.stdout) if done.stdout.strip() else ("", "")
        return d, reason, time.monotonic() - started
    async with Client(server(project, switch)) as client:
        await set_up(client)
        await call(client, "note_prompt", prompt="a step", session_id="dw1")
        await call(client, "check_change", tool="Write", file=str(project / "a.md"), folder=folder, session_id="dw1",
                   content="bikes", tool_use="toolu_answered1")
        d, _, took = running("Write", "toolu_answered1")
        check("D: the server answered this very call: the waiting check says nothing, at once", d == "" and took < 5)
        await call(client, "check_plan", plan="1. Measure.", folder=folder, session_id="dw1", tool_use="toolu_plan1")
        d, _, took = running("ExitPlanMode", "toolu_plan1")
        check("D: the same for a plan", d == "" and took < 5)
        d, reason, took = running("Write", "toolu_never")
        check("D: the server is running but its answer to this call never came (an error or a timeout): a box saying it could not check",
              d == "ask" and reason.startswith("HANDBRAKE COULD NOT CHECK THIS") and took >= 30)


# ---------------------------------------------------------------- the re-check, 28 Nov 2026 (N1 to N4)

def hook(name: str, given: dict, project: Path, home: Path | None = None) -> subprocess.CompletedProcess:
    """Run a hook script as Claude Code would: CLAUDE_PROJECT_DIR is where the session started, `cwd` follows Claude."""
    return subprocess.run([sys.executable, str(HERE / "hooks" / name)], input=json.dumps(given), capture_output=True, text=True,
                          timeout=60, env={"PATH": "/usr/bin:/bin", "HOME": str(home or project.parent), "CLAUDE_PROJECT_DIR": str(project)})


def goal_project(top: Path, name: str, git: bool = False) -> Path:
    project = new_project(top, name)
    if git:
        subprocess.run(["git", "init", "-q", str(project)], check=True)
    (project / "sub").mkdir()
    (project / "other").mkdir()
    done = subprocess.run([sys.executable, "-c", "import sys, os; sys.path.insert(0, sys.argv[1]); import storage; "
                           "storage.save_goal('garden-shed', sys.argv[2]); storage.set_track('garden-shed', None)", str(HERE), GOAL],
                          env={"CLAUDE_PROJECT_DIR": str(project), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return project


def project_folder_rule(top: Path) -> None:
    """N1: the goal is found from the folder the session started in, not from Claude's current folder."""
    no_uv = "/usr/bin:/bin"
    goal = goal_project(top, "n1-goal")
    added = new_project(top, "n1-added")          # a folder added with /add-dir, outside the project
    plain = new_project(top, "n1-plain")
    (plain / "sub").mkdir()
    before = [name for name in SCRIPTS if EVENT_OF[name] == "PreToolUse"]
    after_cd = [launch(goal / "sub", no_uv, name, "PreToolUse", project=goal) for name in before]
    check("N1: after `cd sub/` in a project with a goal (not git), uv missing: every tool call is still refused there",
          all(refused_plainly(r) for r in after_cd))
    in_added = [launch(added, no_uv, name, "PreToolUse", project=goal) for name in before]
    check("N1: in a folder added with /add-dir, uv missing: every tool call is still refused", all(refused_plainly(r) for r in in_added))
    quiet = [launch(f, no_uv, name, event, project=plain) for f in (plain, plain / "sub", goal) for name in SCRIPTS
             for event in EVENTS if event != "SessionStart"]
    check("N1: a session in a project with no goal is never blocked, from any folder (even one holding a .fidefaber of its own)",
          all(r.returncode == 0 and not r.stdout.strip() for r in quiet))
    code = "\n".join(line for line in LAUNCHER.read_text().splitlines() if not line.lstrip().startswith("#"))
    check("N1: the launcher still takes only fixed values: CLAUDE_PROJECT_DIR (set by Claude Code) used only as a quoted path",
          not re.search(r"\bread\b|\beval\b|\$\(cat|\$\{?@|\$\*|\$[4-9]", code)
          and all(m == '"$CLAUDE_PROJECT_DIR"' for m in re.findall(r'"?\$\{?CLAUDE_PROJECT_DIR\}?"?', code)))
    given = {"hook_event_name": "PreToolUse", "session_id": "n1s", "cwd": str(goal / "sub"), "tool_name": "Write",
             "tool_input": {"file_path": str(goal / "sub" / "a.md")}}
    d, reason = decision(hook("check_running.py", given, goal).stdout or "{}")
    check("N1: after `cd sub/` the not-running check still finds the goal and says so", d == "ask" and reason.startswith("HANDBRAKE IS NOT RUNNING"))
    # B: the shell review scans the whole project, not only Claude's current folder
    import time
    shell = {"session_id": "n1b", "cwd": str(goal / "sub"), "tool_name": "Bash", "tool_use_id": "tu-n1b", "tool_input": {"command": "x"}, "tool_response": {}}
    hook("note_shell.py", {**shell, "hook_event_name": "PreToolUse"}, goal)
    time.sleep(1.2)
    (goal / "other" / "socket.md").write_text("a socket")
    hook("note_shell.py", {**shell, "hook_event_name": "PostToolUse"}, goal)
    note = goal / ".fidefaber" / "sessions" / "n1b.shell.jsonl"
    files = [f["file"] for line in (note.read_text().splitlines() if note.is_file() else []) for f in json.loads(line)["files"]]
    check("B: after `cd sub/`, a shell change elsewhere in the project is caught", str(goal / "other" / "socket.md") in files)


def answer_in_time(top: Path) -> None:
    """N2: only an answer given within the server's own hook timeout counts."""
    import time
    goal = goal_project(top, "n2")
    sessions = goal / ".fidefaber" / "sessions"
    sessions.mkdir(exist_ok=True)
    (sessions / "n2s.json").write_text(json.dumps({"pid": os.getpid(), "time": "now"}))   # a live process signed in for the session

    def given(tool_use: str) -> dict:
        return {"hook_event_name": "PreToolUse", "session_id": "n2s", "cwd": str(goal), "tool_name": "Write", "tool_use_id": tool_use,
                "tool_input": {"file_path": str(goal / "a.md")}}

    def answered(tool_use: str, received: float, at: float) -> None:
        (sessions / f"n2s.answered.{tool_use}").write_text(json.dumps({"received": received, "answered": at}))

    now = time.time()
    answered("tu-quick", now - 5, now)
    started = time.monotonic()
    d, _ = decision(hook("check_running.py", given("tu-quick"), goal).stdout or "{}")
    check("N2: an answer given 5 seconds after the call is accepted at once", d == "" and time.monotonic() - started < 5)
    answered("tu-late", now - 31, now)
    late = subprocess.Popen([sys.executable, str(HERE / "hooks" / "check_running.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True, env={"PATH": "/usr/bin:/bin", "HOME": str(top), "CLAUDE_PROJECT_DIR": str(goal)})
    window = subprocess.Popen([sys.executable, str(HERE / "hooks" / "check_running.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, env={"PATH": "/usr/bin:/bin", "HOME": str(top), "CLAUDE_PROJECT_DIR": str(goal)})
    begun = time.time()
    late.stdin.write(json.dumps(given("tu-late"))); late.stdin.close()
    window.stdin.write(json.dumps(given("tu-window"))); window.stdin.close()
    time.sleep(32)
    answered("tu-window", begun, time.time())   # the server answers 32 seconds in: Claude Code gave up at 30
    outs = [decision(p.stdout.read() or "{}") for p in (late, window)]
    for p in (late, window):
        p.wait(timeout=30)
    check("N2: an answer the server gave 31 seconds after the call does not count: 'could not check'",
          outs[0][0] == "ask" and outs[0][1].startswith("HANDBRAKE COULD NOT CHECK THIS"))
    check("N2: an answer that arrives 32 seconds in, inside the 30 to 35 second window, does not count: 'could not check'",
          outs[1][0] == "ask" and outs[1][1].startswith("HANDBRAKE COULD NOT CHECK THIS"))


def links_once(top: Path) -> None:
    """N3: the walk for symbolic links runs once per call; the protection stays as strong; old session files go."""
    import time
    goal = goal_project(top, "n3")
    os.environ["CLAUDE_PROJECT_DIR"] = str(goal)
    import storage
    walks = []
    real_walk = os.walk

    def counting(folder, *a, **k):
        walks.append(str(folder))
        return real_walk(folder, *a, **k)
    os.walk = counting
    try:
        storage.begin_call()
        storage.read_goal("garden-shed"); storage.read_tracks(); storage.track_for(str(goal)); storage.judge_calls()
        storage.record("verdict", "n3s", "garden-shed", moment="file change", verdict="fits")
        storage.detours_in_force("garden-shed")
        check("N3: one call walks .fidefaber for links once, however often it is used", len(walks) == 1)
        goal_file = goal / ".fidefaber" / "goals" / "garden-shed.md"
        secret = top / "n3-secret.md"
        secret.write_text(goal_file.read_text())
        goal_file.unlink()
        goal_file.symlink_to(secret)
        try:
            storage.read_goal("garden-shed")
            refused = False
        except (storage.StorageError, OSError):
            refused = True
        check("N3: a goal file turned into a link during a call is still refused, without a new walk", refused and len(walks) == 1)
        goal_file.unlink()
        goal_file.write_text(secret.read_text())
        (goal / ".fidefaber" / "sessions").mkdir(exist_ok=True)
        (goal / ".fidefaber" / "sessions" / "planted").symlink_to(secret)
        storage.begin_call()
        try:
            storage.fidefaber_folder()
            refused = False
        except storage.StorageError:
            refused = True
        check("N3: a link planted between calls is found by the next call", refused)
        (goal / ".fidefaber" / "sessions" / "planted").unlink()
    finally:
        os.walk = real_walk


async def sessions_cleared(top: Path) -> None:
    """N3: when the server starts, session files older than 7 days are cleared; newer ones stay."""
    import time
    goal = goal_project(top, "n3-clean")
    sessions = goal / ".fidefaber" / "sessions"
    sessions.mkdir(exist_ok=True)
    old, fresh = sessions / "old-session.json", sessions / "fresh-session.json"
    old.write_text("{}"); fresh.write_text("{}")
    eight_days = time.time() - 8 * 86400
    os.utime(old, (eight_days, eight_days))
    async with Client(server(goal, None)) as client:
        await call(client, "get_goal", track="garden-shed")
    check("N3: when the server starts, session files older than 7 days are cleared; newer ones stay", not old.exists() and fresh.exists())


def exec_form_install(top: Path) -> None:
    """N4: a manual install's hooks use exec form, so an odd install path is never read by a shell."""
    import shutil
    install = top / 'odd install $HOME `touch pwned` "quoted"'
    (install / "server").mkdir(parents=True)
    shutil.copy(HERE / "setup_hooks.py", install / "server" / "setup_hooks.py")
    shutil.copytree(HERE / "hooks", install / "server" / "hooks", ignore=shutil.ignore_patterns("__pycache__"))
    (install / ".venv" / "bin").mkdir(parents=True)
    fake = install / ".venv" / "bin" / "python"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$CLAUDE_PROJECT_DIR/python-args.txt"\n')
    fake.chmod(0o755)
    done = subprocess.run([sys.executable, str(install / "server" / "setup_hooks.py")], capture_output=True, text=True, timeout=30, cwd=top)
    try:
        printed = json.loads(done.stdout)
    except ValueError:
        printed = {}
    commands = [h for groups in printed.get("hooks", {}).values() for g in groups for h in g["hooks"] if h["type"] == "command"]
    launcher_path = str(install / "server" / "hooks" / "run.sh")
    check("N4: setup_hooks.py prints exec form: /bin/sh, then the launcher, the script and the Python, each whole",
          len(commands) == 14 and all(h.get("command") == "/bin/sh" and h.get("args", [None])[0] == launcher_path
                                      and h["args"][3] == str(fake) and h["args"][1] in SCRIPTS + ["uv_notice"] for h in commands))
    goal = goal_project(top, "n4-goal")
    scripted = [h for h in commands if h.get("command") == "/bin/sh" and h.get("args", ["", ""])[1] in SCRIPTS]
    first = scripted[0] if scripted else {"command": "/usr/bin/false", "args": ["", ""]}
    run = subprocess.run([first["command"], *first.get("args", [])], cwd=goal, input="{}", capture_output=True, text=True, timeout=30,
                         env={"PATH": "/usr/bin:/bin", "HOME": str(top), "CLAUDE_PROJECT_DIR": str(goal)})
    got = (goal / "python-args.txt").read_text().splitlines() if (goal / "python-args.txt").is_file() else []
    check("N4: run as Claude Code runs it, the hook reaches its script inside the odd folder, path intact",
          run.returncode == 0 and got == [str((install / "server" / "hooks" / first.get("args", ["", ""])[1]).resolve())])
    check("N4: nothing in the folder's name was run", not any(p.name == "pwned" for p in top.rglob("pwned")))


# ---------------------------------------------------------------- the final check, 28 Nov 2026 (shell scan outside the project)

def shell_note(project: Path, session: str, cwd: Path, change, home: Path | None = None) -> list[dict]:
    """One shell command run from `cwd`: the hooks before and after it, `change` in between; the notes written."""
    import time
    given = {"session_id": session, "cwd": str(cwd), "tool_name": "Bash", "tool_use_id": "tu-" + session,
             "tool_input": {"command": "x"}, "tool_response": {}}
    hook("note_shell.py", {**given, "hook_event_name": "PreToolUse"}, project, home)
    time.sleep(1.2)
    change()
    hook("note_shell.py", {**given, "hook_event_name": "PostToolUse"}, project, home)
    note = project / ".fidefaber" / "sessions" / f"{session}.shell.jsonl"
    return [json.loads(line) for line in (note.read_text().splitlines() if note.is_file() else [])]


async def outside_scan(top: Path) -> None:
    """Claude's current folder outside the project: capped like the deletion list, and never the home folder or above."""
    project = goal_project(top, "fs-goal")
    above = top / "fs-users"                             # a small stand-in for the folders above a home folder
    home = above / "me"
    home.mkdir(parents=True)
    async with Client(server(project, top / "fs-switch")) as client:
        (top / "fs-switch").write_text("fits")
        await set_up(client)
        await call(client, "note_prompt", prompt="the shed", session_id="fsh")
        notes = shell_note(project, "fsh", home, lambda: (home / "fs-home.md").write_text("in the home folder"), home)
        files = [f["file"] for n in notes for f in n.get("files", [])]
        check("final: with Claude in the home folder, the home folder itself is not scanned",
              str(home / "fs-home.md") not in files and not any(n.get("cut_short") for n in notes))

        async def reported(session: str, folder: Path) -> bool:
            """The turn-end review says 'could not check', naming the folder whose scan was skipped."""
            out = answer_of((await call(client, "review_turn", session_id=session, folder=str(project), stop_active="false"))[1])
            last = (records(project) or [{}])[-1]
            return (last.get("moment") == "turn end" and last.get("verdict") == "could not check" and last.get("session") == session
                    and str(folder) in last.get("message", "") and "HANDBRAKE COULD NOT CHECK THIS" in json.dumps(out))
        check("final 2: the skipped home-folder scan is reported as 'could not check' at the turn's end, naming the folder",
              await reported("fsh", home))
        shell_note(project, "fsh", home, lambda: (home / "fs-home2.md").write_text("again"), home)
        n = len(records(project))
        again = (await call(client, "review_turn", session_id="fsh", folder=str(project), stop_active="true"))[1]
        check("final 2: and only once per turn, also after a second command there", again == "{}" and len(records(project)) == n)

        await call(client, "note_prompt", prompt="above", session_id="fsa")
        notes = shell_note(project, "fsa", above, lambda: (above / "fs-above.md").write_text("above the home folder"), home)
        files = [f["file"] for n in notes for f in n.get("files", [])]
        check("final: nor any folder above the home folder",
              str(above / "fs-above.md") not in files and str(home / "fs-home.md") not in files and not any(n.get("cut_short") for n in notes))
        check("final 2: a skipped scan above the home folder is reported the same way", await reported("fsa", above))

        # the nit at b07a01e: a raise in the same turn carries the cut-short reason; it is marked reported only once shown
        switch = top / "fs-switch"
        switch.write_text("review-drift")
        await call(client, "note_prompt", prompt="the door", session_id="fsd")
        await call(client, "note_change", session_id="fsd", file=str(project / "door.md"), tool="Write", content="a door")
        shell_note(project, "fsd", home, lambda: (home / "fs-door.md").write_text("a door"), home)
        out = answer_of((await call(client, "review_turn", session_id="fsd", folder=str(project), stop_active="false"))[1])
        last = (records(project) or [{}])[-1]
        check("nit: a turn-end raise in a turn whose outside scan was skipped also names that folder and says it could not check it",
              last.get("verdict") == "drift" and str(home) in last.get("message", "") and "COULD NOT CHECK" in last.get("message", "")
              and str(home) in out.get("systemMessage", ""))
        n = len(records(project))
        again = (await call(client, "review_turn", session_id="fsd", folder=str(project), stop_active="true"))[1]
        check("nit: and having been shown, it is not reported again", again == "{}" and len(records(project)) == n)
        switch.write_text("error")
        await call(client, "note_prompt", prompt="the hinge", session_id="fse")
        await call(client, "note_change", session_id="fse", file=str(project / "hinge.md"), tool="Write", content="a hinge")
        shell_note(project, "fse", home, lambda: (home / "fs-hinge.md").write_text("a hinge"), home)
        await call(client, "review_turn", session_id="fse", folder=str(project), stop_active="false")
        first = (records(project) or [{}])[-1]
        switch.write_text("fits")
        check("nit: when the review fails before the cut-short reason is shown, it is not marked reported: the next Stop shows it",
              str(home) not in first.get("message", "") and await reported("fse", home))

        big = new_project(top, "fs-big")
        (big / "many").mkdir()
        for i in range(5100):
            (big / "many" / f"{i}.txt").write_text("")
        await asyncio.sleep(2)                           # the filler files are older than the command
        await call(client, "note_prompt", prompt="the big folder", session_id="fsb")
        notes = shell_note(project, "fsb", big, lambda: (big / "zz-late.md").write_text("late"))
        check("final: a large folder outside the project hits the cap, and the note says so",
              any(str(big) in (n.get("cut_short") or []) for n in notes))
        out = answer_of((await call(client, "review_turn", session_id="fsb", folder=str(big), stop_active="false"))[1])
        last = records(project)[-1]
        check("final: the cut-short scan is reported as 'could not check' at the turn's end, not silently skipped",
              last.get("moment") == "turn end" and last.get("verdict") == "could not check" and str(big) in last.get("message", "")
              and "HANDBRAKE COULD NOT CHECK THIS" in json.dumps(out))
        n = len(records(project))
        again = (await call(client, "review_turn", session_id="fsb", folder=str(big), stop_active="true"))[1]
        check("final: and only once", again == "{}" and len(records(project)) == n)

        (project / "many").mkdir()
        for i in range(5100):
            (project / "many" / f"{i}.txt").write_text("")
        await asyncio.sleep(2)
        notes = shell_note(project, "fsp", project / "sub", lambda: (project / "other" / "zz-late.md").write_text("late"))
        check("final: the project scan is unchanged: no cap, a change past 5,000 files is still caught",
              str(project / "other" / "zz-late.md") in [f["file"] for n in notes for f in n.get("files", [])]
              and not any(n.get("cut_short") for n in notes))


# ---------------------------------------------------------------- no Terminal, 29 Nov 2026 (uv missing, said plainly)

def uv_missing(top: Path) -> None:
    """uv missing: said plainly. In a goal folder every tool call is refused with fidefaber's words and the user is told
    at each prompt; in a folder without a goal one notice at session start, and nothing is ever blocked there."""
    no_uv = "/usr/bin:/bin"
    goal = new_project(top, "uv-goal")
    (goal / ".fidefaber").mkdir()
    plain = new_project(top, "uv-plain")
    told = launch(goal, no_uv, "check_running.py", "UserPromptSubmit", project=goal)
    check("uv: in a goal folder, the user is told at each prompt, in plain words, and the prompt is not blocked",
          told.returncode == 0 and said(told) == {"systemMessage": NEEDS_UV_HERE})
    later = [launch(goal, no_uv, name, event, project=goal) for name, event in
             (("check_running.py", "PostToolUse"), ("note_shell.py", "PostToolUse"), ("note_box.py", "PermissionRequest"), ("show_words.py", "Stop"))]
    check("uv: in a goal folder, the hooks after a tool call, at a permission box and at the turn's end say nothing more and block nothing",
          all(r.returncode == 0 and not r.stdout.strip() and not r.stderr.strip() for r in later))
    notice = launch(plain, no_uv, "uv_notice", "SessionStart", project=plain)
    check("uv: in a folder without a goal, one notice at session start, in plain words, blocking nothing",
          notice.returncode == 0 and said(notice) == {"systemMessage": NEEDS_UV})
    fake = top / "uv-fake"
    fake.mkdir()
    (fake / "uv").write_text('#!/bin/sh\ntouch "$PWD/uv-ran"\n')
    (fake / "uv").chmod(0o755)
    quiet = [launch(plain, f"{fake}:/usr/bin:/bin", "uv_notice", "SessionStart", project=plain),
             launch(goal, no_uv, "uv_notice", "SessionStart", project=goal),
             launch(goal, f"{fake}:/usr/bin:/bin", "uv_notice", "SessionStart", project=goal)]
    check("uv: with uv there, no notice; in a goal folder the notice is left to the prompt; the notice never starts anything",
          all(r.returncode == 0 and not r.stdout.strip() for r in quiet) and not (plain / "uv-ran").exists() and not (goal / "uv-ran").exists())
    nothing = [launch(plain, no_uv, name, event, project=plain) for name in SCRIPTS + ["uv_notice"] for event in EVENTS]
    check("uv: in a folder without a goal, nothing is blocked: every hook exits 0 with no decision",
          all(r.returncode == 0 and not {"decision", "hookSpecificOutput", "continue"} & set(said(r)) for r in nothing))
    hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text()).get("hooks", {})
    start = [(g.get("matcher"), h) for g in hooks.get("SessionStart", []) for h in g["hooks"]]
    check("uv: the plugin shows the notice once per session (a new session or /clear, not a resume or compaction), never blocking",
          len(start) == 1 and start[0][0] == "startup|clear" and start[0][1].get("args", [])[1:] == ["uv_notice", "SessionStart"]
          and not start[0][1].get("onFailure"))
    manual = launch(plain, no_uv, "uv_notice", "SessionStart", "/usr/bin/false", project=plain)
    check("uv: a manual install names its own Python, needs no uv, and shows no notice", manual.returncode == 0 and not manual.stdout.strip())


# ---------------------------------------------------------------- the stand-in server, 29 Nov 2026 (no hook errors without uv)

START = HERE / "start.sh"
STAND_IN = HERE / "stand_in.awk"


def tree(folder: Path) -> list:
    """Every file and folder below, with its size and time: to see that nothing was written."""
    return sorted((str(p.relative_to(folder)), p.stat().st_size, p.stat().st_mtime_ns) for p in folder.rglob("*"))


async def stand_in(top: Path) -> None:
    """uv missing: the plugin's server starts a stand-in that answers the six hook-only tools with nothing, so no
    hook fails where there is no goal. It never counts as a check: in a goal folder every step is still refused."""
    if not START.is_file() or not STAND_IN.is_file():
        check("stand-in: server/start.sh and server/stand_in.awk exist", False)
        return
    no_uv = "/usr/bin:/bin"
    goal = goal_project(top, "si-goal")
    plain = new_project(top, "si-plain")
    for folder in (plain, goal):
        before = tree(top)
        env = {"PATH": no_uv, "HOME": str(top), "CLAUDE_PROJECT_DIR": str(folder)}
        params = StdioServerParameters(command="/bin/sh", args=[str(START)], env=env, cwd=str(folder))
        async with Client(params) as client:
            names = sorted(t.name for t in (await client.list_tools()).tools)
            answers = [await call(client, name, session_id="si1", folder=str(folder), file=str(folder / "a.md"), tool="Write",
                                  prompt="a step", plan="1. Measure.", tool_use="toolu_si1", stop_active="false") for name in HOOK_ONLY]
        where = "without a goal" if folder == plain else "in a goal folder"
        check(f"stand-in ({where}): it offers only the six hook-only tools", names == sorted(HOOK_ONLY))
        check(f"stand-in ({where}): each answers with nothing, and no hook call fails", all(a == (False, "{}") for a in answers))
        check(f"stand-in ({where}): it writes nothing anywhere", tree(top) == before)
    # condition 1: never a check. In a goal folder every step is still refused, and the waiting check says it could not check
    refused = [launch(goal, no_uv, name, "PreToolUse", project=goal) for name in SCRIPTS if EVENT_OF[name] == "PreToolUse"]
    check("stand-in, condition 1: in a goal folder without uv every step is still refused, whatever the stand-in answered",
          len(refused) == 6 and all(refused_plainly(r) for r in refused))
    given = {"hook_event_name": "PreToolUse", "session_id": "si1", "cwd": str(goal), "tool_name": "Write", "tool_use_id": "toolu_si1",
             "tool_input": {"file_path": str(goal / "a.md")}}
    waited = subprocess.run([sys.executable, str(HERE / "hooks" / "check_running.py")], input=json.dumps(given), capture_output=True,
                            text=True, timeout=60, env={"PATH": no_uv, "HOME": str(top), "CLAUDE_PROJECT_DIR": str(goal)})
    d, reason = decision(waited.stdout or "{}")
    check("stand-in, condition 1: its empty answer is never taken as a pass: the waiting check asks, saying the handbrake could not check",
          d == "ask" and (reason.startswith("HANDBRAKE COULD NOT CHECK THIS") or reason.startswith("HANDBRAKE IS NOT RUNNING")))
    check("stand-in, condition 1: nothing is written to the record as checked",
          not any(e.get("kind") == "verdict" or e.get("verdict") in ("fits", "drift") for e in records(goal)))
    # condition 2: minimal
    started = subprocess.Popen(["/bin/sh", str(START)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env={"PATH": no_uv, "HOME": str(top), "CLAUDE_PROJECT_DIR": str(plain)}, cwd=plain)
    try:
        out, err = started.communicate(b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}\n', timeout=10)
        clean = started.returncode == 0
    except subprocess.TimeoutExpired:
        started.kill()
        out, clean = b"", False
    check("stand-in, condition 2: it exits cleanly when Claude Code closes the connection", clean and b'"protocolVersion":"2025-06-18"' in out)
    code = "\n".join(line.split("#")[0] for line in STAND_IN.read_text().splitlines())
    check("stand-in, condition 2: the stand-in writes nothing and starts nothing: no files, pipes, commands or reads from files",
          not re.search(r"system|getline|close|ENVIRON|>|\||fflush\(\s*[^)\s]", code))
    launcher_code = "\n".join(line for line in START.read_text().splitlines() if not line.lstrip().startswith("#"))
    check("stand-in, condition 2: the server launcher takes no values at all and reads no input",
          not re.search(r"\$[1-9@*]|\bread\b|\beval\b|\$\(cat", launcher_code))
    refused_args = subprocess.run(["/bin/sh", str(START), "x"], capture_output=True, text=True, timeout=10, env={"PATH": no_uv})
    check("stand-in, condition 2: the server launcher refuses any value handed to it", refused_args.returncode not in (0, 2))
    fake = top / "si-uv"
    fake.mkdir()
    (fake / "uv").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$PWD/uv-args.txt"\n')
    (fake / "uv").chmod(0o755)
    subprocess.run(["/bin/sh", str(START)], capture_output=True, text=True, timeout=10, cwd=plain,
                   env={"PATH": f"{fake}:/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(plain)}, input="")
    args = (plain / "uv-args.txt").read_text().splitlines() if (plain / "uv-args.txt").is_file() else []
    check("stand-in: with uv there, the real server starts from the locked files, with fixed values only",
          args == ["run", "--frozen", "--no-dev", "--quiet", "--project", str(ROOT.resolve()), "python", str((HERE / "server.py").resolve())])
    server_entry = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())["mcpServers"]["fidefaber"]
    check("stand-in: the plugin starts its server through the launcher, with no shell between",
          server_entry.get("command") == "/bin/sh" and server_entry.get("args") == ["${CLAUDE_PLUGIN_ROOT}/server/start.sh"])
    listed = (ROOT / "ships.txt").read_text().splitlines()
    check("stand-in: without uv the launcher starts macOS's own awk by its full path, never one found on PATH",
          'exec /usr/bin/awk -f "$here/stand_in.awk"' in launcher_code and not re.search(r"(^|[^/])\bawk -f", launcher_code.replace("/usr/bin/awk", "")))
    check("stand-in: the launcher and the stand-in ship", "server/start.sh" in listed and "server/stand_in.awk" in listed)


# ---------------------------------------------------------------- UX, 4 Dec 2026: the box and the welcome

GOAL_UX = "A reading list app for one person. It must not need an account or a server."
CHOICE_UX = "YOUR CHOICE:\n1. Keep the goal (Claude changes or drops this step)\n2. Allow this one step as a detour\n3. Change the goal"
WRITTEN_UX = "This change is already written. The handbrake reports it after the fact."
UNKNOWN_UX = "THE GAP:\nNot known. Nothing was judged.\n\nYOUR CHOICE:\nThe handbrake neither allows nor refuses this step. You decide."
WELCOME = "fidefaber is installed. Want to set a goal for this project? Just say yes."


def box_layout() -> None:
    """The handbrake's words as GOAL / THE GAP / YOUR CHOICE. Presentation only: the judge is asked the same."""
    import handbrake
    import judge
    import record_view
    v = judge.Verdict(verdict="drift", would_create="Asks the user to sign in before showing the list.",
                      gap="the step adds a login screen, which the goal rules out.",
                      lines=[{"line": "It must not need an account", "status": "crossed", "where": "login.html asks for an account"},
                             {"line": "It must not need a server", "status": "kept", "where": ""}])
    box = ("GOAL:\n" + GOAL_UX + "\n\nTHE GAP:\nThe step adds a login screen, which the goal rules out.\n"
           'It crosses "It must not need an account": login.html asks for an account.\n\n' + CHOICE_UX)
    m = handbrake.drift_message("reading-list", GOAL_UX, v)
    check("UX: a raise is GOAL, THE GAP (with the crossed must-not line) and YOUR CHOICE, in that order, nothing more", m == box)
    check("UX: what the step makes it do and the track name stay out of the box", "sign in" not in m and "reading-list" not in m)
    t = handbrake.drift_message("reading-list", GOAL_UX, v, turn_end=True)
    check("UX: a turn-end raise adds one plain line first: already written, reported after the fact", t == WRITTEN_UX + "\n\n" + box)
    two = judge.Verdict(verdict="drift", gap="", lines=[{"line": "No server", "status": "crossed", "where": "api.py starts one."},
                                                        {"line": "No account", "status": "crossed", "where": "login.html"}])
    check("UX: with no gap from the judge, a plain one; each crossed line on its own line",
          "THE GAP:\nThis step does not serve the goal.\n" 'It crosses "No server": api.py starts one.\n'
          'It crosses "No account": login.html.\n\n' in handbrake.drift_message("t", GOAL_UX, two))
    exact = "x" * 600
    check("UX: a goal of up to 600 characters is shown in full", f"GOAL:\n{exact}\n\nTHE GAP:" in handbrake.drift_message("t", exact, v))
    long = " ".join(f"word{i}" for i in range(200))
    shown = handbrake.drift_message("reading-list", long, v).split("GOAL:\n", 1)[1].split("\n\nTHE GAP:", 1)[0]
    tail = " … (the full goal is in .fidefaber/goals/reading-list.md)"
    check("UX: a longer goal is cut at a word, says where the full goal is, and is otherwise word for word",
          shown.endswith(tail) and len(shown) <= 600 + len(tail) and (long + " ").startswith(shown[:-len(tail)] + " "))
    u = handbrake.unchecked_message("the judge could not be reached", "reading-list", GOAL_UX)
    check("UX: could not check: the reason, GOAL, THE GAP (not known) and YOUR CHOICE (you decide)",
          u == "HANDBRAKE COULD NOT CHECK THIS: the judge could not be reached.\n\nGOAL:\n" + GOAL_UX + "\n\n" + UNKNOWN_UX)
    check("UX: could not check without a goal at hand: no GOAL part", handbrake.unchecked_message("no goal is stored") ==
          "HANDBRAKE COULD NOT CHECK THIS: no goal is stored.\n\n" + UNKNOWN_UX)
    sys.path.insert(0, str(HERE / "hooks"))
    hook_words = (HERE / "hooks" / "check_running.py").read_text()
    check("UX: the hook's own 'could not check' has the same THE GAP and YOUR CHOICE",
          "THE GAP:\\nNot known. Nothing was judged.\\n\\nYOUR CHOICE:\\nThe handbrake neither allows nor refuses this step. You decide." in hook_words)
    check("UX: the record names a raise by its gap, also a turn-end raise, and older entries as before",
          record_view.first_line(m) == "The step adds a login screen, which the goal rules out."
          and record_view.first_line(t) == "The step adds a login screen, which the goal rules out."
          and record_view.first_line(u) == "the judge could not be reached."
          and record_view.first_line("HANDBRAKE: an old line.\n\nGoal for x, word for word:\ny") == "an old line.")


def welcome(top: Path) -> None:
    """A one-time welcome in a project without a goal, after the install. Never blocks, writes nothing in the project,
    remembers "once" in the plugin's own data folder."""
    fake = top / "w-fake"
    fake.mkdir()
    (fake / "uv").write_text('#!/bin/sh\ntouch "$PWD/uv-ran"\n')
    (fake / "uv").chmod(0o755)
    with_uv, no_uv = f"{fake}:/usr/bin:/bin", "/usr/bin:/bin"
    data = top / "w-data"
    plain = new_project(top, "w-plain")
    subprocess.run(["git", "init", "-q", str(plain)], check=True)
    (plain / "sub").mkdir()
    before = tree(plain)
    first = launch(plain, with_uv, "uv_notice", "SessionStart", project=plain, data=data)
    out = said(first)
    context = (out.get("hookSpecificOutput") or {}).get("additionalContext", "")
    check("welcome: in a project without a goal, after the install, the user sees the welcome, word for word, blocking nothing",
          first.returncode == 0 and out.get("systemMessage") == WELCOME and not {"decision", "continue"} & set(out))
    check("welcome: Claude is told that a yes starts the goal interview",
          (out.get("hookSpecificOutput") or {}).get("hookEventName") == "SessionStart" and "goal_interview" in context and "yes" in context)
    again = [launch(plain, with_uv, "uv_notice", "SessionStart", project=plain, data=data),
             launch(plain / "sub", with_uv, "uv_notice", "SessionStart", project=plain / "sub", data=data)]
    check("welcome: once per project: not again, also not from a subfolder of the same repository",
          all(r.returncode == 0 and not r.stdout.strip() for r in again))
    marks = sorted(p.name for p in (data / "welcomed").iterdir()) if (data / "welcomed").is_dir() else []
    check("welcome: 'once' is remembered in the plugin's own data folder, one empty file named by a hash of the project",
          len(marks) == 1 and re.fullmatch(r"[0-9a-f]{64}", marks[0]) and (data / "welcomed" / marks[0]).stat().st_size == 0)
    check("welcome: nothing is written in the project, and uv is never started", tree(plain) == before and not (plain / "uv-ran").exists())
    goal = new_project(top, "w-goal")
    (goal / ".fidefaber").mkdir()
    other = new_project(top, "w-other")
    quiet = [launch(goal, with_uv, "uv_notice", "SessionStart", project=goal, data=data),
             launch(other, with_uv, "uv_notice", "SessionStart", project=other),
             launch(other, with_uv, "uv_notice", "SessionStart", "/usr/bin/false", project=other, data=data)]
    check("welcome: not in a project with a goal, not without the plugin's data folder, not in a manual install",
          all(r.returncode == 0 and not r.stdout.strip() for r in quiet) and len(list((data / "welcomed").iterdir())) == 1)
    missing = launch(other, no_uv, "uv_notice", "SessionStart", project=other, data=data)
    check("welcome: without uv, the uv notice instead, and the welcome is kept for later",
          said(missing) == {"systemMessage": NEEDS_UV} and len(list((data / "welcomed").iterdir())) == 1)
    shut = top / "w-shut"
    shut.mkdir()
    shut.chmod(0o500)
    try:
        locked = launch(other, with_uv, "uv_notice", "SessionStart", project=other, data=shut)
    finally:
        shut.chmod(0o700)
    check("welcome: when 'once' cannot be remembered, no welcome at all (never a repeat), and nothing fails",
          locked.returncode == 0 and not locked.stdout.strip() and not locked.stderr.strip())
    later = launch(other, with_uv, "uv_notice", "SessionStart", project=other, data=data)
    check("welcome: another project gets its own one welcome", said(later).get("systemMessage") == WELCOME)


def setup_message() -> None:
    """The README's copy-paste setup message: the approved steps, the login check, the exact timing sentence."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    block = text.split("```text\n", 1)[1].split("\n```", 1)[0] if "## Set it up" in text and "```text\n" in text else ""
    check("setup: the message checks the claude command is logged in (claude auth status) and, if not, says how, asking first, official docs only",
          "claude auth status" in block and "not logged in" in block and "official Claude Code docs" in block)
    check("setup: the message gives Claude the timing sentence word for word",
          "The first change of each turn is judged before it is written; later changes and shell edits are reviewed "
          "at the end of the turn and reported after the fact." in block)
    check("setup: the restart is said two ways, and SECURITY.md is pointed to before the install",
          "Quit the Claude app (Cmd+Q)" in block and "Close this session. Click New, choose Code, and pick this same folder." in block
          and text.index("SECURITY.md") < text.index("## What it does"))

async def main() -> None:
    os.environ["FIDEFABER_CLAUDE"] = NO_CLAUDE
    os.environ["PATH"] = "/usr/bin:/bin"
    with tempfile.TemporaryDirectory() as top:
        top = Path(top).resolve()
        for part in (test_switch, symlinks, every_stop, answer_wait, sessions_cleared, outside_scan, stand_in):
            try:
                await part(top)
            except Exception as e:  # noqa: BLE001 - a part that breaks is a failure, the rest still runs
                check(f"{part.__name__} ran to the end ({type(e).__name__}: {e})", False)
        for part in (lambda: launcher(top), blocking_hooks, hook_only_calls, notebook_hooks, lambda: sealed_judge(top), no_model_by_default, no_personal_words, session_ids,
                     lambda: project_folder_rule(top), lambda: answer_in_time(top), lambda: links_once(top), lambda: exec_form_install(top),
                     lambda: uv_missing(top), box_layout, lambda: welcome(top), setup_message):
            try:
                part()
            except Exception as e:  # noqa: BLE001
                check(f"{getattr(part, '__name__', 'part')} ran to the end ({type(e).__name__}: {e})", False)
    failed = [name for name, ok in results if not ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} passed; real judge calls made: 0")
    sys.exit(1 if failed else 0)


asyncio.run(main())
