"""Calendar boundaries shared by the API and its cloud router."""

from datetime import date as Date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from db.repository import timestamp_range


def utc_day_range(day: str, tz: str) -> tuple[datetime, datetime]:
    zone = ZoneInfo(tz)
    date = Date.fromisoformat(day)
    start = datetime.combine(date, time.min, zone)
    end = datetime.combine(date + timedelta(days=1), time.min, zone)
    return timestamp_range(start.astimezone(timezone.utc), end.astimezone(timezone.utc))
