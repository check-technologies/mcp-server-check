"""When employees get paid on a wire-funded payroll, computed rather than reasoned.

Checkmate QA (Payments / Wires / Confirm wire received) failed eight turns by
applying Check's wire cutoffs in prose: it swapped the two deadlines, read
"5 PM the day before payday" as 5 PM on payday, and invented a
next-business-day rule for a wire that retries a failed payroll. The rules
live here as code so a tool can state the answer instead.

The rules (Check help center, "Funding payroll via wire"):

- Wire received by 5 PM ET on the business day before payday: employee
  payments settle by 8:30 AM ET on payday.
- Received after that, by 4 PM ET on payday: they settle by 6 PM ET on
  payday. The same holds for a wire that retries a payroll whose ACH debit
  failed.
- Received after 4 PM ET on payday, or after payday: they settle the next
  business day after the day the wire is received.

Business days are weekdays other than Federal Reserve holidays.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

PRIOR_DAY_CUTOFF = time(17, 0)
PAYDAY_CUTOFF = time(16, 0)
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


def previous_business_day(day: date) -> date:
    day -= timedelta(days=1)
    while not is_business_day(day):
        day -= timedelta(days=1)
    return day


def _at(day: date, at: time) -> datetime:
    return datetime.combine(day, at, tzinfo=ET)


def cutoffs(payday: date) -> dict[str, datetime]:
    """The two receipt deadlines for a payday, in ET."""
    return {
        "prior_day": _at(previous_business_day(payday), PRIOR_DAY_CUTOFF),
        "payday": _at(payday, PAYDAY_CUTOFF),
    }


def label(moment: datetime) -> str:
    """'Wed Nov 25, 5:00 PM ET', the form a reply can quote as is."""
    hour = moment.strftime("%I").lstrip("0")
    return f"{moment:%a %b} {moment.day}, {hour}:{moment:%M %p} ET"


def _day_label(day: date) -> str:
    return f"{day:%a %b} {day.day}"


def settlement(payday: date, received_at: datetime) -> dict:
    """When employee payments settle for a wire received at ``received_at``.

    ``received_at`` must be timezone-aware; it is compared in ET.
    """
    received = received_at.astimezone(ET)
    deadline = cutoffs(payday)
    if received <= deadline["prior_day"]:
        by = _at(payday, MORNING_SETTLEMENT)
        return {
            "rule": "before_prior_day_cutoff",
            "settles_by": by.isoformat(),
            "settles_by_label": label(by),
            "explanation": (
                f"Received by {label(deadline['prior_day'])}, the business day "
                f"before payday, so employee payments settle by {label(by)}."
            ),
        }
    if received <= deadline["payday"]:
        by = _at(payday, EVENING_SETTLEMENT)
        return {
            "rule": "before_payday_cutoff",
            "settles_by": by.isoformat(),
            "settles_by_label": label(by),
            "explanation": (
                f"Received after {label(deadline['prior_day'])} but by "
                f"{label(deadline['payday'])}, so employee payments settle "
                f"the same day, by {label(by)}."
            ),
        }
    day = next_business_day(max(received.date(), payday))
    return {
        "rule": "after_payday_cutoff",
        "settles_on": day.isoformat(),
        "settles_on_label": _day_label(day),
        "explanation": (
            f"Received after {label(deadline['payday'])}, the last payday "
            "deadline, so employees are not paid on payday; payments settle "
            f"the next business day after the wire arrives, {_day_label(day)}."
        ),
    }


def scenarios(payday: date, now: datetime) -> list[dict]:
    """The outcomes still possible for a wire not yet received as of ``now``."""
    now = now.astimezone(ET)
    deadline = cutoffs(payday)
    options = []
    if now <= deadline["prior_day"]:
        options.append(
            {
                "if_received_by": deadline["prior_day"].isoformat(),
                "if_received_by_label": label(deadline["prior_day"]),
                **settlement(payday, deadline["prior_day"]),
            }
        )
    if now <= deadline["payday"]:
        options.append(
            {
                "if_received_by": deadline["payday"].isoformat(),
                "if_received_by_label": label(deadline["payday"]),
                **settlement(payday, deadline["payday"]),
            }
        )
    options.append(
        {
            "if_received_later": True,
            "rule": "after_payday_cutoff",
            "explanation": (
                f"Received after {label(deadline['payday'])}: employees are "
                "not paid on payday; payments settle the next business day "
                "after the day the wire arrives."
            ),
        }
    )
    return options
