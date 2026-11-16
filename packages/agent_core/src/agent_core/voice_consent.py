"""Whether a spoken answer is a clear yes (milestone E, ADR 0009, decision 44).

On a call, speech recognition turns hesitation into words: "uh, maybe" arrives as text
a model may read as agreement. So a spoken confirmation counts only if the customer's
transcript is, after normalising, one of a few unambiguous phrases. It fails closed:
anything else, including a yes with a condition or an extra request ("yes, but on
Thursday"), is not a yes, and the customer is asked again. Typed confirmations are not
checked here (author's decision, 2026-11-16).
"""

import re

# Plain agreements only. "Sure", "okay" and "fine" are left out on purpose: they are
# also said while still thinking ("okay... let me see").
_YES = frozenset(
    {
        "yes",
        "yeah",
        "yep",
        "yes please",
        "yes go ahead",
        "go ahead",
        "please go ahead",
        "yes please go ahead",
        "confirm",
        "i confirm",
        "yes confirm",
        "yes i confirm",
        "yes do it",
        "please do",
        "yes please do",
    }
)
# Sounds before the answer, not part of it.
_FILLERS = frozenset({"uh", "um", "umm", "er", "erm", "ah", "mm", "hmm", "oh"})
# Courtesy after it.
_THANKS = ("thank you", "thanks")


def normalise(transcript: str) -> str:
    text = transcript.lower().replace("\u2019", "'")  # typographic apostrophe
    text = re.sub(r"[^a-z' ]+", " ", text)
    return " ".join(text.split())


def is_clear_yes(transcript: str) -> bool:
    words = normalise(transcript).split()
    while words and words[0] in _FILLERS:
        words.pop(0)
    phrase = " ".join(words)
    for thanks in _THANKS:
        if phrase.endswith(" " + thanks):
            phrase = phrase.removesuffix(" " + thanks)
    return phrase in _YES
