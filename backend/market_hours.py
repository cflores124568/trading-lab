"""New York stock market hours: which days it opens, and when it closes early.

Futures keep trading for part of most stock market holidays. The strategies and
AI replay follow the stock market's day, so they skip those hours.
"""

from datetime import date
from functools import lru_cache
from zoneinfo import ZoneInfo

import pandas_market_calendars as calendars

NY = ZoneInfo("America/New_York")


@lru_cache(maxsize=32)
def cash_hours(year: int) -> dict:
    """Map each open date in a year to its New York open and close. Closed dates are absent."""
    calendar = calendars.get_calendar("NYSE")
    schedule = calendar.schedule(date(year, 1, 1), date(year, 12, 31))
    return {
        index.date(): (row.market_open.to_pydatetime().astimezone(NY),
                       row.market_close.to_pydatetime().astimezone(NY))
        for index, row in schedule.iterrows()
    }


@lru_cache(maxsize=32)
def futures_hours(year: int, calendar_name: str = "CME Globex Equity") -> dict:
    """Globex sessions keyed by the New York date they close, including short days."""
    calendar = calendars.get_calendar(calendar_name)
    schedule = calendar.schedule(date(year, 1, 1), date(year, 12, 31), tz="America/New_York")
    return {
        row.Index.date(): (row.market_open.to_pydatetime(), row.market_close.to_pydatetime())
        for row in schedule.itertuples()
    }
