from fastapi import APIRouter

from app.services.grading import POLICY as GRADING_POLICY
from app.services.policy import RECOMMENDATION_POLICY, ROUTING_POLICY

router = APIRouter()


@router.get("/policy")
def get_policy() -> dict:
    """The business values in force (S-N6.3) -- read from the policy files,
    so the dashboard shows the same numbers the backend uses."""
    return {
        "target_sale_per_stop": RECOMMENDATION_POLICY.target_sale_per_stop,
        "zero_sale_baseline_rate": RECOMMENDATION_POLICY.zero_sale_baseline_rate,
        "recommendation_lookback_days": RECOMMENDATION_POLICY.lookback_days,
        "service_radius_miles": ROUTING_POLICY.service_radius_miles,
        "max_day_loop_miles": ROUTING_POLICY.max_day_loop_miles,
        "max_cover_detour_miles": ROUTING_POLICY.max_cover_detour_miles,
        "day_start": ROUTING_POLICY.day_start.strftime("%H:%M"),
        "average_speed_mph": ROUTING_POLICY.average_speed_mph,
        "minutes_at_stop": ROUTING_POLICY.minutes_at_stop,
        "prospect_radius_miles": ROUTING_POLICY.prospect_radius_miles,
        "near_route_miles": ROUTING_POLICY.near_route_miles,
        "monthly_sales_floors": dict(GRADING_POLICY.thresholds),
        "grade_visit_interval_days": dict(GRADING_POLICY.grade_intervals),
    }
