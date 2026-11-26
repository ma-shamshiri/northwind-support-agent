"""Code-written text in words, for reading aloud (milestone E, ADR 0009).

A read-back must be unambiguous when heard once: "$5.00" spoken by a text-to-speech
model can come out as "five point oh oh", and "November 10" as "November ten". The
action summaries (actions.py, timefmt.py) are therefore converted here, by code, into
"five dollars" and "November tenth". Only the formats those modules write are
converted; anything else is left as it is.
"""

import re

_ONES = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_TENS = ["_", "_", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_ORDINAL_ENDINGS = {
    "one": "first",
    "two": "second",
    "three": "third",
    "five": "fifth",
    "eight": "eighth",
    "nine": "ninth",
    "twelve": "twelfth",
}
_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"


def number(n: int) -> str:
    """0 to 9,999 in words: 'forty-five', 'one hundred and five', 'two thousand'."""
    if not 0 <= n < 10_000:
        raise ValueError("outside the range spoken summaries use")
    if n < 20:
        return _ONES[n]
    if n < 100:
        tens, ones = divmod(n, 10)
        return _TENS[tens] + (f"-{_ONES[ones]}" if ones else "")
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        return f"{_ONES[hundreds]} hundred" + (f" and {number(rest)}" if rest else "")
    thousands, rest = divmod(n, 1000)
    tail = "" if not rest else (f" and {number(rest)}" if rest < 100 else f" {number(rest)}")
    return f"{_ONES[thousands]} thousand{tail}"


def ordinal(n: int) -> str:
    """'first', 'tenth', 'twenty-third', 'thirty-first'."""
    words = number(n)
    head, _, last = words.rpartition("-")
    if last in _ORDINAL_ENDINGS:
        last = _ORDINAL_ENDINGS[last]
    elif last.endswith("y"):
        last = last[:-1] + "ieth"
    else:
        last += "th"
    return f"{head}-{last}" if head else last


def year(n: int) -> str:
    """'twenty twenty-six'; 'two thousand and five' for 2000 to 2009."""
    if 2000 <= n < 2010:
        return number(n)
    century, rest = divmod(n, 100)
    return f"{number(century)} {number(rest) if rest >= 10 else 'oh ' + number(rest)}"


def money(dollars: int, cents: int) -> str:
    unit = "dollar" if dollars == 1 else "dollars"
    spoken = f"{number(dollars)} {unit}"
    if cents:
        spoken += f" and {number(cents)} {'cent' if cents == 1 else 'cents'}"
    return spoken


def _money(match: re.Match[str]) -> str:
    return money(int(match.group(1).replace(",", "")), int(match.group(2) or 0))


def _clock(match: re.Match[str]) -> str:
    hour, minutes, suffix = int(match.group(1)), match.group(2), match.group(3)
    spoken = number(hour)
    if minutes and int(minutes):
        m = int(minutes)
        spoken += f" oh {number(m)}" if m < 10 else f" {number(m)}"
    return f"{spoken} {suffix}"


def say(text: str) -> str:
    """The text with amounts, dates and times in words."""
    text = re.sub(r"\$(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{2}))?", _money, text)
    text = re.sub(
        rf"\b({_MONTHS}) (\d{{1,2}}), (\d{{4}})\b",
        lambda m: f"{m.group(1)} {ordinal(int(m.group(2)))}, {year(int(m.group(3)))}",
        text,
    )
    text = re.sub(
        rf"\b({_MONTHS}) (\d{{1,2}})\b", lambda m: f"{m.group(1)} {ordinal(int(m.group(2)))}", text
    )
    text = re.sub(r"\b(\d{1,2})(?::(\d{2}))? (a\.m\.|p\.m\.)", _clock, text)
    # Brackets and semicolons read as pauses, not as symbols.
    text = text.replace(" (", ", ").replace(")", "").replace(";", ",")
    return text.replace("\u2013", " to ")  # en dash in ranges


QUESTION = "Please say yes to confirm, or no to cancel."
# How much of the question a customer must have heard before their yes counts. People
# answer as soon as they are asked, over "..., or no to cancel": the cluster call of
# 2026-11-26 had every yes refused for that. Everything before this point, every detail
# of the request, must have been heard (decision 44).
ASKED = "Please say yes to confirm"
# Said before a request is read again because its read-back was not heard.
AGAIN = "I want to make sure you heard everything, so here it is again."


def read_back(summaries: list[str]) -> str:
    """What the agent says after proposing: the summary in words, then the question."""
    told = " ".join(f"To confirm: {say(summary).rstrip('.')}." for summary in summaries)
    return f"{told} {QUESTION}"


def read_back_heard(content: str, spoken: str | None, *, interrupted: bool | None) -> bool:
    """Whether the customer heard a read-back well enough for a spoken yes: played to
    the end, or talked over only after "Please say yes to confirm". `spoken` is what
    LiveKit reports as played (it stops where the customer cut in); unreported (None)
    counts as not heard."""
    if spoken is None or interrupted is None:
        return False
    content, spoken = " ".join(content.split()), " ".join(spoken.split())
    if not interrupted:
        return spoken == content
    if not content.endswith(QUESTION):
        return False
    return spoken.startswith(content[: -len(QUESTION)] + ASKED)
