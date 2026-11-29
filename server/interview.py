"""The goal interview script.

The server cannot ask the user anything itself. It hands this script to
Claude, and Claude asks the questions in the chat.
"""

QUESTIONS = (
    "What are you building, and for whom?",
    "What can that person do when it is finished that they cannot do now?",
    "What is deliberately not part of it?",
    "How will you know it is done?",
)


def script(track: str, current_goal: str | None) -> str:
    questions = "\n".join(f"{n}. {q}" for n, q in enumerate(QUESTIONS, 1))
    if current_goal:
        existing = (
            f"This track already has a stored goal. Show it to the user first, word for word, "
            f"and ask whether they want to replace it:\n\n{current_goal}\n\n"
            "If they do not want to replace it, stop here."
        )
    else:
        existing = "This track has no stored goal yet."

    return f"""FIDEFABER GOAL INTERVIEW for the track "{track}"

{existing}

Your job is to end with one clear paragraph that says what this track is meant to become. Follow these rules exactly.

Ask these four questions in the chat, in this order, word for word, one at a time. Wait for the answer to each before asking the next. Ask nothing else, except one short follow-up when an answer is too vague to write down.

{questions}

Then:

1. Write ONE paragraph from the answers. Use the user's own words wherever you can. Add nothing they did not say. No line breaks, no lists, no headings.
2. Show the paragraph in the chat and ask: "Is this the goal, exactly? Say yes to store it, or tell me what to change."
3. If they ask for changes, change it and show the whole paragraph again. Repeat until they answer with a plain yes.
4. Only after that plain yes, call save_goal with the track "{track}" and the paragraph exactly as last shown: the same words, the same punctuation. Never call save_goal before the yes. Never change the text between the yes and the call.
5. save_goal returns the text it stored. Show that returned text to the user word for word, and say where it was stored.
"""
