from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from agent_core import timefmt
from agent_core.tools import EXCERPT_CHARS, excerpt

CHICAGO = ZoneInfo("America/Chicago")


@pytest.mark.parametrize(
    ("hour", "minute", "expected"),
    [
        (0, 0, "midnight"),
        (8, 0, "8 a.m."),
        (11, 5, "11:05 a.m."),
        (12, 0, "noon"),
        (12, 30, "12:30 p.m."),
        (13, 0, "1 p.m."),
        (23, 45, "11:45 p.m."),
    ],
)
def test_clock_times_read_like_a_person_writes_them(hour: int, minute: int, expected: str) -> None:
    assert timefmt.clock(datetime(2026, 11, 10, hour, minute)) == expected


def test_a_slot_window_is_shown_in_the_account_time_zone() -> None:
    # 14:00-18:00 UTC is 8 a.m. to noon in Chicago (CST, UTC-6) on 10 November 2026.
    starts = datetime(2026, 11, 10, 14, tzinfo=UTC)
    ends = datetime(2026, 11, 10, 18, tzinfo=UTC)
    assert timefmt.window(starts, ends, CHICAGO) == "Tuesday, November 10, 8 a.m. to noon"


def test_a_window_across_midnight_names_both_days() -> None:
    starts = datetime(2026, 11, 11, 4, tzinfo=UTC)  # 22:00 on the 10th, local
    ends = datetime(2026, 11, 11, 7, tzinfo=UTC)  # 01:00 on the 11th, local
    assert timefmt.window(starts, ends, CHICAGO) == (
        "Tuesday, November 10, 10 p.m. to Wednesday, November 11, 1 a.m."
    )


def test_the_local_date_is_used_not_the_utc_date() -> None:
    late_evening = datetime(2026, 11, 11, 3, 15, tzinfo=UTC)  # 21:15 on the 10th, local
    assert timefmt.moment(late_evening, CHICAGO) == "Tuesday, November 10, 9:15 p.m."


def test_a_half_open_invoice_period_is_shown_inclusive() -> None:
    assert timefmt.period(date(2026, 10, 1), date(2026, 11, 1)) == "October 1 to October 31, 2026"
    assert timefmt.period(date(2026, 12, 1), date(2027, 1, 1)) == "December 1 to December 31, 2026"
    assert timefmt.period(date(2026, 12, 15), date(2027, 1, 15)) == (
        "December 15, 2026 to January 14, 2027"
    )


def test_excerpts_keep_short_sections_and_cut_long_ones_at_a_word() -> None:
    assert excerpt("  Restart the gateway.  ") == "Restart the gateway."
    long = "word " * 400
    cut = excerpt(long)
    assert cut.endswith(" ...")
    assert len(cut) <= EXCERPT_CHARS + 4
    assert "wor ..." not in cut
