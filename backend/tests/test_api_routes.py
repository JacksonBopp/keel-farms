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

from datetime import date, timedelta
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
    for weeks_ago in (1, 2, 3):
        db.add(
            Visit(
                account=account,
                rep=rep,
                visit_date=TODAY - timedelta(weeks=weeks_ago),
                sale_amount=150.0,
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


def test_reps_endpoint(client):
    res = client.get("/api/reps")
    assert res.status_code == 200
    data = res.json()
    assert data[0]["name"] == "Test Rep"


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


def test_accounts_override_endpoint_404s_for_a_missing_account(client):
    res = client.patch("/api/accounts/999/override", json={"override_interval_days": 10})
    assert res.status_code == 404


@pytest.mark.parametrize("body", [{"override_weekday": 7}, {"override_interval_days": 0}])
def test_accounts_override_endpoint_rejects_invalid_values(client, body):
    account_id = client.get("/api/recommendations/accounts").json()[0]["account_id"]
    res = client.patch(f"/api/accounts/{account_id}/override", json=body)
    assert res.status_code == 422


def test_plans_full_lifecycle(client):
    create_res = client.post("/api/plans", json={"as_of": TODAY.isoformat(), "planning_days": 30})
    assert create_res.status_code == 200
    plan = create_res.json()
    assert plan["status"] == "draft"
    stop = plan["routes"]["Test Rep"][0]

    get_res = client.get(f"/api/plans/{plan['id']}")
    assert get_res.status_code == 200

    lock_res = client.patch(f"/api/plans/{plan['id']}/stops/{stop['stop_id']}", json={"locked": True})
    assert lock_res.status_code == 200
    assert lock_res.json()["routes"]["Test Rep"][0]["locked"] is True

    reoptimize_res = client.post(f"/api/plans/{plan['id']}/reoptimize")
    assert reoptimize_res.status_code == 200

    approve_res = client.post(f"/api/plans/{plan['id']}/approve")
    assert approve_res.status_code == 200
    assert approve_res.json()["status"] == "approved"

    blocked_res = client.post(f"/api/plans/{plan['id']}/reoptimize")
    assert blocked_res.status_code == 409


def test_plans_endpoint_404s_for_a_missing_plan(client):
    res = client.get("/api/plans/999")
    assert res.status_code == 404


@pytest.mark.parametrize("planning_days", [0])
def test_plans_create_rejects_non_positive_planning_days(client, planning_days):
    res = client.post("/api/plans", json={"planning_days": planning_days})
    assert res.status_code == 422


def test_plans_add_stop(client):
    create_res = client.post("/api/plans", json={"as_of": TODAY.isoformat(), "planning_days": 30})
    plan = create_res.json()

    add_res = client.post(f"/api/plans/{plan['id']}/stops", json={"rep_id": 1, "account_id": 1, "position": 1})
    assert add_res.status_code == 200
    stops = add_res.json()["routes"]["Test Rep"]
    assert any(s["manually_added"] for s in stops)


def test_plans_add_stop_404s_for_an_unknown_rep(client):
    create_res = client.post("/api/plans", json={"as_of": TODAY.isoformat(), "planning_days": 30})
    plan = create_res.json()

    res = client.post(f"/api/plans/{plan['id']}/stops", json={"rep_id": 999, "account_id": 1})
    assert res.status_code == 422


def test_plans_remove_stop(client):
    create_res = client.post("/api/plans", json={"as_of": TODAY.isoformat(), "planning_days": 30})
    plan = create_res.json()
    stop_id = plan["routes"]["Test Rep"][0]["stop_id"]

    remove_res = client.delete(f"/api/plans/{plan['id']}/stops/{stop_id}")
    assert remove_res.status_code == 200
    assert "Test Rep" not in remove_res.json()["routes"]


def test_plans_remove_stop_404s_for_an_unknown_stop(client):
    create_res = client.post("/api/plans", json={"as_of": TODAY.isoformat(), "planning_days": 30})
    plan = create_res.json()

    res = client.delete(f"/api/plans/{plan['id']}/stops/999")
    assert res.status_code == 404
