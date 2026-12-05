"""Pacific posting times shared by the generator and publisher."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")
SLOT_HOURS = {"morning": 9, "noon": 12, "evening": 18}
PREP_LEAD = timedelta(minutes=30)


def slot_time(day, slot):
    return datetime.combine(day, time(SLOT_HOURS[slot]), tzinfo=PACIFIC)


def eligible_slots(now):
    """Prepare the next imminent slot first, then recover today's missed slots."""
    now = now.astimezone(PACIFIC)
    due = []
    upcoming = []
    for slot in SLOT_HOURS:
        target = slot_time(now.date(), slot)
        if target <= now:
            due.append(slot)
        elif target - now <= PREP_LEAD:
            upcoming.append(slot)
    return upcoming + due[::-1]
