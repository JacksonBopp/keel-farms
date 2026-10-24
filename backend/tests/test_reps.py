from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import Rep, RepRole
from app.services.reps import InvalidRepError, RepConflictError, list_reps, tenure_label, update_rep

AS_OF = date(2026, 9, 3)


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.mark.parametrize(
    ("hire_date", "expected"),
    [
        (AS_OF, "0d"),
        (date(2026, 7, 25), "1m"),  # 40 days ago
        (date(2025, 9, 3), "1y"),  # exactly 365 days ago
        (date(2025, 7, 30), "1y 1m"),  # 400 days ago
    ],
)
def test_tenure_label(hire_date, expected):
    assert tenure_label(hire_date, AS_OF) == expected


def test_list_reps_includes_tenure(db_session):
    rep = Rep(name="Test Rep", role=RepRole.ROUTE_PEDAL, hire_date=date(2024, 9, 3))
    db_session.add(rep)
    db_session.commit()

    results = list_reps(db_session, as_of=AS_OF)

    assert len(results) == 1
    assert results[0]["name"] == "Test Rep"
    assert results[0]["tenure_label"] == "2y"
    assert results[0]["tenure_days"] == 730


def test_list_reps_shows_codes_status_and_an_unknown_role(db_session):
    db_session.add(Rep(name="Agent 0009", role=None, needs_review=True, agent_code="0009"))
    db_session.commit()

    (rep,) = list_reps(db_session, as_of=AS_OF)

    assert rep["role"] is None
    assert (rep["agent_code"], rep["is_active"], rep["needs_review"]) == ("0009", True, True)


def test_naming_a_placeholder_rep_clears_needs_review_and_keeps_its_code(db_session):
    rep = Rep(name="Agent 0009", role=None, agent_code="0009", needs_review=True)
    db_session.add(rep)
    db_session.commit()

    result = update_rep(db_session, rep.id, {"name": "Dana", "role": RepRole.ROUTE_PEDAL})

    assert (result["name"], result["role"], result["agent_code"]) == ("Dana", "route_pedal", "0009")
    assert result["needs_review"] is False


def test_an_edit_changes_only_the_fields_sent(db_session):
    rep = Rep(name="Dana", role=RepRole.ROUTE_PEDAL, hire_date=date(2024, 9, 3), is_active=True)
    db_session.add(rep)
    db_session.commit()

    result = update_rep(db_session, rep.id, {"hire_date": None})

    assert (result["name"], result["role"], result["hire_date"], result["is_active"]) == (
        "Dana", "route_pedal", None, True,
    )


def test_a_rep_keeps_its_own_name_but_cannot_take_another_reps(db_session):
    dana, sam = Rep(name="Dana"), Rep(name="Sam")
    db_session.add_all([dana, sam])
    db_session.commit()

    assert update_rep(db_session, dana.id, {"name": " Dana "})["name"] == "Dana"
    with pytest.raises(RepConflictError):
        update_rep(db_session, sam.id, {"name": "DANA"})


def test_is_active_cannot_be_null(db_session):
    rep = Rep(name="Dana")
    db_session.add(rep)
    db_session.commit()

    with pytest.raises(InvalidRepError):
        update_rep(db_session, rep.id, {"is_active": None})
