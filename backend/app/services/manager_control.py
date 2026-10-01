"""Feature 5, Manager Control: turning a generate_routes() snapshot into
a persisted, editable RoutePlan a manager can adjust stop-by-stop, then
re-optimize (preserving locked stops) and approve.

generate_routes() (routing.py) stays exactly as-is and fully stateless --
it's still what the initial plan is seeded from, and still what the
read-only Routes tab shows. This module is the only place a route ever
gets written to the database.
"""

from datetime import datetime, timezone

import httpx
from sqlalchemy.orm import Session

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.db.models import Account, PlanStatus, Rep, RoutePlan, RoutePlanStop
from app.services.distance import OSRM_TIMEOUT_SECONDS, is_osrm_available
from app.services.routing import _nearest_neighbor_order, generate_routes


class PlanNotFoundError(Exception):
    """Raised when a route plan id doesn't exist."""


class StopNotFoundError(Exception):
    """Raised when a stop id doesn't exist within the given plan."""


class PlanApprovedError(Exception):
    """Raised when attempting to mutate a plan that's already approved."""


def _get_plan_or_raise(db: Session, plan_id: int) -> RoutePlan:
    plan = db.get(RoutePlan, plan_id)
    if plan is None:
        raise PlanNotFoundError(f"Route plan {plan_id} not found")
    return plan


def _get_stop_or_raise(plan: RoutePlan, stop_id: int) -> RoutePlanStop:
    stop = next((s for s in plan.stops if s.id == stop_id), None)
    if stop is None:
        raise StopNotFoundError(f"Stop {stop_id} not found in plan {plan.id}")
    return stop


def _require_draft(plan: RoutePlan) -> None:
    if plan.status == PlanStatus.APPROVED:
        raise PlanApprovedError("Plan is approved and can no longer be edited.")


def _renumber(rep_stops: list[RoutePlanStop]) -> None:
    for i, stop in enumerate(rep_stops, start=1):
        stop.stop_order = i


def create_plan(db: Session, as_of=None, planning_days: int = 7) -> RoutePlan:
    as_of = as_of or datetime.now(tz=timezone.utc).date()
    routes = generate_routes(db, as_of=as_of, planning_days=planning_days)

    plan = RoutePlan(
        as_of=as_of,
        planning_days=planning_days,
        status=PlanStatus.DRAFT,
        created_at=datetime.now(tz=timezone.utc),
    )
    db.add(plan)
    db.flush()

    reps_by_name = {rep.name: rep for rep in db.query(Rep).all()}
    for rep_name, route in routes.items():
        rep = reps_by_name[rep_name]
        for stop in route["stops"]:
            db.add(
                RoutePlanStop(
                    plan_id=plan.id,
                    rep_id=rep.id,
                    account_id=stop["account_id"],
                    stop_order=stop["stop_order"],
                    locked=False,
                    manually_added=False,
                )
            )

    db.commit()
    db.refresh(plan)
    return plan


def get_plan(db: Session, plan_id: int) -> RoutePlan:
    return _get_plan_or_raise(db, plan_id)


def add_stop(db: Session, plan_id: int, rep_id: int, account_id: int, position: int | None = None) -> RoutePlan:
    plan = _get_plan_or_raise(db, plan_id)
    _require_draft(plan)

    if db.get(Rep, rep_id) is None:
        raise ValueError(f"Rep {rep_id} not found")
    if db.get(Account, account_id) is None:
        raise ValueError(f"Account {account_id} not found")

    rep_stops = sorted((s for s in plan.stops if s.rep_id == rep_id), key=lambda s: s.stop_order)

    new_stop = RoutePlanStop(
        plan_id=plan.id, rep_id=rep_id, account_id=account_id, stop_order=0, locked=False, manually_added=True
    )
    db.add(new_stop)
    db.flush()

    insert_at = len(rep_stops) if position is None else max(0, min(position - 1, len(rep_stops)))
    rep_stops.insert(insert_at, new_stop)
    _renumber(rep_stops)

    db.commit()
    db.refresh(plan)
    return plan


def update_stop(
    db: Session, plan_id: int, stop_id: int, locked: bool | None = None, position: int | None = None
) -> RoutePlan:
    plan = _get_plan_or_raise(db, plan_id)
    _require_draft(plan)
    stop = _get_stop_or_raise(plan, stop_id)

    if locked is not None:
        stop.locked = locked

    if position is not None:
        rep_stops = sorted((s for s in plan.stops if s.rep_id == stop.rep_id), key=lambda s: s.stop_order)
        rep_stops.remove(stop)
        insert_at = max(0, min(position - 1, len(rep_stops)))
        rep_stops.insert(insert_at, stop)
        _renumber(rep_stops)

    db.commit()
    db.refresh(plan)
    return plan


def remove_stop(db: Session, plan_id: int, stop_id: int) -> RoutePlan:
    plan = _get_plan_or_raise(db, plan_id)
    _require_draft(plan)
    stop = _get_stop_or_raise(plan, stop_id)

    rep_id = stop.rep_id
    db.delete(stop)
    db.flush()

    remaining = sorted((s for s in plan.stops if s.rep_id == rep_id and s.id != stop_id), key=lambda s: s.stop_order)
    _renumber(remaining)

    db.commit()
    db.refresh(plan)
    return plan


def _order_segment(
    segment: list[RoutePlanStop], use_osrm: bool, client: httpx.Client | None, start_lat: float, start_lon: float
) -> list[RoutePlanStop]:
    stop_dicts = [{"_stop": s, "latitude": s.account.latitude, "longitude": s.account.longitude} for s in segment]
    ordered = _nearest_neighbor_order(
        stop_dicts, use_osrm, client, start_lat=start_lat, start_lon=start_lon, number_stops=False
    )
    return [d["_stop"] for d in ordered]


def _reoptimize_rep_stops(
    rep_stops: list[RoutePlanStop], use_osrm: bool, client: httpx.Client | None
) -> list[RoutePlanStop]:
    """Locked stops are fixed anchors -- unlocked stops are only re-ordered
    within the segment between two anchors (or before the first / after
    the last), each segment's nearest-neighbor search starting from the
    previous anchor's coordinates (home base for the first segment). This
    keeps every locked stop's position AND presence intact (Specification
    5.2.2) while still meaningfully re-ordering the stops around it,
    rather than one flat pass that could crisscross back past a locked
    stop it already passed.
    """
    merged: list[RoutePlanStop] = []
    pending: list[RoutePlanStop] = []
    start_lat, start_lon = HOME_BASE_LAT, HOME_BASE_LON

    for stop in rep_stops:
        if not stop.locked:
            pending.append(stop)
            continue
        if pending:
            merged.extend(_order_segment(pending, use_osrm, client, start_lat, start_lon))
            pending = []
        merged.append(stop)
        start_lat, start_lon = stop.account.latitude, stop.account.longitude

    if pending:
        merged.extend(_order_segment(pending, use_osrm, client, start_lat, start_lon))

    return merged


def reoptimize_plan(db: Session, plan_id: int) -> RoutePlan:
    plan = _get_plan_or_raise(db, plan_id)
    _require_draft(plan)

    use_osrm = is_osrm_available()
    rep_ids = {s.rep_id for s in plan.stops}

    def _run(client: httpx.Client | None) -> None:
        for rep_id in rep_ids:
            rep_stops = sorted((s for s in plan.stops if s.rep_id == rep_id), key=lambda s: s.stop_order)
            merged = _reoptimize_rep_stops(rep_stops, use_osrm, client)
            _renumber(merged)

    if use_osrm:
        with httpx.Client(timeout=OSRM_TIMEOUT_SECONDS) as client:
            _run(client)
    else:
        _run(None)

    db.commit()
    db.refresh(plan)
    return plan


def approve_plan(db: Session, plan_id: int) -> RoutePlan:
    plan = _get_plan_or_raise(db, plan_id)
    _require_draft(plan)
    plan.status = PlanStatus.APPROVED
    plan.approved_at = datetime.now(tz=timezone.utc)
    db.commit()
    db.refresh(plan)
    return plan


def serialize_plan(plan: RoutePlan) -> dict:
    by_rep: dict[str, list[dict]] = {}
    for stop in sorted(plan.stops, key=lambda s: (s.rep.name, s.stop_order)):
        by_rep.setdefault(stop.rep.name, []).append(
            {
                "stop_id": stop.id,
                "account_id": stop.account_id,
                "account_name": stop.account.name,
                "city": stop.account.city,
                "street_address": stop.account.street_address,
                "latitude": stop.account.latitude,
                "longitude": stop.account.longitude,
                "stop_order": stop.stop_order,
                "locked": stop.locked,
                "manually_added": stop.manually_added,
            }
        )

    return {
        "id": plan.id,
        "as_of": plan.as_of.isoformat(),
        "planning_days": plan.planning_days,
        "status": plan.status.value,
        "created_at": plan.created_at.isoformat(),
        "approved_at": plan.approved_at.isoformat() if plan.approved_at else None,
        "routes": by_rep,
    }
