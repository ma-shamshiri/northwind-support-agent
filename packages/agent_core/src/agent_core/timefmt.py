"""Customer-readable dates and times in the account's local time zone.

Tool results and action summaries carry times already written the way a customer
reads them ("Tuesday, November 10, 8 a.m. to noon"), so the model never converts
time zones or formats timestamps itself, which it does unreliably. Formatting is
done by hand rather than with `strftime`, whose month and day names follow the
process locale and whose `%-d` and `%-I` flags are not portable.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def clock(moment: datetime) -> str:
    """'8 a.m.', '1:30 p.m.', 'noon', 'midnight' (AP style)."""
    if moment.minute == 0 and moment.hour in (0, 12):
        return "midnight" if moment.hour == 0 else "noon"
    hour = moment.hour % 12 or 12
    suffix = "a.m." if moment.hour < 12 else "p.m."
    minutes = f":{moment.minute:02d}" if moment.minute else ""
    return f"{hour}{minutes} {suffix}"


def day(value: date) -> str:
    """'Tuesday, November 10' (no year: used for near-term visits and events)."""
    return f"{_DAYS[value.weekday()]}, {_MONTHS[value.month - 1]} {value.day}"


def calendar_date(value: date) -> str:
    """'November 10, 2026' (with the year: invoices, credits, plan changes)."""
    return f"{_MONTHS[value.month - 1]} {value.day}, {value.year}"


def month_name(value: date) -> str:
    return _MONTHS[value.month - 1]


def moment(value: datetime, zone: ZoneInfo) -> str:
    """'Tuesday, November 10, 7:42 p.m.' in the given zone."""
    local = value.astimezone(zone)
    return f"{day(local.date())}, {clock(local)}"


def window(starts_at: datetime, ends_at: datetime, zone: ZoneInfo) -> str:
    """'Tuesday, November 10, 8 a.m. to noon'; a window crossing midnight names both days."""
    start, end = starts_at.astimezone(zone), ends_at.astimezone(zone)
    if start.date() == end.date():
        return f"{day(start.date())}, {clock(start)} to {clock(end)}"
    return f"{moment(starts_at, zone)} to {moment(ends_at, zone)}"


def period(start: date, end_exclusive: date) -> str:
    """An invoice period stored half-open, shown inclusive: 'October 1 to October 31, 2026'."""
    last = date.fromordinal(end_exclusive.toordinal() - 1)
    if start.year == last.year:
        return f"{_MONTHS[start.month - 1]} {start.day} to {calendar_date(last)}"
    return f"{calendar_date(start)} to {calendar_date(last)}"
