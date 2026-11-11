"""SRS S-N6.3: every business threshold is a single named value, kept in
the policy files and read from there by everything that uses it."""

import json
from datetime import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.db import import_prospects, seed
from app.main import app
from app.services import (
    arrival,
    cover,
    grading,
    recommendation,
    rep_performance,
    rep_schedule,
    rep_week,
    routing,
)
from app.services.grading import GRADE_PLAYBOOK, GradingPolicy
from app.services.policy import (
    RECOMMENDATION_POLICY_PATH,
    ROUTING_POLICY_PATH,
    RecommendationPolicy,
    RoutingPolicy,
)


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_planning_values_come_from_routing_policy_json():
    config = _json(ROUTING_POLICY_PATH)
    assert routing.SERVICE_RADIUS_MILES == config["service_radius_miles"] == 80
    assert routing.MAX_DAY_LOOP_MILES == config["max_day_loop_miles"] == 160
    assert cover.MAX_COVER_DETOUR_MILES == config["max_cover_detour_miles"] == 30
    assert arrival.DAY_START == time.fromisoformat(config["arrival"]["day_start"])
    assert arrival.AVERAGE_SPEED_MPH == config["arrival"]["average_speed_mph"]
    assert arrival.MINUTES_AT_STOP == config["arrival"]["minutes_at_stop"]
    assert rep_week.DAY_START == arrival.DAY_START
    assert rep_week.DEFAULT_DAY_END == time.fromisoformat(config["arrival"]["default_day_end"])
    schedule = config["rep_schedule"]
    assert rep_schedule.DEFAULT_WEEKDAYS == tuple(schedule["default_weekdays"])
    assert rep_schedule.DEFAULT_STOPS_PER_DAY == schedule["default_stops_per_day"]
    assert rep_schedule.SCHEDULE_LOOKBACK_DAYS == schedule["lookback_days"]
    assert rep_schedule.USUAL_WEEKDAY_SHARE == schedule["usual_weekday_share"]
    assert rep_schedule.MIN_WORKED_DAYS == schedule["min_worked_days"]


def test_prospect_values_come_from_routing_policy_json_and_stay_separate_from_the_service_radius():
    config = _json(ROUTING_POLICY_PATH)
    assert import_prospects.PROSPECT_RADIUS_MILES == config["prospects"]["prospect_radius_miles"] == 50
    assert import_prospects.NEAR_ROUTE_MILES == config["prospects"]["near_route_miles"] == 5
    assert import_prospects.SERVICE_RADIUS_MILES == routing.SERVICE_RADIUS_MILES
    # Synthetic sample data is placed in its own towns, not by a business rule.
    assert not hasattr(seed, "RADIUS_MILES")


def test_recommendation_values_come_from_recommendation_policy_json():
    config = _json(RECOMMENDATION_POLICY_PATH)
    assert recommendation.TARGET_SALE_PER_STOP == config["target_sale_per_stop"] == 120
    assert recommendation.WELL_ABOVE_TARGET_MULTIPLIER == config["well_above_target_multiplier"]
    assert recommendation.LOOKBACK_DAYS == config["lookback_days"]
    assert recommendation.CHRONIC_ZERO_RATE == config["review_zero_sale_rate"]
    assert recommendation.ON_DEMAND_MIN_VISITS == config["on_demand_min_visits"]
    assert rep_performance.LOOKBACK_DAYS == config["rep_performance_lookback_days"]


def test_grade_cadences_come_from_grading_policy_json():
    intervals = _json(grading.POLICY_PATH)["grade_visit_interval_days"]
    assert {letter: GRADE_PLAYBOOK[letter][2] for letter in "ABC"} == intervals == {"A": 7, "B": 14, "C": 30}
    assert [GRADE_PLAYBOOK[letter][1] for letter in "ABC"] == ["Weekly", "Bi-Weekly", "Monthly"]


def test_a_changed_value_is_read_from_the_file(tmp_path):
    # TC-N6.3.1: change a value in its file, and the loaded policy has it.
    routing_config = _json(ROUTING_POLICY_PATH)
    routing_config["service_radius_miles"] = 75
    routing_config["arrival"]["minutes_at_stop"] = 25
    routing_config["prospects"]["prospect_radius_miles"] = 40
    routing_file = tmp_path / "routing_policy.json"
    routing_file.write_text(json.dumps(routing_config))
    loaded = RoutingPolicy.load(routing_file)
    assert (loaded.service_radius_miles, loaded.minutes_at_stop, loaded.prospect_radius_miles) == (75, 25, 40)

    recommendation_config = _json(RECOMMENDATION_POLICY_PATH) | {"target_sale_per_stop": 150}
    recommendation_file = tmp_path / "recommendation_policy.json"
    recommendation_file.write_text(json.dumps(recommendation_config))
    assert RecommendationPolicy.load(recommendation_file).target_sale_per_stop == 150

    grading_config = _json(grading.POLICY_PATH)
    grading_config["grade_visit_interval_days"]["B"] = 10
    grading_file = tmp_path / "grading_policy.json"
    grading_file.write_text(json.dumps(grading_config))
    assert dict(GradingPolicy.load(grading_file).grade_intervals)["B"] == 10


def test_an_interval_without_a_name_is_labelled_by_its_days():
    assert grading.frequency_label(10) == "Every 10 days"


def test_the_policy_endpoint_reports_the_values_in_force():
    body = TestClient(app).get("/api/policy").json()
    assert body["target_sale_per_stop"] == recommendation.TARGET_SALE_PER_STOP
    assert body["service_radius_miles"] == routing.SERVICE_RADIUS_MILES
    assert body["max_day_loop_miles"] == routing.MAX_DAY_LOOP_MILES
    assert body["minutes_at_stop"] == arrival.MINUTES_AT_STOP
    assert body["prospect_radius_miles"] == import_prospects.PROSPECT_RADIUS_MILES
    assert body["grade_visit_interval_days"] == {"A": 7, "B": 14, "C": 30}
    assert body["monthly_sales_floors"] == {"A": 400, "B": 240, "C": 60}
