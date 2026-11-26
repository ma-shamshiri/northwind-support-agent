"""Read-backs in words, and what counts as a clear spoken yes (milestone E)."""

import pytest

from agent_core import spoken
from agent_core.voice_consent import is_clear_yes


@pytest.mark.parametrize(
    ("n", "words"),
    [
        (0, "zero"),
        (5, "five"),
        (45, "forty-five"),
        (105, "one hundred and five"),
        (2000, "two thousand"),
    ],
)
def test_numbers(n: int, words: str) -> None:
    assert spoken.number(n) == words


@pytest.mark.parametrize(
    ("n", "words"),
    [
        (1, "first"),
        (2, "second"),
        (10, "tenth"),
        (20, "twentieth"),
        (23, "twenty-third"),
        (31, "thirty-first"),
    ],
)
def test_ordinals(n: int, words: str) -> None:
    assert spoken.ordinal(n) == words


def test_summaries_are_read_in_words() -> None:
    credit = (
        "A $5.00 service credit for your October 1 to October 31, 2026 billing period,"
        " shown on your next invoice (reason: service issue; the amount you asked for)"
    )
    assert spoken.say(credit) == (
        "A five dollars service credit for your October first to October thirty-first,"
        " twenty twenty-six billing period, shown on your next invoice, reason: service"
        " issue, the amount you asked for"
    )
    visit = "A technician visit on Tuesday, November 10, 8 a.m. to noon (no signal)"
    assert spoken.say(visit) == (
        "A technician visit on Tuesday, November tenth, eight a.m. to noon, no signal"
    )
    assert spoken.say("$1.00, $45.50 a month, 1:05 p.m.") == (
        "one dollar, forty-five dollars and fifty cents a month, one oh five p.m."
    )


def test_the_read_back_ends_with_the_question() -> None:
    assert spoken.read_back(
        ["Cancel your technician visit on Tuesday, November 10, 8 a.m. to noon"]
    ) == (
        "To confirm: Cancel your technician visit on Tuesday, November tenth, eight a.m. to"
        " noon. Please say yes to confirm, or no to cancel."
    )


@pytest.mark.parametrize(
    "said",
    [
        "Yes.",
        "yes please",
        "Yes, go ahead.",
        "Uh, yes.",
        "Um... yeah",
        "Go ahead, thank you",
        "I confirm.",
    ],
)
def test_clear_yes(said: str) -> None:
    assert is_clear_yes(said)


@pytest.mark.parametrize(
    "said",
    [
        "Uh, maybe.",
        "I think so",
        "Yes, but on Thursday",
        "yes if it is free",
        "not sure",
        "wait",
        "okay",
        "sure",
        "no",
        "yes no",
        "",
        "Can we make it Thursday instead?",
    ],
)
def test_not_a_clear_yes(said: str) -> None:
    assert not is_clear_yes(said)


READ_BACK = "I can book that. " + spoken.read_back(["A technician visit on Saturday, November 28"])


@pytest.mark.parametrize(
    ("heard", "interrupted", "expected"),
    [
        (READ_BACK, False, True),  # played to the end
        (READ_BACK, True, True),  # all played, the yes came over its last sound
        (READ_BACK.removesuffix(", or no to cancel."), True, True),  # yes once asked
        (READ_BACK.removesuffix(" to confirm, or no to cancel."), True, False),
        (READ_BACK.removesuffix(" Please say yes to confirm, or no to cancel."), True, False),
        ("I can book that. To confirm: A technician visit", True, False),
        (READ_BACK.removesuffix(", or no to cancel."), False, False),  # not all, not cut
        (None, None, False),  # never reported: not heard
        (READ_BACK, None, False),
    ],
)
def test_a_read_back_counts_as_heard_once_the_question_was_asked(
    heard: str | None, interrupted: bool | None, expected: bool
) -> None:
    assert spoken.read_back_heard(READ_BACK, heard, interrupted=interrupted) is expected


def test_a_reply_without_the_question_is_never_heard_when_interrupted() -> None:
    reply = "There is no outage in your area."
    assert not spoken.read_back_heard(reply, reply, interrupted=True)
