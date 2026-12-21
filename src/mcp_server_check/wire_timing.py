"""When employees get paid on a wire-funded payroll, computed rather than reasoned.

Checkmate QA (Payments / Wires / Confirm wire received) failed eight turns by
applying Check's wire cutoffs in prose: it swapped the two deadlines and
invented a next-business-day rule for a wire that retries a failed payroll.
The rules live here as code so a tool can state the answer instead.

The rules (Check help center, "Funding payroll via wire"):

- Wire received by 11:59 PM ET the day before payday: employee payments settle
  by 8:30 AM ET on payday.
- Received on or after payday, by 4 PM ET on a business day: they settle by
  6 PM ET that day.
- Received later than that, or on a non-business day: they settle by 8:30 AM ET
  the next business day.

The rules are the same for a payroll funded by wire from the start and for a
failed payroll retried by wire. A single payment over $1,000,000 cannot settle
the same day; it settles the next business day.

Business days are weekdays other than Federal Reserve holidays.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

PRIOR_DAY_CUTOFF = time(23, 59)
SAME_DAY_CUTOFF = time(16, 0)
MORNING_SETTLEMENT = time(8, 30)
EVENING_SETTLEMENT = time(18, 0)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    following = date(year + month // 12, month % 12 + 1, 1)
    last = following - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def fed_holidays(year: int) -> frozenset[date]:
    """Federal Reserve holidays observed in ``year``.

    A fixed-date holiday on a Sunday is observed the Monday after; one on a
    Saturday is not moved, because the Federal Reserve stays open that Friday.
    """
    mon, thu = 0, 3
    fixed = [
        date(year, 1, 1),
        date(year, 6, 19),
        date(year, 7, 4),
        date(year, 11, 11),
        date(year, 12, 25),
    ]
    observed = {d + timedelta(days=1) if d.weekday() == 6 else d for d in fixed}
    observed.update(
        {
            _nth_weekday(year, 1, mon, 3),  # Martin Luther King Jr. Day
            _nth_weekday(year, 2, mon, 3),  # Washington's Birthday
            _last_weekday(year, 5, mon),  # Memorial Day
            _nth_weekday(year, 9, mon, 1),  # Labor Day
            _nth_weekday(year, 10, mon, 2),  # Columbus Day
            _nth_weekday(year, 11, thu, 4),  # Thanksgiving
        }
    )
    return frozenset(d for d in observed if d.weekday() < 5)


def is_business_day(day: date) -> bool:
    return day.weekday() < 5 and day not in fed_holidays(day.year)


def next_business_day(day: date) -> date:
    day += timedelta(days=1)
    while not is_business_day(day):
        day += timedelta(days=1)
    return day


def _at(day: date, at: time) -> datetime:
    return datetime.combine(day, at, tzinfo=ET)


def cutoffs(payday: date) -> dict[str, datetime]:
    """The two receipt deadlines for a payday, in ET."""
    return {
        "prior_day": _at(payday - timedelta(days=1), PRIOR_DAY_CUTOFF),
        "payday": _at(payday, SAME_DAY_CUTOFF),
    }


def label(moment: datetime) -> str:
    """'Wed Nov 25, 4:00 PM ET', the form a reply can quote as is."""
    hour = moment.strftime("%I").lstrip("0")
    return f"{moment:%a %b} {moment.day}, {hour}:{moment:%M %p} ET"


def settlement(payday: date, received_at: datetime) -> dict:
    """When employee payments settle for a wire received at ``received_at``.

    ``received_at`` must be timezone-aware; it is compared in ET.
    """
    received = received_at.astimezone(ET)
    if received.date() < payday:
        rule = "before_payday"
        by = _at(payday, MORNING_SETTLEMENT)
        reason = f"Received {label(received)}, before payday"
    elif is_business_day(received.date()) and received <= _at(
        received.date(), SAME_DAY_CUTOFF
    ):
        rule = "same_day"
        by = _at(received.date(), EVENING_SETTLEMENT)
        reason = f"Received {label(received)}, by 4:00 PM ET on a business day"
    else:
        rule = "next_business_day"
        by = _at(next_business_day(received.date()), MORNING_SETTLEMENT)
        reason = (
            f"Received {label(received)}, after 4:00 PM ET or on a non-business day"
        )
    return {
        "rule": rule,
        "settles_by": by.isoformat(),
        "settles_by_label": label(by),
        "explanation": f"{reason}, so employee payments settle by {label(by)}.",
    }


def scenarios(payday: date, now: datetime) -> list[dict]:
    """The outcomes still possible for a wire not yet received as of ``now``."""
    now = now.astimezone(ET)
    deadlines = []
    if now.date() < payday:
        deadlines.append(cutoffs(payday)["prior_day"])
    day = max(now.date(), payday)
    if not is_business_day(day) or now > _at(day, SAME_DAY_CUTOFF):
        day = next_business_day(day)
    deadlines.append(_at(day, SAME_DAY_CUTOFF))
    options: list[dict] = [
        {
            "if_received_by": deadline.isoformat(),
            "if_received_by_label": label(deadline),
            **settlement(payday, deadline),
        }
        for deadline in deadlines
    ]
    options.append(
        {
            "if_received_later": True,
            "rule": "general",
            "explanation": (
                "On or after payday, a wire received by 4:00 PM ET on a "
                "business day settles by 6:00 PM ET that day. One received "
                "after 4:00 PM ET, or on a non-business day, settles by "
                "8:30 AM ET the next business day."
            ),
        }
    )
    return options
