"""Outage credit amounts, calculated by code as the knowledge base defines them.

`knowledge_base/outage-credits.md`: an area outage that affects the customer for 4
hours or more on a local calendar day earns one day of service for that day, at the
plan's monthly price divided by 30 (Fiber 300 $1.50, Fiber 1 Gig $2.17, Fiber 2 Gig
$3.00), times the number of qualifying days; days are counted from the status page's
start and end times, not the customer's estimate.

The model is poor at this arithmetic (local days, an outage across midnight, rounding),
and an operator approves or rejects the amount as submitted, so the amount comes from
here and the policy gate refuses an outage credit whose amount this did not produce.
A test checks the per-day prices against the table in the knowledge base.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

QUALIFYING_HOURS = 4
_DAY_DIVISOR = 30


def per_day_cents(monthly_price_cents: int) -> int:
    """One day of service: the monthly price / 30, rounded half up to the cent."""
    return (2 * monthly_price_cents + _DAY_DIVISOR) // (2 * _DAY_DIVISOR)


@dataclass(frozen=True)
class OutageDay:
    day: date
    hours: float

    @property
    def qualifies(self) -> bool:
        return self.hours >= QUALIFYING_HOURS


def outage_days(started_at: datetime, ended_at: datetime, zone: ZoneInfo) -> list[OutageDay]:
    """Hours of outage on each local calendar day it touched."""
    days: list[OutageDay] = []
    day = started_at.astimezone(zone).date()
    last = ended_at.astimezone(zone).date()
    while day <= last:
        day_start = datetime.combine(day, time(0), zone)
        day_end = datetime.combine(day + timedelta(days=1), time(0), zone)
        # Compared as instants: subtracting two datetimes that share a tzinfo ignores
        # their offsets, which is wrong on a daylight-saving day.
        overlap = min(ended_at, day_end).timestamp() - max(started_at, day_start).timestamp()
        if overlap > 0:
            days.append(OutageDay(day, round(overlap / 3600, 2)))
        day += timedelta(days=1)
    return days


def outage_credit_cents(days: list[OutageDay], monthly_price_cents: int) -> int:
    return sum(day.qualifies for day in days) * per_day_cents(monthly_price_cents)
