import math
import random

import pytest

from app.core.constants import HOME_BASE_LAT, HOME_BASE_LON
from app.services import route_prospects
from app.services.route_prospects import detour, prospects_on_the_way

HOME = (HOME_BASE_LAT, HOME_BASE_LON)
MILE_LAT = 1 / 69.0  # one mile north or south, in degrees
MILE_LON = 1 / (69.0 * math.cos(math.radians(HOME_BASE_LAT)))  # one mile east or west
# A loop east of Keel Farms: about 6 miles east to stop 1, about 7 miles
# north to stop 2, then back.
EAST = [(HOME_BASE_LAT, HOME_BASE_LON + 0.1), (HOME_BASE_LAT + 0.1, HOME_BASE_LON + 0.1)]
# Halfway along the road from stop 1 to stop 2.
MID_LAT, MID_LON = HOME_BASE_LAT + 0.05, HOME_BASE_LON + 0.1
# A day heading south.
SOUTH = [(HOME_BASE_LAT - 0.1, HOME_BASE_LON), (HOME_BASE_LAT - 0.2, HOME_BASE_LON)]


def prospect(prospect_id, lat, lon, tier="some_potential", chain=None):
    return {
        "prospect_id": prospect_id,
        "name": f"Prospect {prospect_id}",
        "city": "Lakeland",
        "account_type": "bar",
        "latitude": lat,
        "longitude": lon,
        "tier": tier,
        "chain": chain,
        "reason": "r",
        "next_step": "n",
    }


def test_a_point_on_the_road_costs_nothing_and_one_off_it_costs_the_way_there_and_back():
    points = [HOME, *EAST, HOME]
    on_road, leg = detour(points, MID_LAT, MID_LON)
    assert on_road == pytest.approx(0, abs=0.01)
    assert leg == 1  # between stop 1 and stop 2

    one_mile_off, _ = detour(points, MID_LAT, MID_LON + MILE_LON)
    assert 0 < one_mile_off < 2.0


def test_keeps_prospects_within_the_detour_and_says_where_they_fit():
    found = prospects_on_the_way(
        [
            prospect(1, MID_LAT, MID_LON + 0.2 * MILE_LON),  # beside the road
            prospect(2, MID_LAT, MID_LON + 8 * MILE_LON),  # 8 miles east of it
        ],
        [("east", EAST)],
    )
    assert [p["prospect_id"] for p in found["east"]] == [1]
    assert found["east"][0]["after_stop"] == 1
    # 0.2 mi off a 7 mi road is nearly free: about 0.01 extra miles.
    assert 0 <= found["east"][0]["extra_miles"] <= 0.1


def test_counts_the_drive_out_from_and_back_to_keel_farms():
    found = prospects_on_the_way([prospect(1, HOME_BASE_LAT, HOME_BASE_LON + 0.05)], [("east", EAST)])
    assert found["east"][0]["after_stop"] == 0  # on the way out, before stop 1


def test_offers_each_prospect_on_the_day_it_costs_the_least():
    beside_east = prospect(1, MID_LAT, MID_LON + 0.1 * MILE_LON)
    found = prospects_on_the_way([beside_east], [("south", SOUTH), ("east", EAST)], max_detour=50)
    assert [p["prospect_id"] for p in found["east"]] == [1]
    assert found["south"] == []


def test_ranks_by_prospect_score_then_extra_miles_and_keeps_the_best_three():
    near = MID_LON + 0.1 * MILE_LON
    found = prospects_on_the_way(
        [
            prospect(1, MID_LAT - 0.02, near, tier="low_signal"),
            prospect(2, MID_LAT, MID_LON + 0.5 * MILE_LON, tier="high_potential"),
            prospect(3, MID_LAT - 0.01, near, tier="high_potential"),
            prospect(4, MID_LAT + 0.01, near, tier="high_potential", chain="Publix"),
            prospect(5, MID_LAT + 0.02, near, tier="some_potential"),
        ],
        [("east", EAST)],
    )
    # The chain store Keel Farms is already in first, then the other high
    # potentials closest to the road first; the low signal one doesn't make the cut.
    assert [p["prospect_id"] for p in found["east"]] == [4, 3, 2]


def test_skips_chains_that_buy_at_their_corporate_office():
    found = prospects_on_the_way(
        [prospect(1, MID_LAT, MID_LON, tier="low_signal", chain="Walmart")],
        [("east", EAST)],
    )
    assert found["east"] == []


def test_a_day_without_stops_gets_an_empty_list():
    assert prospects_on_the_way([prospect(1, *HOME)], [("empty", [])]) == {"empty": []}


def test_the_quick_box_check_never_drops_a_prospect_the_full_check_would_keep(monkeypatch):
    """The boxes only skip work: every result must match checking every
    prospect against every leg."""
    rng = random.Random(7)
    days = [
        ("long", [(HOME_BASE_LAT + 0.5, HOME_BASE_LON + 0.4), (HOME_BASE_LAT + 0.55, HOME_BASE_LON + 0.6)]),
        ("short", [(HOME_BASE_LAT - 0.05, HOME_BASE_LON - 0.05), (HOME_BASE_LAT - 0.1, HOME_BASE_LON + 0.02)]),
    ]
    scored = [
        prospect(i, HOME_BASE_LAT + rng.uniform(-0.3, 0.8), HOME_BASE_LON + rng.uniform(-0.3, 0.8))
        for i in range(3000)
    ]
    fast = prospects_on_the_way(scored, days, per_day=10_000)

    everywhere = (-90.0, 90.0, -180.0, 180.0)
    monkeypatch.setattr(route_prospects, "_leg_boxes", lambda points, _: [everywhere] * (len(points) - 1))
    brute = prospects_on_the_way(scored, days, per_day=10_000)

    assert fast == brute
    assert sum(len(v) for v in fast.values()) > 20  # the check had something to compare
