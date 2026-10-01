from datetime import date, timedelta

from app.services.rep_schedule import DEFAULT_SCHEDULE, infer_schedule

MONDAY = date(2026, 6, 1)


def _visits(weekdays, stops_per_day, weeks=10):
    dates = []
    for week in range(weeks):
        for wd in weekdays:
            dates += [MONDAY + timedelta(weeks=week, days=wd)] * stops_per_day
    return dates


def test_infers_the_days_a_rep_usually_works():
    schedule = infer_schedule(_visits([0, 1, 4], 8))  # Mon/Tue/Fri, 8 stops

    assert schedule.weekdays == (0, 1, 4)
    assert schedule.stops_per_day == 8
    assert schedule.weekly_capacity == 24
    assert schedule.inferred
    assert "Mon/Tue/Fri" in schedule.describe()


def test_ignores_occasional_weekend_event_days():
    dates = _visits([0, 1, 2, 3, 4], 10) + [MONDAY + timedelta(days=5)] * 3
    assert infer_schedule(dates).weekdays == (0, 1, 2, 3, 4)


def test_uses_recent_history_so_a_changed_schedule_is_picked_up():
    old = [d - timedelta(days=300) for d in _visits([0, 1, 2, 3, 4], 10)]
    recent = _visits([1, 3], 6)
    assert infer_schedule(old + recent).weekdays == (1, 3)


def test_falls_back_to_a_standard_week_without_enough_history():
    assert infer_schedule([]) == DEFAULT_SCHEDULE
    assert infer_schedule(_visits([0], 5, weeks=2)) == DEFAULT_SCHEDULE
