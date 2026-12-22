"""Scheduled US releases that move MNQ. Times are Eastern and published in advance.

Fed dates come from federalreserve.gov/monetarypolicy/fomccalendars.htm. CPI and
jobs dates come from the St. Louis Fed release calendar (releases 10 and 50),
including the changes made during the late 2025 government shutdown.
"""

from dataclasses import dataclass
from datetime import date, datetime

COVERS = (date(2025, 6, 1), date(2026, 5, 5))

FED = "2025-06-18 2025-07-30 2025-09-17 2025-10-29 2025-12-10 2026-01-28 2026-03-18 2026-04-29"
CPI = ("2025-06-11 2025-07-15 2025-08-12 2025-09-11 2025-10-24 2025-12-18 2026-01-13 2026-02-13 "
       "2026-03-11 2026-04-10")
JOBS = ("2025-06-06 2025-07-03 2025-08-01 2025-09-05 2025-11-20 2025-12-16 2026-01-09 2026-02-11 "
        "2026-03-06 2026-04-03")
SCHEDULE = (
    (FED, (("14:00", "Fed rate decision"), ("14:30", "Fed press conference"))),
    (CPI, (("08:30", "CPI inflation report"),)),
    (JOBS, (("08:30", "Monthly jobs report"),)),
)


@dataclass(frozen=True)
class Event:
    time: str
    name: str
    minutes_until: int  # Negative once the scheduled time has passed.


def events_at(now: datetime) -> tuple[Event, ...] | None:
    """Today's schedule, never its results. None means the calendar has no coverage."""
    if not COVERS[0] <= now.date() <= COVERS[1]:
        return None
    clock = now.hour * 60 + now.minute
    found = [Event(time, name, int(time[:2]) * 60 + int(time[3:]) - clock)
             for days, items in SCHEDULE if now.date().isoformat() in days.split()
             for time, name in items]
    return tuple(sorted(found, key=lambda e: e.time))
