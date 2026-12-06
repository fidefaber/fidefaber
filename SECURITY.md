# Security

## Reporting a problem

Please report security problems privately, through GitHub's private vulnerability reporting: on this repository's **Security** tab, choose **Report a vulnerability**. Do not open a public issue for a security problem.

## What fidefaber does on your machine

A plugin runs with your rights. fidefaber:

- **reads** the plans Claude writes and the files Claude changes in a project with a goal, and notes which files a shell command changed;
- **writes** only in the project's `.fidefaber/` folder (in a git repository, in its main folder) and in the plugin's own data folder (its Python environment, the judge's empty working folder, and one empty file per project in `welcomed/`, named by a hash of the project's folder, so that the welcome is shown only once). A manual install keeps the judge's folder in `judge/` inside its own repository instead. In a folder without a goal it writes nothing;
- **never follows a symbolic link** in `.fidefaber/`: while that folder is, or holds, a link, fidefaber reads and writes nothing there and says it could not check;
- **starts** your own `claude` command for each judge call, with no tools, no MCP servers, no user, project or local settings, no auto memory and no saved session. Settings your organisation manages still apply to it; if the judge reports any tool, MCP server or hook at start-up, its answer is not used;
- **starts** its hook scripts through a small `/bin/sh` launcher that takes only fixed values from the hook settings (never your text, file names or tool input), and does nothing where the project has no `.fidefaber/` folder, except one notice as a session starts: when uv is missing, that it is missing; otherwise, once per project, the welcome that offers to set a goal;
- **starts** `uv`, which on first use fetches Python 3.13 and the locked packages;
- **without uv, starts** `/usr/bin/awk` running `server/stand_in.awk` in place of its server: it reads only Claude Code's messages, writes nothing and checks nothing.

## What it sends where

- **To the judge**, through your own `claude` login, so it goes to Anthropic like any Claude Code prompt:
  - the goal and any allowed detours;
  - your request for that turn;
  - the plan text or the changed files' contents, cut to at most 24,000 characters per step (the turn-end review shares that limit across its changes).
- **If a changed file holds secrets, its contents go to the judge.** Keep secrets out of the files Claude changes. The shell review can also send files Claude did not change: any file in the project, or in the folder Claude moved to outside it (never your home folder or above; a command run there, or in a folder too large to scan, is reported as "could not check"), that changed while a command ran.
- **Text in those files can steer the judge** (prompt injection). At worst a drifting step passes; the judge has no tools and runs nothing. Hardening is planned for a later version.
- **Nothing of yours is sent anywhere else.** The goal, the record and your files stay in the project's `.fidefaber/` folder and on your machine.
- **Downloads.** On first use, uv downloads Python 3.13 and the locked packages from the internet, unless they are already on your machine. The packages are pinned and checked against the hashes in `uv.lock`.
