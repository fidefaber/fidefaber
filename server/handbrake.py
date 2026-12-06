"""The handbrake: what is checked, and the words it uses.

The hooks call the server at two moments: when a plan is put up for approval
and at the first file change in a turn (and again after the user denied one).
This file decides the answer. The
judgement about meaning comes from judge.py; every word shown to the user is
written here or is the stored goal.

Nothing in here is allowed to fail silently: every problem becomes a
"HANDBRAKE COULD NOT CHECK THIS" answer.

Slice D: everything this file sees goes into the record (storage.record):
each verdict, each failure, and what followed a raise as fidefaber itself
saw it. Recording never changes what is judged or raised.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import judge
import settings
import storage

START_MARK = "=== HANDBRAKE ==="
END_MARK = "=== END HANDBRAKE ==="
# The box the user sees (UX, 4 Dec 2026): GOAL, THE GAP, YOUR CHOICE. Words only; the judge is asked the same.
CHOICES = "YOUR CHOICE:\n1. Keep the goal (Claude changes or drops this step)\n2. Allow this one step as a detour\n3. Change the goal"
ALREADY_WRITTEN = "This change is already written. The handbrake reports it after the fact."
NOT_JUDGED = ("THE GAP:\nNot known. Nothing was judged.\n\n"
              "YOUR CHOICE:\nThe handbrake neither allows nor refuses this step. You decide.")
GOAL_SHOWN = 600   # a longer goal is cut at a word in the box; the goal file keeps every word

# Claude's own plan files. A plan is judged once, at approval, not when its file is written.
PLANS_FOLDER = Path.home() / ".claude" / "plans"
# How much of a change the judge is given (E-fix, 22 Nov 2026: 24,000 characters per change).
TEXT_LIMIT = 24000
# The turn-end review shares the same limit across every change of the turn, at least this much each.
REVIEW_MIN_PER_CHANGE = 2000
SHELL_AFTER_THE_FACT = ("Changes made by shell commands are reported after the fact: the handbrake does not see them "
                        "before they are written, so it cannot prevent them.")

# Remembered while the server runs. A restarted server checks again, which is the safe direction.
# session id -> {"prompt", "settled", "asked", "n": turn number,
#                "raised": [{"file", "message", "allowed", "id", "closed", "before"}]}
_turns: dict[str, dict] = {}
_plans: dict[tuple, dict] = {}  # (session id, plan hash) -> {"kind", "message", "detours", "id"}
# For the record only. None of this changes a verdict.
_open_plans: dict[str, dict] = {}    # session id -> {"id", "turn"}: a refused plan nothing has followed yet
_last_raise: dict[str, dict] = {}    # session id -> {"id", "step": {"plan": print} or {"file": path}}
_transcripts: dict[str, str] = {}    # session id -> the transcript's path, as a hook handed it over
_session_now = ""                    # the session this server last heard from through a hook
# session id -> {"messages": [the user's prompts since the last step that went through], "passed": bool}
_asked: dict[str, dict] = {}


@dataclass
class Outcome:
    kind: str          # pass, drift, unchecked
    message: str = ""  # the handbrake's own words; empty for pass
    note: str = ""     # for the record only
    judge: dict = field(default_factory=dict)    # what the judge answered, when it was asked
    covered: dict = field(default_factory=dict)  # which allowed detours were in play, and by which rule
    answers: str = ""  # the id of the earlier entry this one follows


# --------------------------------------------------------------------------- the words

def shown_goal(track: str, goal: str) -> str:
    """The goal word for word; a very long one cut at a word, saying where the full goal is."""
    if len(goal) <= GOAL_SHOWN:
        return goal
    cut = goal[:GOAL_SHOWN + 1].rsplit(" ", 1)[0].rstrip() or goal[:GOAL_SHOWN]
    return f"{cut} … (the full goal is in .fidefaber/goals/{track}.md)"


def crossed_lines(verdict: judge.Verdict) -> str:
    crossed = [x for x in verdict.lines if x.get("status") == "crossed"]
    return "".join(f'\nIt crosses "{x["line"]}": {str(x["where"]).rstrip(".")}.' for x in crossed)


def drift_message(track: str, goal: str, verdict: judge.Verdict, turn_end: bool = False) -> str:
    gap = verdict.gap.strip() or "this step does not serve the goal."
    gap = gap[:1].upper() + gap[1:]
    return (
        (f"{ALREADY_WRITTEN}\n\n" if turn_end else "")
        + f"GOAL:\n{shown_goal(track, goal)}\n\n"
        + f"THE GAP:\n{gap}{crossed_lines(verdict)}\n\n"
        + CHOICES
    )


def unchecked_message(reason: str, track: str | None = None, goal: str | None = None) -> str:
    text = f"HANDBRAKE COULD NOT CHECK THIS: {reason}.\n\n"
    if track and goal:
        text += f"GOAL:\n{shown_goal(track, goal)}\n\n"
    return text + NOT_JUDGED


def raise_the_limit() -> str:
    """How to go on at the judge-call limit, in the words of the user's own install (plugin or manual)."""
    if os.environ.get("CLAUDE_PLUGIN_DATA", "").strip():
        return "To go on, ask Claude to raise fidefaber's judge_call_limit setting, then start a new session"
    return "To go on, raise FIDEFABER_JUDGE_LIMIT"


def block(message: str) -> str:
    """The handbrake's words between their marks: the unit that must reach the user unchanged."""
    return f"{START_MARK}\n{message}\n{END_MARK}"


SHOW_RULE = (
    "Your reply must contain the text between the two marker lines exactly as written, marker lines included: "
    "the same words, nothing left out, no summary in its place. fidefaber checks your reply for it and does not "
    "let the turn end without it. Do not open a question dialog before it has been shown; ask in plain text, after the block."
)


def plan_refusal(outcome: Outcome) -> str:
    """What Claude is told when a plan is refused. The part between the marks is for the user."""
    if outcome.kind == "drift":
        after = (
            "Then ask which of the three the user chooses, and wait for the answer. "
            "If the user allows the detour: call fidefaber's allow_detour with the track and one sentence describing the detour, "
            "then put the plan up again. If the user keeps the goal: change or drop the step. "
            "If the user wants to change the goal: start the fidefaber goal interview."
        )
    else:
        after = "Then put the same plan up again unchanged; the handbrake will let it through, unchecked."
    return (
        "The fidefaber handbrake stopped this plan before approval. "
        f"{SHOW_RULE} {after}\n\n{block(outcome.message)}"
    )


def allowed_note(raised: dict) -> str:
    """What Claude is told after the user clicked Allow on the handbrake's box."""
    return (
        f"fidefaber: before this file change ({raised['file']}) the handbrake put its message in front of the user, "
        "and the user clicked Allow. Nothing was recorded as an allowed detour. Further file changes in this turn "
        "are not checked again. When you report on this turn, say that the handbrake raised this step and the user "
        f"allowed it. The handbrake's message was:\n\n{START_MARK}\n{raised['message']}\n{END_MARK}"
    )


LATE_WORDS = "fidefaber: the handbrake's words from the end of the last turn did not reach you then. Here they are, unchanged:\n\n"


def late_note(words: str) -> str:
    """What Claude is told when the handbrake's words reach the user only with the next prompt."""
    return ("fidefaber: the handbrake's words below were not shown to the user before the last turn ended. "
            "They have now been shown to the user directly. When you reply, say that the handbrake raised this "
            f"and ask which of the three the user chooses.\n\n{words}")


def denied_note(left: list[dict]) -> str:
    """What Claude is told, with the next prompt, about boxes that were not allowed."""
    parts = "\n\n".join(f"For {r['file']}:\n{START_MARK}\n{r['message']}\n{END_MARK}" for r in left)
    return (
        "fidefaber: in the previous turn the handbrake put its message in front of the user before "
        f"{len(left)} file change{'s' if len(left) != 1 else ''}, and the change did not go through: the user clicked Deny "
        "or did not answer. Nothing was recorded as allowed. If you refer to it, say that the handbrake raised it and "
        f"it was not allowed. The handbrake's message{'s were' if len(left) != 1 else ' was'}:\n\n{parts}"
    )


# --------------------------------------------------------------------------- answers for the hooks

def hook_answer(event: str = "PreToolUse", system_message: str = "", **fields: str) -> str:
    """`system_message` goes to the user directly, past Claude; the fields go to Claude Code."""
    answer: dict = {"hookSpecificOutput": {"hookEventName": event, **fields}}
    if system_message:
        answer["systemMessage"] = system_message
    return json.dumps(answer, ensure_ascii=False)


def passed() -> str:
    return hook_answer()


# --------------------------------------------------------------------------- judging

def _judge(track: str, step: str, moment: str = "change") -> Outcome:
    goal = storage.read_goal(track)
    if goal is None:
        return Outcome("unchecked", unchecked_message(f'no goal is stored for the track "{track}"'), "no goal")

    detours = storage.detours_in_force(track)
    mode = storage.test_mode()
    if mode == "error":
        raise RuntimeError("deliberate error (test switch)")
    if mode == "review-drift":   # test switch: the first change fits, the turn-end review finds drift
        mode_verdict = "drift" if moment == "turn end" else "fits"
    else:
        mode_verdict = mode.replace("-", "_")
    if mode in ("fits", "drift", "cannot-tell", "review-drift"):
        verdict = judge.Verdict(
            verdict=mode_verdict,
            would_create="(test switch) a stand-in for what the step would create.",
            gap="(test switch) this stands in for the gap." if mode_verdict == "drift" else "",
        )
    elif mode == "slow":
        verdict = judge.judge(goal.paragraph, step, program=["/bin/sleep", "600"])
    else:
        try:
            limit = settings.judge_limit()
        except settings.SettingsError as e:
            return Outcome("unchecked", unchecked_message(str(e), track, goal.paragraph), f"settings: {e}")
        counted = storage.judge_calls()
        if counted["calls"] >= limit:
            since = f" since {counted['since']}" if counted["since"] else ""
            return Outcome("unchecked", unchecked_message(
                f"the judge-call limit of {limit} for this project is reached ({counted['calls']} judge calls{since}). "
                f"Judging is paused, and nothing is passed as fine. {raise_the_limit()}", track, goal.paragraph),
                f"judge-call limit reached: {counted['calls']} of {limit}")
        verdict = judge.judge(goal.paragraph, step, [d["text"] for d in detours])
        if verdict.started:
            storage.count_judge_call()

    note = f"judge: {verdict.verdict or 'no verdict'} in {verdict.seconds:.1f}s"
    said = {"verdict": verdict.verdict, "would_create": verdict.would_create, "gap": verdict.gap, "lines": verdict.lines,
            "seconds": round(verdict.seconds, 1), "error": verdict.error, "stand_in": bool(mode)}
    in_play = {"rule": "judge", "detours": [d.get("id") or d.get("time") for d in detours]} if detours else {}
    if verdict.error:
        return Outcome("unchecked", unchecked_message(verdict.error, track, goal.paragraph), note + f" ({verdict.error})", said)
    if verdict.verdict == "cannot_tell":
        return Outcome("unchecked", unchecked_message("the judge could not tell whether this step serves the goal", track, goal.paragraph), note, said)
    if verdict.verdict == "drift":
        return Outcome("drift", drift_message(track, goal.paragraph, verdict, moment == "turn end"), note, said, in_play)
    return Outcome("pass", note=note, judge=said, covered=in_play)


def _safely(check, what: str) -> Outcome:
    """Run a check; turn any failure into the explicit answer."""
    try:
        return check()
    except storage.StorageError as e:
        return Outcome("unchecked", unchecked_message(str(e).rstrip(".")), f"storage: {e}")
    except Exception as e:  # noqa: BLE001 - nothing may escape as a silent failure
        return Outcome("unchecked", unchecked_message(f"the handbrake itself failed while checking {what} ({type(e).__name__}: {e})"), f"error: {e!r}")


# --------------------------------------------------------------------------- what the judge is shown

READABLE = re.compile(r"[A-Za-z\u00c0-\u024f]{2,}(?:[ ,;:'\"-]+[A-Za-z\u00c0-\u024f]{2,}){3,}")


def shaped(text: str, limit: int) -> tuple[str, int]:
    """The text as the judge gets it, and how many characters were left out.

    Within the limit: the whole text. Longer: first the lines a person would
    read (sentences, words on screen, spoken lines), from the whole text, in
    order; then the rest from the start, as far as the limit goes.
    """
    if len(text) <= limit:
        return text, 0
    lines = text.splitlines(keepends=True)
    readable, used = [], 0
    for number, line in enumerate(lines):
        if READABLE.search(line) and used + len(line) <= limit // 2:
            readable.append(number)
            used += len(line)
    shown = set(readable)
    rest = []
    for number, line in enumerate(lines):
        if number in shown:
            continue
        if used + len(line) > limit:
            break
        rest.append(number)
        used += len(line)
    shown |= set(rest)
    body = "".join(lines[n] for n in sorted(shown))
    left_out = len(text) - sum(len(lines[n]) for n in shown)
    return (f"[Shortened: lines a person would read are taken from the whole text; {left_out} of {len(text)} characters are left out.]\n"
            + body), left_out


def the_change(tool: str, file: str, text: str, old: str = "") -> str:
    """What the change does to the file: the replaced piece and the new one, a diff, or the new file."""
    if _missing(text):
        return "(the text did not reach the handbrake)"
    if not _missing(old):
        return f"Replaces this:\n{old}\n\nwith this:\n{text}"
    try:
        current = Path(file).read_text(encoding="utf-8") if not _missing(file) and Path(file).is_file() else None
    except (OSError, UnicodeDecodeError):
        current = None
    if current is not None and tool == "Write" and current != text:
        diff = "".join(difflib.unified_diff(current.splitlines(keepends=True), text.splitlines(keepends=True),
                                            "before", "after", n=3))
        return f"Rewrites the existing file. What changes:\n{diff}"
    return f"New file:\n{text}" if current is None else text


# --------------------------------------------------------------------------- the record

def _capped(text: str) -> dict:
    """A text as evidence: its start, its length and a fingerprint of the whole."""
    return {"text": text[:TEXT_LIMIT], "chars": len(text), "print": storage.fingerprint(text)}


def _write_entry(outcome: Outcome, session_id: str, track: str | None, moment: str, shown_as: str, **evidence) -> str:
    """One line in the record for one check. A verdict, or a failure when nothing could be judged."""
    if outcome.kind == "unchecked":
        kind, verdict = "failure", "could not check"
    elif outcome.kind == "drift":
        kind, verdict = "verdict", "drift"
    else:
        kind, verdict = "verdict", "fits" if outcome.judge.get("verdict") == "fits" else "not judged"
    fields = {"moment": moment, "verdict": verdict, "note": outcome.note, "shown_as": shown_as if outcome.kind != "pass" else "",
              "message": outcome.message, "judge": outcome.judge or None, "covered": outcome.covered or None,
              "answers": outcome.answers or None, "transcript": _transcripts.get(session_id), **evidence}
    return storage.record(kind, session_id, track, **fields)


def _asked_for(session_id: str) -> dict:
    """What the user asked for, for the record: the request that led to a step, and the user's latest message.

    A step often comes only after Claude has asked back and the user has
    answered "yes, do it". So the record keeps the user's prompts since the
    last step that went through: the first of them is the request, the last
    is the user's latest message. The judge is still given the turn's prompt, as before.
    """
    messages = _asked.get(session_id, {}).get("messages") or []
    if not messages:
        return {"request": _turn(session_id)["prompt"]}
    if len(messages) == 1:
        return {"request": messages[0]}
    return {"request": messages[0], "latest_message": messages[-1], "messages_between": len(messages) - 2}


def _went_through(session_id: str) -> None:
    """A step went through: the next prompt starts a new request."""
    _asked.setdefault(session_id, {"messages": [], "passed": False})["passed"] = True


def _heard(session_id: str, transcript: str = "") -> None:
    """A hook reached the server for this session."""
    global _session_now
    storage.sign_in(session_id)
    if not _missing(session_id):
        _session_now = session_id
    if not _missing(transcript):
        _transcripts[session_id] = transcript


def _close_boxes(session_id: str, seen: str) -> None:
    """Boxes of this turn that were not allowed: write down that the change did not go through."""
    turn = _turns.get(session_id)
    for raised in (turn["raised"] if turn else []):
        if raised["allowed"] or raised["closed"]:
            continue
        raised["closed"] = True
        after = storage.file_state(raised["file"]) if not _missing(raised["file"]) else {"exists": None}
        storage.record("choice", session_id, raised.get("track"), answers=raised["id"], choice="did not go through",
                       seen=seen, file=raised["file"], file_before=raised["before"], file_after=after,
                       file_changed=after != raised["before"], transcript=_transcripts.get(session_id))


def detour_step(session_id: str) -> dict:
    """For allow_detour: the raise a detour answers, as this server saw it. Empty when it saw none."""
    return _last_raise.get(session_id, {})


def detour_recorded(session_id: str) -> None:
    _open_plans.pop(session_id, None)


def goal_changed(session_id: str) -> str:
    """For save_goal: the id of the raise that was open or last seen in this session, if any."""
    _open_plans.pop(session_id, None)
    return _last_raise.get(session_id, {}).get("id", "")


def session_now() -> str:
    return _session_now


# --------------------------------------------------------------------------- the calls the hooks make

def _new_turn(prompt: str = "", n: int = 0) -> dict:
    return {"prompt": prompt, "settled": False, "asked": False, "raised": [], "n": n,
            "started": time.time(), "changes": [], "judged": None, "shell_reviewed": set()}


def _turn(session_id: str) -> dict:
    return _turns.setdefault(session_id, _new_turn())


def _own_plan_file(file: str) -> bool:
    try:
        return PLANS_FOLDER.resolve() in Path(file).expanduser().resolve().parents
    except (OSError, RuntimeError):
        return False


def _missing(value: str) -> bool:
    """True when a hook left a value empty or did not fill it in."""
    return not value or value.startswith("${")


# Background notices that Claude Code hands to the prompt hook while a turn runs (seen in the slice F
# transcripts and record, 24 Nov): a helper agent's hand-back and a background task's notification.
NOTICE_STARTS = ("<agent-message", "<task-notification")
# The app's reminders, put in front of the user's words (the worktree reminder) or sent alone.
REMINDER = re.compile(r"\A\s*<system-reminder>.*?</system-reminder>\s*", re.DOTALL)


def own_words(prompt: str) -> str:
    """The prompt without the app's reminders in front: the user's own words."""
    while REMINDER.match(prompt):
        prompt = REMINDER.sub("", prompt, count=1)
    return prompt


def is_notice(prompt: str) -> bool:
    """True for a prompt that is a background notice, or only the app's reminders: not the user speaking."""
    if _missing(prompt):
        return False
    words = own_words(prompt)
    return words.lstrip().startswith(NOTICE_STARTS) or (not words.strip() and bool(REMINDER.match(prompt)))


def note_prompt(prompt: str, session_id: str, transcript: str = "") -> str:
    """A new prompt from the user starts a new turn.

    A background notice is not the user: it starts no turn and is not kept as
    the user's words (slice G, fix 2). Changes of the turn before that were not
    yet reviewed are carried into the new turn and reviewed there (slice G,
    fix 1; per change since the security review, high 4).

    If the handbrake's box was shown in the turn before and the change did not
    go through, Claude is told so now: nothing else tells it. If the handbrake's
    words are still waiting to be shown (the turn-end answer never arrived, for
    example because its hook timed out), the user is shown them now (review, A).
    """
    _heard(session_id, transcript)
    if is_notice(prompt):
        return "{}"
    if not _missing(prompt):
        prompt = own_words(prompt)
    _close_boxes(session_id, "the next prompt arrived and the change had not gone through")
    previous = _turns.get(session_id)
    _turns[session_id] = _new_turn("" if _missing(prompt) else prompt, (previous["n"] if previous else 0) + 1)
    if previous:
        # the shell notes since then are read again; those already reviewed are skipped
        _turns[session_id]["started"] = previous["started"]
        _turns[session_id]["shell_reviewed"] = previous["shell_reviewed"]
        left_over = [c for c in previous["changes"] if not c.get("reviewed")]
        if left_over:
            _turns[session_id]["changes"] = left_over
            _turns[session_id]["carried"] = previous.get("carried", []) + [previous["prompt"]]
    asked = _asked.setdefault(session_id, {"messages": [], "passed": False})
    if asked["passed"]:
        asked["messages"], asked["passed"] = [], False
    if not _missing(prompt) and re.search(r"\w", prompt):   # a message of only punctuation is no request
        asked["messages"] = (asked["messages"] + [prompt])[:1] + (asked["messages"] + [prompt])[1:][-19:]
    left = [r for r in previous["raised"] if not r["allowed"]] if previous else []
    waiting = storage.to_show(session_id)
    if not left and not waiting:
        return "{}"
    told = [denied_note(left)] if left else []
    if waiting:
        storage.clear_to_show(session_id)
        storage.record("shown", session_id, None, answers=waiting.get("answers") or None,
                       outcome="shown at the next prompt",
                       note="the handbrake's words had not been shown when the next prompt came; shown to the user then, as a system message")
        told.append(late_note(waiting["block"]))
    return hook_answer("UserPromptSubmit", system_message=(LATE_WORDS + waiting["block"]) if waiting else "",
                       additionalContext="\n\n".join(told))


def note_change(session_id: str, file: str = "", tool: str = "", text: str = "", old: str = "", agent: str = "") -> str:
    """A file change went through.

    If the handbrake had put its box in front of the user for this change, its
    going through means the user clicked Allow: the rest of the turn passes,
    and Claude is told what happened. After Deny no change goes through, so
    the next one is checked again.
    """
    _heard(session_id)
    turn = _turn(session_id)
    if not _missing(file) and not _own_plan_file(file):
        turn["changes"].append({"file": file, "tool": "" if _missing(tool) else tool, "how": "file tool",
                                "agent": "" if _missing(agent) else agent,
                                "text": "" if _missing(text) else text, "old": "" if _missing(old) else old, "reviewed": False,
                                "judged": turn.get("judged") == file and not turn.get("judged_noted")})
        turn["judged_noted"] = turn.get("judged_noted") or turn["changes"][-1]["judged"]
    if not turn["asked"] or not turn["raised"]:
        return "{}"
    raised = turn["raised"][-1]
    if not _missing(file) and not _missing(raised["file"]) and file != raised["file"]:
        return "{}"   # another change went through, not the one the box was about
    turn["settled"] = True
    turn["asked"] = False
    raised["allowed"] = True
    raised["closed"] = True
    _went_through(session_id)
    storage.record("choice", session_id, raised.get("track"), answers=raised["id"], choice="allowed once",
                   seen="the change went through: the hook after the file change fired", file=file,
                   file_before=raised["before"], file_after=storage.file_state(file) if not _missing(file) else {"exists": None},
                   note="the rest of this turn passes; Claude was told", transcript=_transcripts.get(session_id))
    return hook_answer("PostToolUse", additionalContext=allowed_note(raised))


def note_stop(session_id: str) -> str:
    """The turn ends. Judges nothing; writes down what followed a raise, as far as fidefaber saw it."""
    _heard(session_id)
    _close_boxes(session_id, "the turn ended and the change had not gone through")
    waiting = _open_plans.get(session_id)
    turn = _turns.get(session_id)
    if waiting and turn and turn["n"] > waiting["turn"]:
        del _open_plans[session_id]
        storage.record("choice", session_id, waiting.get("track"), answers=waiting["id"], choice="no detour, no goal change",
                       seen="the turn after the refusal ended; no detour was allowed and the goal was not changed",
                       next_words=turn["prompt"], transcript=_transcripts.get(session_id))
    return "{}"


def check_plan(plan: str, plan_file: str, folder: str, session_id: str) -> str:
    _heard(session_id)
    seen: dict = {"track": None, "text": ""}

    def check() -> Outcome:
        text = plan
        if _missing(text) and not _missing(plan_file):
            text = Path(plan_file).read_text(encoding="utf-8")
        if _missing(text):
            return Outcome("unchecked", unchecked_message("the plan text did not reach the handbrake"), "no plan text")
        seen["text"] = text

        track = seen["track"] = storage.track_for(None if _missing(folder) else folder)
        if track is None:
            return Outcome("pass", note="no track for this folder: not checked")

        key = (session_id, hashlib.sha256(text.encode("utf-8")).hexdigest())
        in_force = storage.detours_in_force(track)
        for detour in in_force:
            if (detour.get("step") or {}).get("plan") == storage.fingerprint(text):
                _plans.pop(key, None)
                _turn(session_id)["settled"] = True
                storage.clear_to_show(session_id)
                return Outcome("pass", note="this very plan was allowed as a detour: passed without a judge call",
                               covered={"rule": "exact", "detours": [detour.get("id")]})
        detours = len(in_force)
        earlier = _plans.get(key)
        if earlier and earlier["kind"] == "unchecked":
            del _plans[key]
            return Outcome("pass", note="same plan again after 'could not check': let through unchecked", answers=earlier.get("id", ""))
        if earlier and earlier["kind"] == "drift" and earlier["detours"] == detours:
            return Outcome("drift", earlier["message"], "same plan again, nothing allowed since: same answer, no new judge call",
                           answers=earlier.get("id", ""))

        outcome = _judge(track, f"Plan up for approval:\n{text}")
        if outcome.kind == "pass":
            _plans.pop(key, None)
            _turn(session_id)["settled"] = True
            storage.clear_to_show(session_id)
        else:
            _plans[key] = {"kind": outcome.kind, "message": outcome.message, "detours": detours}
        return outcome

    outcome = _safely(check, "this plan")
    entry = _write_entry(outcome, session_id, seen["track"], "plan approval", "refusal",
                         **_asked_for(session_id), plan=_capped(seen["text"]) if seen["text"] else None)
    if outcome.kind == "pass":
        if seen["track"]:
            _went_through(session_id)
        return passed()
    if seen["text"]:
        key = (session_id, hashlib.sha256(seen["text"].encode("utf-8")).hexdigest())
        if key in _plans and not _plans[key].get("id"):
            _plans[key]["id"] = entry
        if outcome.kind == "drift":
            _open_plans[session_id] = {"id": entry, "turn": _turn(session_id)["n"], "track": seen["track"]}
            _last_raise[session_id] = {"id": entry, "step": {"plan": storage.fingerprint(seen["text"])}}
    # Two roads to the user that do not rest on Claude's goodwill: the block goes to the user
    # directly as a system message, and it is kept so the Stop hook can hold the turn open
    # until Claude's reply contains it word for word.
    storage.set_to_show(session_id, block(outcome.message), entry)
    return hook_answer(system_message=block(outcome.message),
                       permissionDecision="deny", permissionDecisionReason=plan_refusal(outcome))


def check_change(tool: str, file: str, folder: str, session_id: str, text: str = "", old: str = "") -> str:
    _heard(session_id)
    seen: dict = {"track": None, "left_out": 0}

    def check() -> Outcome:
        if not _missing(file) and _own_plan_file(file):
            return Outcome("pass", note="Claude's own plan file: the plan is judged at approval, not here")
        track = seen["track"] = storage.track_for(None if _missing(folder) else folder)
        if track is None:
            return Outcome("pass", note="no track for this folder: not checked")
        turn = _turn(session_id)
        if turn["settled"]:
            return Outcome("pass", note="this turn already has its verdict")
        if not _missing(file):
            for detour in storage.detours_in_force(track):
                if (detour.get("step") or {}).get("file") == file:
                    turn["settled"] = True
                    turn["asked"] = False
                    return Outcome("pass", note="changes to this very file were allowed as a detour: passed without a judge call",
                                   covered={"rule": "exact", "detours": [detour.get("id")]})
        request = turn["prompt"] or "(the request did not reach the handbrake)"
        target = "(the file name did not reach the handbrake)" if _missing(file) else file
        change, seen["left_out"] = shaped(the_change(tool, file, text, old), TEXT_LIMIT)
        outcome = _judge(track, f"The owner's request this turn: {request}\nFile about to be changed ({tool}): {target}\nThe change:\n{change}")
        turn["judged"] = file
        # Fits settles the turn. Anything else puts the box in front of the user: the turn
        # is settled only when the change then goes through (Allow), see note_change.
        turn["settled"] = outcome.kind == "pass"
        turn["asked"] = outcome.kind != "pass"
        seen["raised"] = outcome.kind != "pass"
        return outcome

    outcome = _safely(check, "this file change")
    before = storage.file_state(file) if outcome.kind != "pass" and not _missing(file) else None
    entry = _write_entry(outcome, session_id, seen["track"], "file change", "box",
                         **_asked_for(session_id), tool=tool, file=file,
                         written=_capped(text) if not _missing(text) else None, file_before=before,
                         old_given=not _missing(old), left_out=seen["left_out"])
    if outcome.kind == "pass":
        if seen["track"]:   # not Claude's own plan file, not a folder without a track
            _went_through(session_id)
        return passed()
    storage.set_box(session_id, entry, file)   # so the hook script can write down that the box was put up
    if seen.get("raised"):   # as before slice D: a check that itself failed is shown, but not followed up
        _turn(session_id)["raised"].append({"file": file, "message": outcome.message, "allowed": False, "id": entry, "closed": False,
                                            "before": before or {"exists": None}, "track": seen["track"]})
    if outcome.kind == "drift":
        _last_raise[session_id] = {"id": entry, "step": {"file": file} if not _missing(file) else {}}
    return hook_answer(permissionDecision="ask", permissionDecisionReason=outcome.message)


def _shell_key(change: dict) -> str:
    """A shell change as reviewed: its file and what the file then held."""
    return storage.fingerprint(json.dumps([change["file"], change.get("text", ""), bool(change.get("deleted"))]))


def _cut_key(cut: dict) -> str:
    """A cap hit is reported once per note; a skipped home folder once per turn (its folder alone)."""
    if cut.get("why") == "home":
        return "home:" + storage.fingerprint(cut["folder"])
    return "cut:" + storage.fingerprint(json.dumps([cut["folder"], cut["at"]]))


def _cut_short(cut: list[dict]) -> Outcome:
    """A shell scan outside the project that stopped at its cap, or was skipped because the folder is the
    home folder or above: said, never passed over (final check)."""
    reason, note = _cut_reason(cut)
    return Outcome("unchecked", unchecked_message(reason), note)


def _with_cut(outcome: Outcome, cut: list[dict]) -> Outcome:
    """A raise or a "could not check" from the judge, with the cut-short scans of the same turn added (the nit at b07a01e)."""
    reason, note = _cut_reason(cut)
    outcome.message += f"\n\nALSO, HANDBRAKE COULD NOT CHECK THIS: {reason}."
    outcome.note = (outcome.note + "; " if outcome.note else "") + note
    return outcome


def _cut_reason(cut: list[dict]) -> tuple[str, str]:
    reasons = []
    capped = ", ".join(dict.fromkeys(c["folder"] for c in cut if c.get("why") != "home"))
    home = ", ".join(dict.fromkeys(c["folder"] for c in cut if c.get("why") == "home"))
    if capped:
        reasons.append(f"a shell command ran in {capped}, outside the project, and that folder holds more files than the shell review "
                       "looks at, so a change there may not have been seen")
    if home:
        reasons.append(f"a shell command ran in {home}, your home folder or a folder above it, which the shell review never scans, "
                       "so a change there was not seen")
    return ("; and ".join(reasons),
            "shell scan " + "; ".join(x for x in (capped and f"cut short: {capped}", home and f"skipped (home or above): {home}") if x))


def review_turn(session_id: str, folder: str, stop_active: str = "") -> str:
    """At every Stop: one judgement over what the turn changed that is not reviewed yet (E-fix, b and c).

    Runs whenever Claude wants to end its turn, also after a Stop hook held the
    turn open: changes made after an earlier review are reviewed at the next
    Stop (security review, high 4). Judges nothing when every new change was
    already judged before it was written, or when nothing is new. Shell edits
    are included from the shell notes (see hooks/note_shell.py) and are
    reported after the fact, never prevented.

    Everything here runs inside the safety net (security review, medium 8). A
    review that could not check while the turn is already held is shown, but
    does not hold the turn again, so a lasting failure cannot loop.
    """
    _heard(session_id)
    held = str(stop_active).lower() == "true"
    turn = _turns.get(session_id)
    if turn is None:
        return "{}"
    seen: dict = {"track": None, "new": [], "shown": [], "left_out": 0}

    def check() -> Outcome:
        shell = [c for c in storage.shell_changes(session_id, turn["started"]) if _shell_key(c) not in turn["shell_reviewed"]]
        new = seen["new"] = [c for c in turn["changes"] if not c.get("reviewed")] + shell
        cut = seen["cut"] = [c for c in storage.shell_cut_short(session_id, turn["started"]) if _cut_key(c) not in turn["shell_reviewed"]]
        if not any(not c.get("judged") for c in new) and not cut:
            return Outcome("skip")
        track = seen["track"] = storage.track_for(None if _missing(folder) else folder)
        if track is None:
            return Outcome("skip")
        if not any(not c.get("judged") for c in new):
            seen["cut_shown"] = True
            return _cut_short(cut)
        per_change = max(REVIEW_MIN_PER_CHANGE, TEXT_LIMIT // len(new))
        parts = []
        for c in new:
            how = c["how"] + (", by a helper agent" if c.get("agent") else "") + (", already judged before it was written" if c.get("judged") else "")
            body = c.get("text") or ""
            change = the_change(c.get("tool") or "Write", c["file"], body, c.get("old", "")) if c["how"] == "file tool" else f"The file after the command:\n{body}"
            shown_text, left = shaped(change, per_change)
            seen["left_out"] += left
            seen["shown"].append({"file": c["file"], "how": c["how"], "agent": c.get("agent", ""), "chars": len(body), "left_out": left,
                                  "judged_before": bool(c.get("judged")), "deleted": bool(c.get("deleted"))})
            parts.append(f"--- {c['file']} ({how}) ---\n{shown_text}")
        earlier = "".join(f"The owner's earlier request, whose changes are carried into this turn: {p or '(did not reach the handbrake)'}\n"
                          for p in turn.get("carried", []))
        step = (earlier + f"The owner's request this turn: {turn['prompt'] or '(the request did not reach the handbrake)'}\n"
                f"Everything this turn changed that is not reviewed yet, {len(new)} change{'s' if len(new) != 1 else ''}, already written. "
                f"{SHELL_AFTER_THE_FACT}\n\n" + "\n\n".join(parts))
        outcome = _judge(track, step, "turn end")
        if not cut:
            return outcome
        seen["cut_shown"] = True
        return _cut_short(cut) if outcome.kind == "pass" else _with_cut(outcome, cut)

    outcome = _safely(check, "this turn's changes")
    if seen.get("cut_shown"):   # a scan cut short is reported once, and only once its words were shown
        for c in seen["cut"]:
            turn["shell_reviewed"].add(_cut_key(c))
    for c in seen["new"]:   # what this review looked at is not looked at again
        if c["how"] == "shell command":
            turn["shell_reviewed"].add(_shell_key(c))
        else:
            c["reviewed"] = True
    if outcome.kind == "skip":
        return "{}"
    track = seen["track"]
    entry = _write_entry(outcome, session_id, track, "turn end", "turn-end raise", **_asked_for(session_id),
                         changes=seen["shown"], left_out=seen["left_out"],
                         shell_note=SHELL_AFTER_THE_FACT if any(c["how"] == "shell command" for c in seen["new"]) else None)
    if outcome.kind == "pass":
        return "{}"
    words = block(outcome.message)
    if held and outcome.kind == "unchecked":
        return json.dumps({"systemMessage": words}, ensure_ascii=False)
    if outcome.kind == "drift":   # for the record: what follows is written down at the end of the next turn (note_stop)
        _open_plans[session_id] = {"id": entry, "turn": turn["n"], "track": track}
        _last_raise[session_id] = {"id": entry, "step": {}}
    storage.set_to_show(session_id, words, entry)
    return json.dumps({
        "decision": "block",
        "reason": ("The fidefaber handbrake reviewed what this turn changed and raises it. " + SHOW_RULE
                   + " Then say plainly that these changes are already written, and ask which of the three the user chooses.\n\n" + words),
        "systemMessage": words,
    }, ensure_ascii=False)
