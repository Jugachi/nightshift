"""Find the next free publish slot for a channel.

schedule:
  slots: ["19:00", "19:30"]      # local times; empty -> publish immediately
  days: [mon, tue, ...]          # allowed weekdays (default all)
  per_slot: 1                    # videos per slot
  max_per_day: 2                 # default len(slots) * per_slot
  lead_minutes: 60               # never schedule closer than this to "now"
  min_days_after_recording: 1    # earliest = recording date + N days (00:00)
"""

from collections import Counter
from datetime import datetime, time, timedelta, timezone

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _parse_hm(s: str) -> time:
    h, m = str(s).split(":")
    return time(int(h), int(m))


def has_slots(schedule: dict) -> bool:
    return bool(schedule.get("slots"))


def next_slot(schedule: dict, tz, now: datetime, taken: list[datetime],
              recorded: datetime | None = None) -> datetime | None:
    """Return the next free slot (UTC) or None if channel publishes immediately."""
    slots = sorted(_parse_hm(s) for s in schedule.get("slots") or [])
    if not slots:
        return None
    days = [d.lower()[:3] for d in (schedule.get("days") or DAYS)]
    per_slot = int(schedule.get("per_slot", 1))
    max_per_day = int(schedule.get("max_per_day", len(slots) * per_slot))
    lead = timedelta(minutes=int(schedule.get("lead_minutes", 60)))

    earliest = now.astimezone(tz) + lead
    nd = schedule.get("min_days_after_recording")
    if nd is not None and recorded is not None:
        d = recorded.astimezone(tz).date() + timedelta(days=int(nd))
        earliest = max(earliest, datetime.combine(d, time(0, 0), tzinfo=tz))

    slot_count = Counter(t.astimezone(timezone.utc) for t in taken)
    day_count = Counter(t.astimezone(tz).date() for t in taken)

    day = earliest.date()
    for _ in range(400):
        if DAYS[day.weekday()] in days and day_count[day] < max_per_day:
            for st in slots:
                local = datetime.combine(day, st, tzinfo=tz)
                if local < earliest:
                    continue
                utc = local.astimezone(timezone.utc)
                if slot_count[utc] < per_slot:
                    return utc
        day += timedelta(days=1)
    raise RuntimeError("No free slot found within 400 days - check schedule config")


def upcoming_slots(schedule: dict, tz, now: datetime, taken: list[datetime], n: int = 5) -> list[datetime]:
    out, t = [], list(taken)
    for _ in range(n):
        s = next_slot(schedule, tz, now, t)
        if s is None:
            break
        out.append(s)
        t.append(s)
    return out
