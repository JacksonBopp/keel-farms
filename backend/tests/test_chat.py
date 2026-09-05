from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import Account, AccountType, Rep, RepRole, Visit
from app.services.chat import _build_context, generate_summary

TODAY = date(2026, 9, 3)


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _seed_zero_sale_account(db):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    account = Account(
        name="Zero Sale Store",
        account_type=AccountType.LIQUOR_STORE,
        city="Plant City",
        latitude=28.0,
        longitude=-82.1,
        rep=rep,
    )
    db.add_all([rep, account])
    db.flush()
    for weeks_ago in (1, 2, 3):
        db.add(
            Visit(
                account=account,
                rep=rep,
                visit_date=TODAY - timedelta(weeks=weeks_ago),
                sale_amount=0.0,
                dwell_minutes=10,
            )
        )
    db.commit()


def test_build_context_includes_review_accounts(db_session):
    _seed_zero_sale_account(db_session)

    context = _build_context(db_session, as_of=TODAY)

    assert "Accounts flagged for review (chronic zero-sale): 1" in context
    assert "Zero Sale Store" in context


def test_build_context_handles_no_data(db_session):
    context = _build_context(db_session, as_of=TODAY)

    assert "Total active accounts: 0" in context


def test_build_context_disambiguates_example_list_from_total_count(db_session):
    # Regression test: a small local model, asked "how many accounts
    # need review?", answered "5" instead of the real total (25) --
    # it read the length of the truncated example list and mistook
    # it for the total. The context must state the real total right
    # next to the example list, not just once earlier in the summary,
    # or a model that only attends to nearby text gets this wrong.
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    db_session.add(rep)
    db_session.flush()
    for i in range(7):
        account = Account(
            name=f"Zero Sale Store {i}",
            account_type=AccountType.LIQUOR_STORE,
            city="Plant City",
            latitude=28.0,
            longitude=-82.1,
            rep=rep,
        )
        db_session.add(account)
        db_session.flush()
        for weeks_ago in (1, 2, 3):
            db_session.add(
                Visit(
                    account=account,
                    rep=rep,
                    visit_date=TODAY - timedelta(weeks=weeks_ago),
                    sale_amount=0.0,
                    dwell_minutes=10,
                )
            )
    db_session.commit()

    context = _build_context(db_session, as_of=TODAY)

    assert "Accounts flagged for review (chronic zero-sale): 7" in context
    assert "showing 5 of 7 total flagged for review" in context


def test_generate_summary_sends_context_to_ollama_and_returns_response(db_session):
    _seed_zero_sale_account(db_session)

    mock_response = MagicMock()
    mock_response.json.return_value = {"response": "  One account needs review.  "}
    mock_response.raise_for_status.return_value = None

    with patch("app.services.chat.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.post.return_value = mock_response

        result = generate_summary(db_session, as_of=TODAY)

    assert result == "One account needs review."
    call_kwargs = mock_client.post.call_args.kwargs
    assert "Zero Sale Store" in call_kwargs["json"]["prompt"]


def test_generate_summary_propagates_connection_errors(db_session):
    with patch("app.services.chat.httpx.Client") as mock_client_cls:
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.post.side_effect = httpx.ConnectError("connection refused")

        with pytest.raises(httpx.ConnectError):
            generate_summary(db_session, as_of=TODAY)
