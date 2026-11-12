"""Planning and recommendation values a manager may want to change, each
kept in one place (SRS S-N6.3): routing_policy.json and
recommendation_policy.json, next to this file. The grading values live in
grading_policy.json (see grading.py).

Each file is read once, when the app starts; edit it and restart the
backend to apply a new value. Every module that uses one of these values
reads it from here -- none keeps its own copy.
"""

import json
from dataclasses import dataclass
from datetime import time
from pathlib import Path

ROUTING_POLICY_PATH = Path(__file__).with_name("routing_policy.json")
RECOMMENDATION_POLICY_PATH = Path(__file__).with_name("recommendation_policy.json")


@dataclass(frozen=True)
class RoutingPolicy:
    # No account farther than this (straight line) from Keel Farms is
    # scheduled (S-3.4).
    service_radius_miles: float
    # A day's loop out from Keel Farms and back (S-3.6).
    max_day_loop_miles: float
    # The most extra miles another rep's day may take on to cover an
    # account its own rep has no room for (a suggestion the manager accepts).
    max_cover_detour_miles: float
    # Planned arrival times (S-3.11): the day starts at day_start, each leg
    # is driven at average_speed_mph, each stop takes minutes_at_stop.
    # A rep's day runs day_start to default_day_end unless a manager sets
    # their hours (S-3.5).
    day_start: time
    default_day_end: time
    average_speed_mph: float
    minutes_at_stop: int
    # A rep's working pattern, inferred from their check-ins (rep_schedule.py).
    default_weekdays: tuple[int, ...]  # 0 = Monday
    default_stops_per_day: int
    schedule_lookback_days: int
    usual_weekday_share: float
    min_worked_days: int
    # Prospects (Data Sources and the license-file importer): kept within
    # prospect_radius_miles of Keel Farms, plus ones out to the service
    # radius that sit within near_route_miles of an A or B account.
    prospect_radius_miles: float
    near_route_miles: float

    @classmethod
    def load(cls, path: Path = ROUTING_POLICY_PATH) -> "RoutingPolicy":
        config = json.loads(path.read_text(encoding="utf-8"))
        arrival, schedule, prospects = config["arrival"], config["rep_schedule"], config["prospects"]
        return cls(
            service_radius_miles=float(config["service_radius_miles"]),
            max_day_loop_miles=float(config["max_day_loop_miles"]),
            max_cover_detour_miles=float(config["max_cover_detour_miles"]),
            day_start=time.fromisoformat(arrival["day_start"]),
            default_day_end=time.fromisoformat(arrival["default_day_end"]),
            average_speed_mph=float(arrival["average_speed_mph"]),
            minutes_at_stop=int(arrival["minutes_at_stop"]),
            default_weekdays=tuple(int(d) for d in schedule["default_weekdays"]),
            default_stops_per_day=int(schedule["default_stops_per_day"]),
            schedule_lookback_days=int(schedule["lookback_days"]),
            usual_weekday_share=float(schedule["usual_weekday_share"]),
            min_worked_days=int(schedule["min_worked_days"]),
            prospect_radius_miles=float(prospects["prospect_radius_miles"]),
            near_route_miles=float(prospects["near_route_miles"]),
        )


@dataclass(frozen=True)
class RecommendationPolicy:
    # The sponsor's sales target per stop (confirmed 2026-09-17).
    target_sale_per_stop: float
    # The zero-sale rate the dashboard's is tracked against (S-5.1).
    zero_sale_baseline_rate: float
    # Averaging this many times the target counts as "well above" it.
    well_above_target_multiplier: float
    # The window an account's status (and the Activations tab) looks at.
    lookback_days: int
    # This share of recent stops selling nothing flags the account for review.
    review_zero_sale_rate: float
    # Every recent stop sold nothing, over at least this many stops: on demand.
    on_demand_min_visits: int
    # The window the Rep Performance figures look at.
    rep_performance_lookback_days: int

    @classmethod
    def load(cls, path: Path = RECOMMENDATION_POLICY_PATH) -> "RecommendationPolicy":
        config = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            target_sale_per_stop=float(config["target_sale_per_stop"]),
            zero_sale_baseline_rate=float(config["zero_sale_baseline_rate"]),
            well_above_target_multiplier=float(config["well_above_target_multiplier"]),
            lookback_days=int(config["lookback_days"]),
            review_zero_sale_rate=float(config["review_zero_sale_rate"]),
            on_demand_min_visits=int(config["on_demand_min_visits"]),
            rep_performance_lookback_days=int(config["rep_performance_lookback_days"]),
        )


ROUTING_POLICY = RoutingPolicy.load()
RECOMMENDATION_POLICY = RecommendationPolicy.load()
