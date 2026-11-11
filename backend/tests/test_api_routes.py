"""HTTP-level tests for every route in app/api/routes/.

Every other test file in this suite calls a service function directly
(e.g. `recommend_daily_assignments(db, ...)`), never through FastAPI
itself -- so a broken route path, a wrong Query bound, or a dependency
wiring mistake in main.py/the route modules would pass the whole suite
undetected. These tests go through the real app + TestClient instead,
with an in-memory SQLite session swapped in for `get_db` (same approach
as every other test file's `db_session` fixture, just wired through
FastAPI's dependency_overrides instead of called directly).
"""

from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base, get_db
from app.db.models import Account, AccountType, Prospect, Rep, RepRole, Visit
from app.main import app

TODAY = date(2026, 9, 3)


@pytest.fixture()
def client():
    # StaticPool so every connection (the seed setup below, and each
    # request's own get_db-overridden session) shares the same in-memory
    # database -- plain sqlite:///:memory: gives each new connection its
    # own empty database, which is fine for the rest of this suite's
    # single-session fixtures but breaks here where the seed data and the
    # request handler use separate sessions.
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    TestingSessionLocal = sessionmaker(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    db = TestingSessionLocal()
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db.add(rep)
    db.flush()
    account = Account(
        name="Test Account",
        account_type=AccountType.LIQUOR_STORE,
        city="Plant City",
        latitude=28.0,
        longitude=-82.1,
        rep=rep,
    )
    db.add(account)
    db.flush()
    # First visited ~5 months ago with no order: past the first 60 days (a new
    # account is graded TBD) and with a full grading window.
    db.add(Visit(account=account, rep=rep, visit_date=TODAY - timedelta(days=149), sale_amount=0.0))
    for weeks_ago in (1, 2, 3):
        db.add(
            Visit(
                account=account,
                rep=rep,
                visit_date=TODAY - timedelta(weeks=weeks_ago),
                sale_amount=700.0,
                dwell_minutes=15,
            )
        )
    db.add(
        Prospect(
            name="Test Prospect",
            account_type=AccountType.RESTAURANT,
            city="Dover",
            latitude=28.05,
            longitude=-82.15,
        )
    )
    db.commit()
    db.close()

    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_health_endpoint(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_recommendations_endpoint(client):
    res = client.get("/api/recommendations/accounts")
    assert res.status_code == 200
    data = res.json()
    assert len(data) == 1
    assert data[0]["account_name"] == "Test Account"
    # Regression guard for the API contract, not just the service function.
    assert "recommended_visit_interval_days" in data[0]
    assert "next_visit_due" in data[0]


@pytest.mark.parametrize("lookback_days", [0, 366])
def test_recommendations_endpoint_rejects_out_of_range_lookback_days(client, lookback_days):
    res = client.get(f"/api/recommendations/accounts?lookback_days={lookback_days}")
    assert res.status_code == 422


def test_routes_endpoint(client):
    res = client.get("/api/routes?planning_days=30")
    assert res.status_code == 200
    data = res.json()
    assert "Test Rep" in data
    assert "stops" in data["Test Rep"]
    assert "route_geometry" in data["Test Rep"]


@pytest.mark.parametrize("planning_days", [0, 91])
def test_routes_endpoint_rejects_out_of_range_planning_days(client, planning_days):
    res = client.get(f"/api/routes?planning_days={planning_days}")
    assert res.status_code == 422


def test_prospects_endpoint(client):
    res = client.get("/api/prospects")
    assert res.status_code == 200
    data = res.json()
    assert len(data) == 1
    assert data[0]["name"] == "Test Prospect"


def test_prospects_on_the_way_endpoint(client):
    # The fixture's prospect (28.05, -82.15) sits beside a day driving from
    # Keel Farms to a stop just north of it; a day far to the south passes nowhere near.
    res = client.post(
        "/api/prospects/on-the-way",
        json={"days": [{"key": "north", "stops": [[28.08, -82.15]]}, {"key": "south", "stops": [[27.5, -82.15]]}]},
    )
    assert res.status_code == 200
    data = res.json()
    assert [p["name"] for p in data["north"]] == ["Test Prospect"]
    assert data["north"][0]["after_stop"] in (0, 1)
    assert data["north"][0]["extra_miles"] <= 2.0
    assert data["south"] == []


def test_prospects_on_the_way_rejects_oversized_requests(client):
    too_many_days = {"days": [{"key": str(i), "stops": []} for i in range(61)]}
    assert client.post("/api/prospects/on-the-way", json=too_many_days).status_code == 422
    too_many_stops = {"days": [{"key": "d", "stops": [[28.0, -82.0]] * 61}]}
    assert client.post("/api/prospects/on-the-way", json=too_many_stops).status_code == 422


def test_reps_endpoint(client):
    res = client.get("/api/reps")
    assert res.status_code == 200
    data = res.json()
    assert data[0]["name"] == "Test Rep"


def test_renaming_a_rep_shows_on_its_accounts_and_recommendations(client):
    rep_id = client.get("/api/reps").json()[0]["id"]

    res = client.patch(f"/api/reps/{rep_id}", json={"name": "Dana", "role": "sales_upsell"})

    assert res.status_code == 200
    assert (res.json()["name"], res.json()["role"], res.json()["hire_date"]) == ("Dana", "sales_upsell", "2020-01-01")
    assert {a["rep_name"] for a in client.get("/api/accounts").json()} == {"Dana"}
    assert {a["rep_name"] for a in client.get("/api/recommendations/accounts").json()} == {"Dana"}


def test_a_manager_marks_a_rep_off_and_back_on(client):
    """S-3.10: days off are listed with the rep (upcoming ones only) and
    marking the same day twice changes nothing."""
    rep_id = client.get("/api/reps").json()[0]["id"]
    later = (datetime.now(tz=timezone.utc).date() + timedelta(days=10)).isoformat()
    earlier = (datetime.now(tz=timezone.utc).date() - timedelta(days=10)).isoformat()

    assert client.put(f"/api/reps/{rep_id}/days-off/{later}").json()["days_off"] == [later]
    assert client.put(f"/api/reps/{rep_id}/days-off/{later}").json()["days_off"] == [later]
    client.put(f"/api/reps/{rep_id}/days-off/{earlier}")
    assert client.get("/api/reps").json()[0]["days_off"] == [later]  # the past one isn't listed

    assert client.delete(f"/api/reps/{rep_id}/days-off/{later}").json()["days_off"] == []
    assert client.put(f"/api/reps/999/days-off/{later}").status_code == 404
    assert client.put(f"/api/reps/{rep_id}/days-off/not-a-date").status_code == 422


def test_a_rep_can_be_added_with_an_agent_code(client):
    res = client.post("/api/reps", json={"name": "New Hire", "agent_code": "5"})

    assert res.status_code == 200
    body = res.json()
    assert (body["agent_code"], body["role"], body["is_active"], body["needs_review"]) == ("0005", None, True, False)
    assert "New Hire" in {r["name"] for r in client.get("/api/reps").json()}


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"name": "  "}, 422),
        ({"name": "test rep"}, 409),  # same name as "Test Rep", ignoring case
        ({"name": "X", "agent_code": "12345"}, 422),
        ({"name": "X", "agent_code": "00a1"}, 422),
        ({"name": "X", "role": "manager"}, 422),
    ],
)
def test_adding_a_rep_rejects_invalid_values(client, body, status):
    assert client.post("/api/reps", json=body).status_code == status


def test_an_agent_code_belongs_to_one_rep(client):
    client.post("/api/reps", json={"name": "First", "agent_code": "0007"})

    assert client.post("/api/reps", json={"name": "Second", "agent_code": "7"}).status_code == 409


def test_an_agent_code_can_be_set_once_but_not_changed(client):
    rep_id = client.get("/api/reps").json()[0]["id"]

    assert client.patch(f"/api/reps/{rep_id}", json={"agent_code": "0006"}).json()["agent_code"] == "0006"
    assert client.patch(f"/api/reps/{rep_id}", json={"agent_code": "6"}).status_code == 200  # same code
    res = client.patch(f"/api/reps/{rep_id}", json={"agent_code": "0008"})
    assert res.status_code == 409
    assert client.get("/api/reps").json()[0]["agent_code"] == "0006"


def test_a_rep_can_be_marked_as_left_and_role_cleared(client):
    rep_id = client.get("/api/reps").json()[0]["id"]

    body = client.patch(f"/api/reps/{rep_id}", json={"is_active": False, "role": None}).json()

    assert (body["is_active"], body["role"], body["name"]) == (False, None, "Test Rep")


def test_editing_a_missing_rep_is_a_404(client):
    assert client.patch("/api/reps/999", json={"name": "Nobody"}).status_code == 404


def test_reps_performance_endpoint(client):
    res = client.get("/api/reps/performance")
    assert res.status_code == 200
    data = res.json()
    assert data[0]["rep_name"] == "Test Rep"


def test_activations_endpoint(client):
    res = client.get("/api/activations")
    assert res.status_code == 200
    assert isinstance(res.json(), list)


def test_chat_summary_endpoint_success(client):
    mock_response = MagicMock()
    mock_response.json.return_value = {"response": "Everything looks fine."}
    mock_response.raise_for_status.return_value = None

    with patch("app.services.chat.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.post.return_value = mock_response

        res = client.get("/api/chat/summary")

    assert res.status_code == 200
    assert res.json()["answer"] == "Everything looks fine."


def test_chat_summary_endpoint_returns_503_when_ollama_unreachable(client):
    with patch("app.services.chat.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.post.side_effect = httpx.ConnectError("connection refused")

        res = client.get("/api/chat/summary")

    assert res.status_code == 503
    assert "Ollama" in res.json()["detail"]


@pytest.mark.parametrize("lookback_days", [0, 366])
def test_chat_summary_endpoint_rejects_out_of_range_lookback_days(client, lookback_days):
    res = client.get(f"/api/chat/summary?lookback_days={lookback_days}")
    assert res.status_code == 422


def test_data_sources_crud_lifecycle(client):
    create_res = client.post("/api/data-sources", json={"name": "Florida ABT Feed", "kind": "florida_abt"})
    assert create_res.status_code == 201
    source = create_res.json()
    assert source["enabled"] is True
    assert source["last_refreshed_at"] is None

    list_res = client.get("/api/data-sources")
    assert list_res.status_code == 200
    assert len(list_res.json()) == 1

    disable_res = client.patch(f"/api/data-sources/{source['id']}", json={"enabled": False})
    assert disable_res.status_code == 200
    assert disable_res.json()["enabled"] is False

    delete_res = client.delete(f"/api/data-sources/{source['id']}")
    assert delete_res.status_code == 204
    assert client.get("/api/data-sources").json() == []


def test_data_sources_rejects_invalid_kind(client):
    res = client.post("/api/data-sources", json={"name": "Mystery Source", "kind": "not_a_real_kind"})
    assert res.status_code == 422


def test_data_sources_404_on_unknown_id(client):
    assert client.delete("/api/data-sources/999").status_code == 404
    assert client.patch("/api/data-sources/999", json={"enabled": False}).status_code == 404
    assert client.post("/api/data-sources/999/refresh").status_code == 404
    assert client.post("/api/data-sources/999/upload", json={"content": "a,b\n1,2"}).status_code == 404


def test_data_sources_refresh_rejects_a_disabled_source(client):
    create_res = client.post("/api/data-sources", json={"name": "CSV Import", "kind": "csv_upload"})
    source_id = create_res.json()["id"]
    client.patch(f"/api/data-sources/{source_id}", json={"enabled": False})

    res = client.post(f"/api/data-sources/{source_id}/refresh")

    assert res.status_code == 400


def test_data_sources_upload_then_refresh_csv(client):
    create_res = client.post("/api/data-sources", json={"name": "CSV Import", "kind": "csv_upload"})
    source_id = create_res.json()["id"]

    upload_res = client.post(
        f"/api/data-sources/{source_id}/upload",
        json={"content": "name,account_type,city,latitude,longitude\nTest Store,liquor_store,Dover,28.05,-82.15\n"},
    )
    assert upload_res.status_code == 200
    assert upload_res.json()["has_uploaded_file"] is True

    refresh_res = client.post(f"/api/data-sources/{source_id}/refresh")
    assert refresh_res.status_code == 200
    body = refresh_res.json()
    assert body["stats"]["created"] == 1
    assert body["source"]["last_refresh_status"] == "success"

    prospects_res = client.get("/api/prospects")
    assert any(p["name"] == "Test Store" for p in prospects_res.json())


def test_data_sources_upload_rejects_wrong_kind(client):
    create_res = client.post("/api/data-sources", json={"name": "Florida ABT Feed", "kind": "florida_abt"})
    source_id = create_res.json()["id"]

    res = client.post(f"/api/data-sources/{source_id}/upload", json={"content": "a,b\n1,2"})

    assert res.status_code == 400


def test_route_import_upload_previews_and_applies_standard_csv(client):
    content = "Account Name,Address,Suggested Service Frequency,Rep\nNew Route Store,1 Example St,Weekly,Avery\n"
    # The sheet's Rep entry is matched to a rep already on the Reps screen.
    assert client.post("/api/reps", json={"name": "Avery"}).status_code == 200

    preview = client.post(
        "/api/route-import/preview",
        json={"filename": "routes.csv", "content": content},
    )
    assert preview.status_code == 200
    assert preview.json()["requires_approval"] is False
    assert preview.json()["change_summary"]["new_accounts"] == 1
    assert preview.json()["change_summary"]["new_account_details"] == [
        "New Route Store: address: 1 Example St; rep: Avery; frequency: Weekly"
    ]

    apply = client.post(
        "/api/route-import/apply",
        json={"filename": "routes.csv", "content": content},
    )
    assert apply.status_code == 409

    approved = client.post(
        "/api/route-import/apply",
        json={"filename": "routes.csv", "content": content, "approve": True},
    )
    assert approved.status_code == 200
    assert approved.json()["stats"]["created"] == 1
    assert approved.json()["stats"]["review_rows"] == 0


def test_route_import_blocks_format_change_until_manager_approves(client):
    content = "Customer Name,Address,Service Frequency,Representative,New Column\nNew Route Store,1 Example St,Weekly,Avery,ignored\n"

    preview = client.post(
        "/api/route-import/preview",
        json={"filename": "changed-routes.csv", "content": content},
    )
    assert preview.status_code == 200
    assert preview.json()["requires_approval"] is True
    assert preview.json()["unknown_columns"] == ["New Column"]

    blocked = client.post(
        "/api/route-import/apply",
        json={"filename": "changed-routes.csv", "content": content},
    )
    assert blocked.status_code == 409

    approved = client.post(
        "/api/route-import/apply",
        json={"filename": "changed-routes.csv", "content": content, "approve": True},
    )
    assert approved.status_code == 200
    assert approved.json()["stats"]["created"] == 1


def test_accounts_override_endpoint_updates_and_is_reflected_in_recommendations(client):
    account_id = client.get("/api/recommendations/accounts").json()[0]["account_id"]

    res = client.patch(
        f"/api/accounts/{account_id}/override",
        json={"override_interval_days": 21, "override_weekday": 2},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["override_interval_days"] == 21
    assert body["override_weekday"] == 2
    # Never implied as load-bearing on route ordering -- see
    # resolve_visit_interval_days's docstring.
    assert body["override_weekday_enforced"] is False

    updated = client.get("/api/recommendations/accounts").json()[0]
    assert updated["effective_interval_days"] == 21
    assert updated["recommended_visit_interval_days"] == 21


def test_accounts_receiving_hours_are_set_listed_and_cleared(client):
    """S-3.11: a manager records when a store takes visits."""
    account_id = client.get("/api/accounts").json()[0]["id"]

    res = client.patch(
        f"/api/accounts/{account_id}/receiving",
        json={"blocked_weekdays": [4, 0, 0], "receiving_start": "09:00", "receiving_end": "14:30"},
    )
    assert res.status_code == 200
    assert res.json() == {
        "account_id": account_id, "blocked_weekdays": [0, 4], "receiving_start": "09:00", "receiving_end": "14:30",
    }
    listed = client.get("/api/accounts").json()[0]
    assert (listed["blocked_weekdays"], listed["receiving_end"]) == ([0, 4], "14:30")

    cleared = client.patch(f"/api/accounts/{account_id}/receiving", json={}).json()
    assert (cleared["blocked_weekdays"], cleared["receiving_start"]) == ([], None)


@pytest.mark.parametrize(
    "body",
    [{"blocked_weekdays": [7]}, {"receiving_start": "14:00", "receiving_end": "09:00"}, {"receiving_start": "noon"}],
)
def test_accounts_receiving_hours_reject_invalid_values(client, body):
    account_id = client.get("/api/accounts").json()[0]["id"]
    assert client.patch(f"/api/accounts/{account_id}/receiving", json=body).status_code == 422
    assert client.patch("/api/accounts/9999/receiving", json={}).status_code == 404


def test_accounts_override_endpoint_404s_for_a_missing_account(client):
    res = client.patch("/api/accounts/999/override", json={"override_interval_days": 10})
    assert res.status_code == 404


@pytest.mark.parametrize("body", [{"override_weekday": 7}, {"override_interval_days": 0}])
def test_accounts_override_endpoint_rejects_invalid_values(client, body):
    account_id = client.get("/api/recommendations/accounts").json()[0]["account_id"]
    res = client.patch(f"/api/accounts/{account_id}/override", json=body)
    assert res.status_code == 422


def test_accounts_override_endpoint_rejects_an_invalid_grade(client):
    account_id = client.get("/api/recommendations/accounts").json()[0]["account_id"]
    res = client.patch(f"/api/accounts/{account_id}/override", json={"override_grade": "Z"})
    assert res.status_code == 422


def test_accounts_override_endpoint_pins_a_grade(client):
    account_id = client.get("/api/recommendations/accounts").json()[0]["account_id"]

    res = client.patch(f"/api/accounts/{account_id}/override", json={"override_grade": "A"})
    assert res.status_code == 200
    assert res.json()["override_grade"] == "A"

    updated = client.get("/api/recommendations/accounts").json()[0]
    assert updated["grade"] == "A"
    assert updated["grade_action"] == "Grow"


# --- Accounts tab (manual add/deactivate) ----------------------------------


def test_list_accounts_includes_grade_and_status(client):
    accounts = client.get("/api/accounts").json()
    assert len(accounts) == 1
    account = accounts[0]
    assert account["name"] == "Test Account"
    assert account["is_active"] is True
    assert account["grade"] is not None
    assert "created_at" in account and "updated_at" in account


def test_create_account_appears_in_the_list_and_is_active(client):
    rep_id = client.get("/api/reps").json()[0]["id"]

    res = client.post(
        "/api/accounts",
        json={"name": "New Spot", "account_type": "bar", "city": "Dover", "rep_id": rep_id},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["name"] == "New Spot"
    assert body["is_active"] is True
    assert body["rep_id"] == rep_id

    names = {a["name"] for a in client.get("/api/accounts").json()}
    assert "New Spot" in names


def test_create_account_rejects_an_unknown_rep(client):
    res = client.post(
        "/api/accounts",
        json={"name": "New Spot", "account_type": "bar", "city": "Dover", "rep_id": 999},
    )
    assert res.status_code == 422


def test_deactivating_an_account_hides_it_from_recommendations_but_not_accounts(client):
    account_id = client.get("/api/recommendations/accounts").json()[0]["account_id"]

    res = client.patch(f"/api/accounts/{account_id}/status", json={"is_active": False})
    assert res.status_code == 200
    assert res.json()["is_active"] is False

    assert client.get("/api/recommendations/accounts").json() == []
    still_listed = next(a for a in client.get("/api/accounts").json() if a["id"] == account_id)
    assert still_listed["is_active"] is False

    reactivated = client.patch(f"/api/accounts/{account_id}/status", json={"is_active": True})
    assert reactivated.json()["is_active"] is True
    assert len(client.get("/api/recommendations/accounts").json()) == 1


def test_status_endpoint_404s_for_a_missing_account(client):
    res = client.patch("/api/accounts/999/status", json={"is_active": False})
    assert res.status_code == 404


# --- Weekly route plans ----------------------------------------------------
# TODAY (2026-09-03) is a Thursday; its week starts Monday 2026-08-31. The
# fixture's account has $2,100 over the last 3 weeks ($700/stop) -- grade A,
# weekly cadence -- last visited 2026-08-27, so it's due 2026-09-03, inside
# that week.

WEEK_START = "2026-08-31"


@pytest.fixture()
def plans_client(client):
    with (
        patch("app.services.manager_control._today", return_value=TODAY),
        patch("app.services.routing.is_osrm_available", return_value=False),
        patch("app.services.manager_control.is_osrm_available", return_value=False),
    ):
        yield client


def _open_this_week(client) -> dict:
    res = client.post("/api/plans/week", json={})
    assert res.status_code == 200
    return res.json()


def test_plans_open_week_creates_then_returns_the_same_plan(plans_client):
    plan = _open_this_week(plans_client)
    assert plan["week_start"] == WEEK_START
    assert plan["status"] == "draft"
    assert plan["editable"] is True
    assert [s["account_name"] for s in plan["routes"]["Test Rep"]] == ["Test Account"]
    assert plan["totals"]["overall"]["stops"] == 1

    again = plans_client.post("/api/plans/week", json={"day": "2026-09-06"}).json()
    assert again["id"] == plan["id"]

    assert plans_client.get(f"/api/plans/{plan['id']}").json()["id"] == plan["id"]


def test_plans_review_compares_the_plan_with_logged_visits(plans_client):
    plan = _open_this_week(plans_client)

    res = plans_client.get(f"/api/plans/{plan['id']}/review")

    assert res.status_code == 200
    review = res.json()
    # The fixture's visits end 2026-08-27, before this week starts.
    assert (review["coverage"], review["data_through"]) == ("none", "2026-08-27")
    assert review["overall"]["planned"] == 1
    assert [s["account_name"] for s in review["not_visited"]] == ["Test Account"]
    assert plans_client.get("/api/plans/9999/review").status_code == 404


def test_plans_open_week_rejects_past_and_too_far_ahead_weeks(plans_client):
    assert plans_client.post("/api/plans/week", json={"day": "2026-08-20"}).status_code == 404
    assert plans_client.post("/api/plans/week", json={"day": "2026-09-21"}).status_code == 422
    assert plans_client.post("/api/plans/week", json={"day": "2026-09-14"}).status_code == 200


def test_plans_weeks_lists_this_week_and_the_two_ahead(plans_client):
    plan = _open_this_week(plans_client)

    weeks = plans_client.get("/api/plans/weeks").json()

    assert [w["week_start"] for w in weeks] == [WEEK_START, "2026-09-07", "2026-09-14"]
    assert weeks[0]["plan_id"] == plan["id"]
    assert weeks[0]["is_current"] is True


def test_plans_suggestion_for_a_week(plans_client):
    res = plans_client.get("/api/plans/suggestion")
    assert res.status_code == 200
    body = res.json()
    assert body["week_start"] == WEEK_START
    assert [s["account_name"] for s in body["routes"]["Test Rep"]] == ["Test Account"]
    assert body["totals"]["overall"]["stops"] == 1

    assert plans_client.get("/api/plans/suggestion?day=2026-09-14").status_code == 200
    assert plans_client.get("/api/plans/suggestion?day=2026-09-21").status_code == 422
    assert plans_client.get("/api/plans/suggestion?day=2026-08-20").status_code == 422


def test_plans_full_lifecycle(plans_client):
    plan = _open_this_week(plans_client)
    stop = plan["routes"]["Test Rep"][0]
    url = f"/api/plans/{plan['id']}"

    assert stop["activity_type"] == "sales_visit"
    labeled = plans_client.patch(f"{url}/stops/{stop['stop_id']}", json={"activity_type": "delivery"})
    assert labeled.status_code == 200
    assert labeled.json()["routes"]["Test Rep"][0]["activity_type"] == "delivery"
    assert plans_client.patch(f"{url}/stops/{stop['stop_id']}", json={"activity_type": "party"}).status_code == 422

    lock_res = plans_client.patch(f"{url}/stops/{stop['stop_id']}", json={"locked": True})
    assert lock_res.status_code == 200
    assert lock_res.json()["routes"]["Test Rep"][0]["locked"] is True

    # A locked stop can't be moved or removed until it's unlocked.
    locked_delete = plans_client.delete(f"{url}/stops/{stop['stop_id']}")
    assert locked_delete.status_code == 409
    assert "unlock it" in locked_delete.json()["detail"]
    assert plans_client.patch(f"{url}/stops/{stop['stop_id']}", json={"position": 2}).status_code == 409

    assert plans_client.post(f"{url}/reoptimize").status_code == 200

    approve_res = plans_client.post(f"{url}/approve")
    assert approve_res.status_code == 200
    assert approve_res.json()["status"] == "approved"
    assert approve_res.json()["editable"] is False

    assert plans_client.post(f"{url}/reoptimize").status_code == 409

    reopen_res = plans_client.post(f"{url}/reopen")
    assert reopen_res.status_code == 200
    assert reopen_res.json()["status"] == "draft"

    assert plans_client.post(f"{url}/reopen").status_code == 422


def test_plans_remove_then_restore_a_stop(plans_client):
    plan = _open_this_week(plans_client)
    stop_id = plan["routes"]["Test Rep"][0]["stop_id"]
    url = f"/api/plans/{plan['id']}"

    removed = plans_client.delete(f"{url}/stops/{stop_id}").json()
    assert "Test Rep" not in removed["routes"]
    assert [s["stop_id"] for s in removed["removed_stops"]] == [stop_id]
    assert removed["changes"]["removed"] == 1

    restored = plans_client.post(f"{url}/stops/{stop_id}/restore").json()
    assert restored["routes"]["Test Rep"][0]["stop_id"] == stop_id
    assert restored["removed_stops"] == []


def test_plans_add_stop_rejects_duplicates_and_unknown_reps(plans_client):
    plan = _open_this_week(plans_client)
    url = f"/api/plans/{plan['id']}/stops"

    assert plans_client.post(url, json={"rep_id": 1, "account_id": 1}).status_code == 422
    assert plans_client.post(url, json={"rep_id": 999, "account_id": 1}).status_code == 422


def test_plans_reset_rebuilds_from_the_suggestion(plans_client):
    plan = _open_this_week(plans_client)
    stop_id = plan["routes"]["Test Rep"][0]["stop_id"]
    plans_client.delete(f"/api/plans/{plan['id']}/stops/{stop_id}")

    reset = plans_client.post(f"/api/plans/{plan['id']}/reset").json()

    assert [s["account_name"] for s in reset["routes"]["Test Rep"]] == ["Test Account"]
    assert reset["changes"] == {"added": 0, "removed": 0, "moved": 0}


def test_plans_past_week_is_read_only(plans_client):
    plan = _open_this_week(plans_client)

    with patch("app.services.manager_control._today", return_value=TODAY + timedelta(weeks=1)):
        res = plans_client.post(f"/api/plans/{plan['id']}/reoptimize")
        body = plans_client.get(f"/api/plans/{plan['id']}").json()

    assert res.status_code == 409
    assert body["is_past"] is True
    assert body["editable"] is False


def test_plans_endpoint_404s_for_a_missing_plan_or_stop(plans_client):
    assert plans_client.get("/api/plans/999").status_code == 404

    plan = _open_this_week(plans_client)
    assert plans_client.delete(f"/api/plans/{plan['id']}/stops/999").status_code == 404
    assert plans_client.post(f"/api/plans/{plan['id']}/stops/999/restore").status_code == 404


def test_the_old_plan_tab_route_is_gone(plans_client):
    # Weeks are opened with POST /api/plans/week; the old Plan tab's
    # POST /api/plans was removed with that tab.
    assert plans_client.post("/api/plans", json={"as_of": TODAY.isoformat()}).status_code == 404
    assert "planning_days" not in _open_this_week(plans_client)


def test_account_records_show_the_route_sheet_grade_as_dated_history(client):
    from app.db.models import RouteSnapshot

    db = next(app.dependency_overrides[get_db]())
    account = db.query(Account).one()
    db.add(RouteSnapshot(account=account, source_file="sheet.csv", source_grade="D",
                         imported_at=datetime(2026, 7, 23, 12, 0, tzinfo=timezone.utc)))
    db.commit()

    (record,) = client.get("/api/accounts").json()

    assert (record["sheet_grade"], record["sheet_grade_date"]) == ("D", "2026-07-23")
    assert record["grade"] == "A"  # the grade still comes from its visits
