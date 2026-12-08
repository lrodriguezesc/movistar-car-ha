"""Pure helper functions (no Home Assistant imports, so they are easy to test)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, tzinfo


def ms_to_datetime(value) -> datetime | None:
    """Convert a millisecond Unix timestamp to an aware UTC datetime."""
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(value / 1000, tz=UTC)
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def ms_to_date(value, tz: tzinfo | None = None) -> date | None:
    """Calendar date of a millisecond timestamp, in the time zone ``tz``.

    The API stores a date as local midnight (Madrid 00:00 is 23:00 UTC the day
    before), so the date must be read in local time, not in UTC.
    ``tz=None`` uses the time zone of the system.
    """
    dt = ms_to_datetime(value)
    return dt.astimezone(tz).date() if dt else None


def itv_days_left(
    data: dict, today: date | None = None, tz: tzinfo | None = None
) -> int | None:
    """Days until the next ITV. Negative means overdue."""
    due = ms_to_date(data.get("next_itv_date"), tz)
    if due is None:
        return None
    return (due - (today or date.today())).days


def score_month(data: dict, today: date | None = None):
    """Driving score of the current month. The API uses -1 for "no data"."""
    scores = data.get("scoring_monthly")
    if not isinstance(scores, dict):
        return None
    today = today or date.today()
    months = scores.get(str(today.year)) or []
    value = months[today.month - 1] if len(months) >= today.month else None
    return value if value is not None and value >= 0 else None


def score_history(data: dict) -> dict | None:
    """Monthly scores as {"YYYY-MM": score}, without the "no data" months."""
    scores = data.get("scoring_monthly")
    if not isinstance(scores, dict):
        return None
    return {
        f"{year}-{i + 1:02d}": v
        for year, months in scores.items()
        for i, v in enumerate(months)
        if v is not None and v >= 0
    }


# The last event is "fresh" for this long. A sleeping device keeps the speed of
# its last packet, so an older event must not count as moving.
MOVING_MAX_AGE_MS = 10 * 60 * 1000


def is_moving(data: dict, now_ms: int) -> bool:
    """True when the last event has a speed above 0 and is recent."""
    speed = data.get("speed") or 0
    event_ms = data.get("location_time")
    if speed <= 0 or event_ms is None:
        return False
    return now_ms - event_ms <= MOVING_MAX_AGE_MS


def fuel_liters(fuel_pct, tank_liters: float) -> float | None:
    if fuel_pct is None:
        return None
    return round(fuel_pct / 100 * tank_liters, 1)


def range_km(liters, consumption) -> int | None:
    """Range in km from litres and a consumption in L/100 km."""
    if liters is None or not consumption:
        return None
    return round(liters / consumption * 100)


def days_until(value_ms, today: date, tz: tzinfo | None = None) -> int | None:
    """Days from ``today`` to the local date of a ms timestamp."""
    due = ms_to_date(value_ms, tz)
    return (due - today).days if due else None


def code_key(code: dict) -> str:
    """A stable key for one OBD code. The API fields are not documented, so use
    the ID or code when there is one, else the whole record."""
    for field in ("Id", "Code", "DiagnosticCode"):
        if code.get(field) is not None:
            return f"{field}:{code[field]}"
    return json.dumps(code, sort_keys=True, default=str)


def new_unsolved_codes(codes: list, seen: set[str]) -> list[dict]:
    """Unsolved codes whose key is not in ``seen``."""
    return [
        c for c in codes if not c.get("Solved", True) and code_key(c) not in seen
    ]
