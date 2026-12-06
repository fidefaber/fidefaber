"""Local check for slice B, without Claude.

Starts the server as Claude Code would, pointed at a temporary project
folder, and proves: the three tools exist, saved text comes back word for
word, an earlier goal is kept in history, and one goal folder serves a
repository and all its worktrees.
"""

import asyncio
import subprocess
import sys
import tempfile
from pathlib import Path

from mcp import Client
from mcp.client.stdio import StdioServerParameters

HERE = Path(__file__).resolve().parent
FIRST = 'A reading list for one reader — it answers "what do I read next?" in one screen; no shop, no chat. Done when a month of reading is planned from it alone.'
SECOND = "A reading list for one reader that shows what to read next in one screen, and nothing else."
results: list[tuple[str, bool]] = []


def check(name: str, ok: bool) -> None:
    results.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name)


async def call(client: Client, tool: str, **arguments: str) -> tuple[bool, str]:
    result = await client.call_tool(tool, arguments)
    text = result.content[0].text if result.content else ""
    return bool(result.is_error), text


def git(folder: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-C", str(folder), "-c", "user.name=check", "-c", "user.email=check@example.invalid", *arguments],
        check=True,
        capture_output=True,
    )


def server_for(project: Path) -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=[str(HERE / "server.py")],
        env={"CLAUDE_PROJECT_DIR": str(project)},
    )


async def repository_checks() -> None:
    with tempfile.TemporaryDirectory() as top:
        top = Path(top).resolve()

        # An ordinary repository with a worktree inside it, as the Claude app makes them,
        # and one beside it.
        main = top / "main"
        main.mkdir()
        git(main, "init", "-q")
        (main / "README.md").write_text("check\n")
        git(main, "add", "README.md")
        git(main, "commit", "-q", "-m", "first")
        inside = main / ".claude" / "worktrees" / "inside"
        beside = top / "beside"
        git(main, "worktree", "add", "-q", str(inside), "-b", "inside")
        git(main, "worktree", "add", "-q", str(beside), "-b", "beside")
        main_file = main / ".fidefaber" / "goals" / "reading-list.md"

        async with Client(server_for(inside)) as client:
            error, text = await call(client, "save_goal", track="reading-list", paragraph=FIRST)
            check("a save from a worktree lands in the repository's main folder", not error and main_file.is_file() and f"File: {main_file}" in text)
            check("nothing is written in the worktree itself", not (inside / ".fidefaber").exists())

        async with Client(server_for(main)) as client:
            error, text = await call(client, "get_goal", track="reading-list")
            check("the main folder finds the goal saved from a worktree", not error and text.endswith("\n\n" + FIRST))

        async with Client(server_for(beside)) as client:
            error, text = await call(client, "get_goal", track="reading-list")
            check("a worktree beside the main folder finds the same goal", not error and text.endswith("\n\n" + FIRST) and f"File: {main_file}" in text)

        sub_folder = main / "docs"
        sub_folder.mkdir()
        async with Client(server_for(sub_folder)) as client:
            error, text = await call(client, "get_goal", track="reading-list")
            check("a subfolder of the repository finds the same goal", not error and f"File: {main_file}" in text)

        git(main, "worktree", "remove", "--force", str(inside))
        async with Client(server_for(main)) as client:
            error, text = await call(client, "get_goal", track="reading-list")
            check("the goal outlives the worktree it was saved from", not error and text.endswith("\n\n" + FIRST))

        # A folder that is not a git repository.
        plain = top / "plain"
        plain.mkdir()
        async with Client(server_for(plain)) as client:
            error, text = await call(client, "save_goal", track="reading-list", paragraph=FIRST)
            check("a folder that is not a git repository keeps the goal in itself", not error and (plain / ".fidefaber" / "goals" / "reading-list.md").is_file())

        # An unusual repository: a bare one, with a worktree. There is no ordinary main folder.
        bare = top / "bare.git"
        git(top, "init", "-q", "--bare", str(bare))
        seed = top / "seed"
        git(top, "clone", "-q", str(main), str(seed))
        git(seed, "push", "-q", str(bare), "HEAD:refs/heads/main")
        odd = top / "odd"
        git(bare, "worktree", "add", "-q", str(odd), "main")
        async with Client(server_for(odd)) as client:
            error, text = await call(client, "save_goal", track="reading-list", paragraph=FIRST)
            check("an unusual repository falls back to the project folder", not error and (odd / ".fidefaber" / "goals" / "reading-list.md").is_file() and not (bare / ".fidefaber").exists())


async def main() -> None:
    await repository_checks()
    with tempfile.TemporaryDirectory() as project:
        project = str(Path(project).resolve())
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(HERE / "server.py")],
            env={"CLAUDE_PROJECT_DIR": project},
        )
        goals = Path(project) / ".fidefaber" / "goals"

        async with Client(params) as client:
            tools = sorted(t.name for t in (await client.list_tools()).tools)
            described = {t.name: t.description or "" for t in (await client.list_tools()).tools}
            check("goal_interview starts on plain words: \"Help me agree a goal for this project\", \"Set a fidefaber goal for this folder\"",
                  "set, agree or change a goal for this project or folder" in described.get("goal_interview", "")
                  and "Help me agree a goal for this project" in described.get("goal_interview", "")
                  and "Set a fidefaber goal for this folder" in described.get("goal_interview", ""))
            check("server starts and lists exactly its eleven tools", tools == ["allow_detour", "check_change", "check_plan", "get_goal", "goal_interview", "note_change", "note_prompt", "note_stop", "review_turn", "save_goal", "use_track"])

            error, text = await call(client, "get_goal", track="reading-list")
            check("before any save, get_goal says no goal is stored", not error and "No goal is stored" in text)

            error, text = await call(client, "goal_interview", track="reading-list")
            check("goal_interview returns the script with all four questions", not error and all(q in text for q in __import__("interview").QUESTIONS))
            check("goal_interview stored nothing", not goals.exists())

            error, text = await call(client, "save_goal", track="reading-list", paragraph=FIRST)
            check("save_goal returns the saved text word for word", not error and text.endswith("\n\n" + FIRST))
            check("the goal file holds the saved text word for word", (goals / "reading-list.md").read_text(encoding="utf-8").split("\n")[4] == FIRST)

            error, text = await call(client, "get_goal", track="reading-list")
            check("get_goal returns the saved text word for word", not error and text.endswith("\n\n" + FIRST))
            check("no history file after the first save", not (goals / "reading-list-history.md").exists())

            error, text = await call(client, "save_goal", track="reading-list", paragraph=SECOND)
            check("second save returns the new text word for word", not error and text.endswith("\n\n" + SECOND))
            history = (goals / "reading-list-history.md").read_text(encoding="utf-8")
            check("the earlier goal is kept in the history file, word for word", FIRST in history.split("\n"))

            error, text = await call(client, "get_goal", track="reading-list")
            check("get_goal now returns the new text", not error and text.endswith("\n\n" + SECOND))

            error, text = await call(client, "save_goal", track="reading-list", paragraph=SECOND)
            check("saving the same text again changes nothing", not error and "Nothing was changed" in text and history == (goals / "reading-list-history.md").read_text(encoding="utf-8"))

            error, text = await call(client, "save_goal", track="flow", paragraph="A second track.")
            error2, text2 = await call(client, "get_goal", track="reading-list")
            check("a second track gets its own file and leaves the first alone", not error and (goals / "flow.md").is_file() and text2.endswith("\n\n" + SECOND))

            error, _ = await call(client, "save_goal", track="../outside", paragraph="x")
            check("a track name that could leave the folder is refused", error)

            error, _ = await call(client, "save_goal", track="reading-list", paragraph="one\n\ntwo")
            error2, text2 = await call(client, "get_goal", track="reading-list")
            check("text with more than one paragraph is refused and the goal is untouched", error and text2.endswith("\n\n" + SECOND))

        params.env = {"CLAUDE_PROJECT_DIR": project}
        async with Client(params) as client:
            error, text = await call(client, "get_goal", track="reading-list")
            check("a freshly started server finds the goal again", not error and text.endswith("\n\n" + SECOND))

    params = StdioServerParameters(command=sys.executable, args=[str(HERE / "server.py")], env={"CLAUDE_PROJECT_DIR": ""})
    async with Client(params) as client:
        error, text = await call(client, "save_goal", track="reading-list", paragraph=FIRST)
        check("with no project folder given, nothing is stored and it says so", error and "not told which project folder" in text)

    failed = [name for name, ok in results if not ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} passed")
    sys.exit(1 if failed else 0)


sys.path.insert(0, str(HERE))
asyncio.run(main())
