"""Hiding abusive language in customer messages (D-091, D-092).

Two layers:
  1. A word list (`abuse_words.json`, many languages, native script and Latin letters). Matches become `****` BEFORE the message
     reaches the AI or the database. Creative spellings are caught: look-alike characters ("b!tch", "$h1t"), stars ("f**k"),
     punctuation between letters ("f.u.c.k") and spaced letters ("f u c k"). The chat widget runs the same rules on screen; its copy
     of the list is written by `scripts/sync_abuse_words.py`.
  2. No list covers every language or trick, so the AI is asked to mark an abusive message (`FLAG`, see the prompt). The backend
     then hides the whole message before saving it and counts it like any other (`app/routers/chat.py`).

A visitor who keeps going is paused for a few minutes (`app/limits.py`). Entries are only clearly abusive words, so that innocent
ones ("class", "Scunthorpe", "shiitake", "London") are not hidden.
"""

import json
import re
from pathlib import Path

MASK = "****"
FLAG = "[[ABUSE]]"

WORDS = json.loads((Path(__file__).with_name("abuse_words.json")).read_text(encoding="utf-8"))

# What may stand in for a letter. Every letter but the first may also be a star.
_LOOKALIKES = {"a": "a@4", "b": "b8", "e": "e3", "g": "g9", "i": "i1!|", "l": "l1|", "o": "o0", "s": "s$5", "t": "t7+", "u": "uv"}
_SEPARATORS = "[._*~'`|^\\-\\u200b-\\u200d]{0,2}"
_SCRIPTS = "\\u0400-\\u04ff\\u0600-\\u06ff\\u0900-\\u0d7f"  # Cyrillic, Arabic and the Indian scripts


def _letter(letter: str, *, first: bool) -> str:
    return "[" + _LOOKALIKES.get(letter, letter) + ("" if first else "*") + "]"


def _latin(stem: str, endings: str) -> str:
    letters = [_letter(c, first=i == 0) + "+" for i, c in enumerate(stem)]
    end = f"(?:{endings})?" if endings else ""
    joined = _SEPARATORS.join(letters) + end
    if len(stem) >= 4:  # "f u c k": every letter on its own
        joined += "|" + " ".join(_letter(c, first=i == 0) for i, c in enumerate(stem))
    return joined


_ABUSE = re.compile(
    r"(?<!\w)(?:" + "|".join(_latin(stem, ends) for stem, ends in WORDS["latin"]) + r")(?!\w)"
    # Other scripts: a word may carry grammatical endings, so only its start is checked.
    + f"|(?<![{_SCRIPTS}])(?:" + "|".join(re.escape(word) for word in WORDS["script"]) + ")"
    + "|" + "|".join(WORDS["anywhere"]),
    re.IGNORECASE,
)


# Words that are also people's names are left alone when written as a name ("Randi"); "randi" and "RANDI" are hidden.
# The AI's abuse mark still covers an insult that happens to be capitalised.
_NAMES = frozenset(WORDS["names"])


# A very long run of one character, or of symbols and digits, makes the search above try millions of ways to split it: one
# 2000-character message could hold the only server process for seconds. No word needs a run longer than four.
_LONG_RUN = re.compile(r"(.)\1{4,}|[^\w\s]{5,}|[^a-zA-Z\s\u0080-\uffff]{5,}")


def _shortened(text: str) -> tuple[str, list[int]]:
    """The text with long runs cut to four characters, and where each remaining character was in the original."""
    skip: set[int] = set()
    for run in _LONG_RUN.finditer(text):
        skip.update(range(run.start() + 4, run.end()))
    kept = [i for i in range(len(text)) if i not in skip]
    return "".join(text[i] for i in kept), kept


def mask_abuse(text: str) -> str:
    """The text with every listed abusive word replaced by `****`."""
    view, position = _shortened(text)
    result, done = [], 0
    for found in _ABUSE.finditer(view):
        if found.group() in _NAMES or not found.group():
            continue
        start, end = position[found.start()], position[found.end() - 1] + 1
        result += [text[done:start], MASK]
        done = end
    return "".join(result) + text[done:]
