"""Planned arrival times for a day's route, and the stores' delivery
restrictions they are checked against (Specification S-3.11).

A day starts at Keel Farms at the rep's start time (rep_week.py; DAY_START
when none is set) and must be back there by their end time. Each leg takes its miles at
AVERAGE_SPEED_MPH, and each stop MINUTES_AT_STOP. A rep who reaches a store
before it starts receiving waits; one who would reach it after it stops
receiving can't make that stop -- route generation moves it instead
(routing._fit_days). Estimates for planning, not a schedule:
the three values are set in routing_policy.json (S-N6.3), to tune against
how the reps actually drive.

Times are minutes since midnight throughout.
"""

from datetime import date, time

from app.services.policy import ROUTING_POLICY

DAY_START = ROUTING_POLICY.day_start
AVERAGE_SPEED_MPH = ROUTING_POLICY.average_speed_mph
MINUTES_AT_STOP = ROUTING_POLICY.minutes_at_stop


def minutes_of(value: time) -> int:
    return value.hour * 60 + value.minute


_minutes = minutes_of


def receiving_window(stop: dict) -> tuple[int, int] | None:
    """(opens, closes) in minutes, or None when the store takes visits any
    time. A stop carries the times as "HH:MM" strings (routing._due_stop)."""
    start, end = stop.get("receiving_start"), stop.get("receiving_end")
    if not start and not end:
        return None
    opens = _minutes(time.fromisoformat(start)) if start else 0
    closes = _minutes(time.fromisoformat(end)) if end else 24 * 60
    return opens, closes


def blocked_on(stop: dict, day: date) -> bool:
    return day.weekday() in (stop.get("blocked_weekdays") or [])


def arrivals(stops: list[dict], legs: list[float], start: time = DAY_START) -> list[int]:
    """When the rep reaches each stop, given the miles of each leg (legs[i]
    ends at stops[i]), waiting where a store hasn't opened yet."""
    clock = _minutes(start)
    times = []
    for stop, miles in zip(stops, legs, strict=True):
        clock += round(miles / AVERAGE_SPEED_MPH * 60)
        window = receiving_window(stop)
        if window is not None and clock < window[0]:
            clock = window[0]
        times.append(clock)
        clock += MINUTES_AT_STOP
    return times


def back_at(stops: list[dict], legs: list[float], back_miles: float, start: time = DAY_START) -> int:
    """When the rep is back at Keel Farms: the last stop's arrival, its
    MINUTES_AT_STOP, then `back_miles` home. The start time for no stops."""
    if not stops:
        return minutes_of(start)
    return arrivals(stops, legs, start)[-1] + MINUTES_AT_STOP + round(back_miles / AVERAGE_SPEED_MPH * 60)


def too_late(stop: dict, arrival: int) -> bool:
    """True when the rep would arrive after the store stops receiving."""
    window = receiving_window(stop)
    return window is not None and arrival > window[1]


def clock_label(minutes: int) -> str:
    """'9:40 am' -- how an arrival time is shown."""
    hours, mins = divmod(minutes, 60)
    suffix = "am" if hours % 24 < 12 else "pm"
    return f"{(hours - 1) % 12 + 1}:{mins:02d} {suffix}"


def window_label(stop: dict) -> str | None:
    """'9:00 am - 2:00 pm' for a store with receiving hours, else None."""
    window = receiving_window(stop)
    if window is None:
        return None
    return f"{clock_label(window[0])} - {clock_label(window[1])}"


WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def restrictions_of(account) -> dict:
    """An account's delivery restrictions, in the form stops carry them."""
    return {
        "blocked_weekdays": list(account.blocked_weekdays or []),
        "receiving_start": account.receiving_start.strftime("%H:%M") if account.receiving_start else None,
        "receiving_end": account.receiving_end.strftime("%H:%M") if account.receiving_end else None,
    }


def broken_restriction(stop: dict, day: date | None, arrival: int) -> str | None:
    """Why a planned stop breaks its store's restrictions, or None. Route
    generation never produces one; a manager's edit can (a stop moved to a
    blocked day, or later in a day than the store receives)."""
    if day is not None and blocked_on(stop, day):
        return f"Store doesn't take visits on {WEEKDAY_NAMES[day.weekday()]}s"
    if too_late(stop, arrival):
        return f"Arrives about {clock_label(arrival)}; store receives {window_label(stop)}"
    return None
