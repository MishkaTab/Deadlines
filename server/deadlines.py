from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


def cutoff(due, clock, zone):
    if clock is None:
        due = due + timedelta(days=1)
    return datetime.combine(due, clock or time.min, ZoneInfo(zone)).astimezone(
        timezone.utc
    )
