"""SQL injection: text a manager types is stored and searched as text.

Every query goes through SQLAlchemy, which sends values as bound
parameters, never as part of the SQL. These tests send classic injection
strings through each endpoint that takes free text and check that the
request behaves normally, the text comes back exactly as typed, and every
table and row is still there. They fail if anyone later builds SQL out
of user input by hand.
"""

from datetime import date
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base, get_db
from app.db.models import Account, AccountType, Rep, RepRole, Visit
from app.main import app

PAYLOADS = [
    "'; DROP TABLE accounts; --",
    "' OR '1'='1",
    "Robert'); DROP TABLE reps; --",
    '" OR ""="',
    "1; DELETE FROM visits",
    "x' UNION SELECT name, name FROM sqlite_master --",
]


@pytest.fixture()
def env():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session_local = sessionmaker(bind=engine)

    def override_get_db():
        db = session_local()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    db = session_local()
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    account = Account(
        name="Test Account", account_type=AccountType.LIQUOR_STORE, city="Plant City",
        latitude=28.0, longitude=-82.1, rep=rep,
    )
    db.add_all([rep, account])
    db.flush()
    db.add(Visit(account=account, rep=rep, visit_date=date(2026, 9, 1), sale_amount=100.0))
    db.commit()
    rep_id = rep.id
    db.close()

    try:
        yield {"client": TestClient(app), "engine": engine, "session_local": session_local, "rep_id": rep_id}
    finally:
        app.dependency_overrides.clear()


def _counts(env) -> dict:
    db = env["session_local"]()
    try:
        return {
            "tables": sorted(inspect(env["engine"]).get_table_names()),
            "accounts": db.query(Account).count(),
            "reps": db.query(Rep).count(),
            "visits": db.query(Visit).count(),
        }
    finally:
        db.close()


@pytest.mark.parametrize("payload", PAYLOADS)
def test_an_account_created_with_an_injection_string_stores_it_as_text(env, payload):
    before = _counts(env)

    res = env["client"].post(
        "/api/accounts",
        json={
            "name": payload, "account_type": "liquor_store", "city": payload,
            "street_address": payload, "rep_id": env["rep_id"],
        },
    )

    assert res.status_code == 200
    after = _counts(env)
    assert after["tables"] == before["tables"]
    assert (after["accounts"], after["reps"], after["visits"]) == (
        before["accounts"] + 1, before["reps"], before["visits"],
    )
    names = [a["name"] for a in env["client"].get("/api/accounts").json()]
    assert sorted(names) == sorted(["Test Account", payload])


@pytest.mark.parametrize("payload", PAYLOADS)
def test_a_rep_created_or_renamed_with_an_injection_string_stores_it_as_text(env, payload):
    before = _counts(env)
    client = env["client"]

    created = client.post("/api/reps", json={"name": payload})
    renamed = client.patch(f"/api/reps/{env['rep_id']}", json={"name": payload + " 2"})

    assert (created.status_code, renamed.status_code) == (200, 200)
    after = _counts(env)
    assert after["tables"] == before["tables"]
    assert (after["accounts"], after["reps"], after["visits"]) == (
        before["accounts"], before["reps"] + 1, before["visits"],
    )
    names = sorted(r["name"] for r in client.get("/api/reps").json())
    assert names == sorted([payload, payload + " 2"])


@pytest.mark.parametrize("payload", PAYLOADS)
def test_an_injection_string_as_an_agent_code_is_refused_and_changes_nothing(env, payload):
    # Agent codes are digits only, so the check refuses it before any query.
    before = _counts(env)

    res = env["client"].post("/api/reps", json={"name": "New Rep", "agent_code": payload})

    assert res.status_code == 422
    assert _counts(env) == before


@pytest.mark.parametrize("payload", PAYLOADS)
def test_an_assistant_question_or_rep_filter_with_an_injection_string_changes_nothing(env, payload):
    before = _counts(env)
    reply = MagicMock()
    reply.json.return_value = {"response": "Nothing urgent."}
    reply.raise_for_status.return_value = None

    with patch("app.services.chat.httpx.Client") as client_cls:
        client_cls.return_value.__enter__.return_value.post.return_value = reply
        res = env["client"].get("/api/chat/summary", params={"question": payload, "rep": payload})

    assert res.status_code == 200
    assert res.json()["question"] == payload
    assert _counts(env) == before


@pytest.mark.parametrize("path", [
    "/api/accounts/1 OR 1=1/grade-history",
    "/api/accounts/1;DROP TABLE accounts/grade-history",
    "/api/plans/1 OR 1=1",
])
def test_an_injection_string_in_an_id_is_refused_before_it_reaches_the_database(env, path):
    before = _counts(env)

    res = env["client"].get(path)

    assert res.status_code == 422
    assert _counts(env) == before
