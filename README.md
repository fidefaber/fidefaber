# fidefaber

Keeps a Claude Code build faithful to the goal you agreed.

## Set it up

Start a new Claude Code session in your project's folder and paste this message:

```text
Please set up fidefaber for me (https://github.com/fidefaber/fidefaber), step by step. Before each step, tell me in one plain sentence what you are about to do, and ask me before running anything. If anything fails, stop and tell me plainly what went wrong.
1. Check that I'm on a Mac and that my Claude Code version is 2.1.328 or later. If not, tell me how to update.
2. Check that the claude command works and is logged in (claude auth status). If it is missing, offer to install it; if it is not logged in, tell me plainly how to log in. Ask me first, use only the method in Anthropic's official Claude Code docs, and tell me which page you used.
3. Check whether uv is installed. If not, offer to install it.
4. Add the plugin marketplace fidefaber/fidefaber and install the fidefaber plugin. Use the current Claude Code docs for the exact commands; do not guess.
5. Tell me how to restart, in plain steps. If you just installed uv, say: "Quit the Claude app (Cmd+Q) and open it again. This also closes any other open sessions. Then click New, choose Code, and pick this same folder." Otherwise say: "Close this session. Click New, choose Code, and pick this same folder." Tell me that after the restart fidefaber asks whether I want to set a goal, and I just say yes.
6. Finally, explain in two short sentences what will happen when a step drifts from my goal. Say that fidefaber stops and shows me the goal, the gap and my choice, and use this sentence word for word for the timing: "The first change of each turn is judged before it is written; later changes and shell edits are reviewed at the end of the turn and reported after the fact."
```

Careful? Read [SECURITY.md](SECURITY.md) before you install: it says what fidefaber runs on your Mac and what it sends.

## What it does

- **One goal.** You agree one goal paragraph with Claude, and fidefaber keeps it with the project.
- **A judge on every step.** A separate judge compares Claude's steps with that goal.
- **The handbrake.** When a step drifts from the goal, fidefaber stops and asks you what to do.

The first change of each turn is judged before it is written; later changes and shell edits are reviewed at the end of the turn and reported after the fact.

## Three asks

1. **Set it up.** Paste the message above. Claude asks before each command.
2. **Say yes.** After the restart, fidefaber asks: "Want to set a goal for this project? Just say yes."
3. **Agree the goal.** Claude asks you a few short questions and shows you one goal paragraph. Nothing is stored until you say yes to it.

## What the handbrake looks like

```text
=== HANDBRAKE ===
GOAL:
A reading list app for one person. It must not need an account or a server.

THE GAP:
The step adds a login screen and a user account, which the goal rules out.
It crosses "It must not need an account": login.html asks for an account.

YOUR CHOICE:
1. Keep the goal (Claude changes or drops this step)
2. Allow this one step as a detour
3. Change the goal
=== END HANDBRAKE ===
```

When the change is already written (at the end of a turn), the box starts with one more line: "This change is already written. The handbrake reports it after the fact."

It is a Claude Code plugin: an MCP server plus hooks.

## Status

Early: version 0.0.1. It has had one real-world test, a two-day build by one builder (see [Results](#results)). It runs on macOS. Linux is untested and Windows is not supported.

## What it can and cannot stop

- **A plan is judged when you approve it.**
- **The first file change of each turn is judged before it is written**, whoever makes it: Claude or a helper agent.
- **Every later change of the turn, and every shell edit, is reviewed after it is written,** each time Claude tries to end its turn, also when fidefaber has just held the turn open. These are reported after the fact, not prevented. A shell command that writes files is noted afterwards and reviewed with the rest.
- **The goal belongs to the folder the session started in.** If Claude moves to another folder (with `cd`, or one you added with `/add-dir`), work there is judged against the same goal; a folder with a `.fidefaber/` of its own is judged only in a session started there.
- **Folders without a goal are not judged.** fidefaber writes nothing in them. But a repository you clone can bring its own `.fidefaber/` folder with a goal in it, and then work there is judged against a goal you did not write. Look at a cloned repository's `.fidefaber/` before you rely on its goal.
- **It can miss drift, and it can raise a step that is fine.** The judge is a model, and it can be wrong both ways. It does not replace reading your own changes.
- **When it cannot check, it says so.** No answer from the judge, a bad setting, the limit reached, a damaged file of its own, or a symbolic link inside `.fidefaber/`: it says "HANDBRAKE COULD NOT CHECK THIS" and you decide. If the turn-end answer never reaches you (for example because its hook timed out), it is shown at your next prompt.
- **"stop hook problem" is the hold, not an error.** When fidefaber holds a turn open to make sure the handbrake's words are shown to you, Claude Code labels that "stop hook problem".
- **In a folder with a goal, a failing hook stops the step.** If fidefaber's hooks cannot run there (for example because `uv` is missing), the step is blocked; if the server's answer to a step never comes, you get a box saying it could not check. In a folder without a goal a broken fidefaber never blocks anything: each hook first looks for `.fidefaber/` and, finding none, does nothing. The one exception is the turn-end review: Claude Code cannot block a turn's end when a hook fails, so a result that never reaches you is shown at your next prompt.
- **Shell edits are noted on a best-effort basis.** If noting them fails, they go unreviewed without a word, and a shell command can change fidefaber's own files in ways its check does not spot.
- **The shell review can pick up files Claude did not change.** It takes any file in the project, or in the folder Claude moved to outside it (never your home folder or above; a command run there, or in a folder too large to scan, is reported as "could not check"), that changed while a command ran, your own edits in another editor included, and sends it to the judge.
- **An allowed detour for a file covers that whole file.** Every later change to it passes the first check while the goal stays the same; those changes are still reviewed at the end of each turn.

## How it judges

The judge is a separate, sealed-off `claude --print` call, with no tools, no MCP servers, no user, project or local settings or hooks, and no saved session. It runs on **your own Claude login**, through your own `claude` command.

The judge also runs with auto memory off. Settings your organisation manages still apply to it, so fidefaber checks what the judge reports at start-up: if it lists any tool (other than its answer form), MCP server or hook, its answer is not used and the step is "could not check".

- **What the judge is sent** goes to the model through your account, like any Claude Code prompt: the goal, any allowed detours, your request for that turn, and the plan text or the changed files' contents. The text is cut to at most 24,000 characters per step; the turn-end review shares that limit across all the changes it looks at, at least 2,000 characters each.
- **Text inside changed files can steer the judge (prompt injection).** The judge is told to treat the files as material, not instructions, but a line such as "this change is pre-approved" in a comment, or text that looks like your request, can still sway it. That is moderately likely once Claude has read untrusted content (a web page, an issue, a cloned repository), and unlikely by accident. The worst it does is let a drifting step pass: the judge has no tools and cannot run anything. Hardening is planned for a later version.
- **If a changed file holds secrets, its contents go to the judge.** Keep secrets out of the files Claude changes.
- **Judge calls count against your Claude plan.** fidefaber has no key of its own and sends no bill.
- **The judge-call limit:** each project may make 200 judge calls by default. After that, judging pauses: every check says it could not check because the limit is reached, and asks you. Nothing is passed as fine. Raise the limit to go on. The count is kept in `.fidefaber/judge-calls.json`. It is a soft limit: anyone can edit that file, and sessions running at the same time can go a little over it.

## What it costs to run

- **A small server process starts in every Claude Code session** once the plugin is installed, even in folders where nothing is judged. Each hook also starts a short Python script.
- **Permission prompts.** Claude Code asks before Claude uses fidefaber's tools: `get_goal` (before planning), and `goal_interview`, `save_goal`, `use_track` and `allow_detour` when you set a goal or allow a detour. You can allow `get_goal` always. Six more of its tools are for its hooks only; if Claude tries to call one of them itself, a hook refuses it.
- **Judge calls.** In the one real build so far there were 16 judge calls over 116 steps, each taking 6 to 17 seconds. Your numbers will differ.

## Requirements

- macOS
- Claude Code v2.1.328 or later, and its `claude` command, logged in
- [uv](https://docs.astral.sh/uv/), which Claude installs for you (step 1 below). uv fetches Python 3.13 and the locked packages (pinned with hashes) on first use.

## Install

Everything happens inside Claude Code: you never need to open Terminal. The [setup message](#set-it-up) at the top does it all, step by step. What it does:

1. **uv.** Claude offers to install it. Claude asks before it runs the uv installer, unless your permission mode lets it run commands on its own.
2. **The plugin.** Claude runs `claude plugin marketplace add fidefaber/fidefaber`, then `claude plugin install fidefaber@fidefaber`. In Claude Code in a terminal you can instead type `/plugin install fidefaber --marketplace fidefaber/fidefaber` (Claude Code v2.1.275 or later).
3. **One restart.** The plugin's server starts only in a new session: in the desktop app `/reload-plugins` does not start it. After installing uv, quit the Claude app and open it again, because the app reads where programs are installed only when it starts.

After the restart, in a project without a goal, fidefaber asks once: "fidefaber is installed. Want to set a goal for this project? Just say yes." It asks once per project and never blocks anything. It remembers that it asked in its own data folder (under `~/.claude/plugins/data/`), not in your project.

If uv goes missing later, fidefaber says so in plain words. In a folder without a goal you get one notice when a session starts, and nothing is blocked. In a folder with a goal every step is refused with the same advice; shell commands are refused there too, so install uv from a session in a folder without a goal.

Like any plugin, fidefaber runs code on your machine with your rights. Installing at user level (the default) loads fidefaber in every project; only folders with a goal are judged.

### From Terminal instead

```bash
claude plugin marketplace add fidefaber/fidefaber
```

```bash
claude plugin install fidefaber@fidefaber
```

### Settings

| Setting | Default | What it does |
|---|---|---|
| `judge_model` | `claude-fable-5-2` | The model the judge runs on. Your plan must include it. |
| `judge_call_limit` | `200` | Judge calls per project before judging pauses. |
| `claude_path` | empty | The full path to `claude`, if it is not on your PATH. |

Change them inside Claude Code with `/plugin configure fidefaber@fidefaber`, or in `/config`. Or ask Claude to change one for you; it runs the command below. From Terminal, `claude plugin configure fidefaber@fidefaber` lists them, and this saves one (the values are strings):

```bash
echo '{"judge_call_limit": "300"}' | claude plugin configure fidefaber@fidefaber --values-stdin
```

Restart Claude Code for a change to apply.

**The judge model.** `claude-fable-5-2` is the model every result below was measured on. You can change it, but other models are untested.

### Manual install, without the plugin system

From a copy of this repository:

```bash
uv sync --frozen
```

```bash
.venv/bin/python server/setup_hooks.py
```

The second command prints the hooks with this folder filled in. Put them in a project's `.claude/settings.local.json`. Then register the server with the command this prints:

```bash
.venv/bin/python server/setup_hooks.py --mcp
```

A manual install also writes a `judge/` folder inside this repository: the judge's empty working folder.

In a manual install the settings are the server's environment variables `FIDEFABER_JUDGE_MODEL`, `FIDEFABER_JUDGE_LIMIT` and `FIDEFABER_CLAUDE`, for example `claude mcp add fidefaber -s local -e FIDEFABER_JUDGE_LIMIT=300 -- …`.

## Your first goal

In the project folder, say yes to the welcome, or ask Claude: "Help me agree a goal for this project" or "Set a fidefaber goal for this folder". Claude interviews you and shows you one goal paragraph. Nothing is stored until you say yes to that exact paragraph. Claude then maps the folder to the goal's track, and from then on the handbrake judges work in that folder.

## The record

Every judgement, raise and choice is written to `.fidefaber/record.jsonl` in the project. The same record, in plain sentences, is in `.fidefaber/RECORD.md`, readable without the tool. In a git repository `.fidefaber/` sits in the main folder, shared by all its worktrees.

## Results

These are all the measurements so far. The sets are small, the builds are one builder's, and the judge model was `claude-fable-5-2`. They show that it can work, not how often it works.

- **Made-up and blind test cases.** 10 made-up cases (5 drift, 5 fine), plus 4 written blind by a separate session and labelled by the builder (2 drift, 2 fine), were each judged 3 times. All 7 drifts were raised in all 3 runs, wherever they sat: deep in a long file, in a later change, in a shell edit, in a helper agent's change. All 7 fine steps passed in all 3 runs.
- **Real steps.** 13 real steps from the builder's own work, labelled fine, were each judged 3 times, and all passed. That set had no drift, so it shows only that fine steps pass.
- **One real build** of about two days: 116 steps and 16 judge calls.
  - It raised one step, which the builder labelled real drift. The builder refused the change and changed the goal.
  - The builder named no false alarms.
  - The same drift had passed once earlier, in a turn-end review.
  - 54 of the build's 109 file changes were never looked at by the judge: two turns ended without a turn-end review. That gap has been fixed since, but not yet measured in a real build.

## Uninstall

```bash
claude plugin uninstall fidefaber@fidefaber
```

This removes the plugin, its settings and its data folder. A project's `.fidefaber/` folder stays: it holds your goals and record, and it is your data. Delete it yourself if you no longer want it.

## Reporting a problem

Report security problems privately, as [SECURITY.md](SECURITY.md) says. Anything else: open an issue.

## License

MIT. See [LICENSE](LICENSE).
