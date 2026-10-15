"""The one-time clean-up of visit intervals the old route-sheet import pinned."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.clear_sheet_intervals import clear_sheet_intervals, old_sheet_interval
from app.db.models import Account, AccountType, Rep, RouteSnapshot


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False)()  # as app.db.base configures it
    yield session
    session.close()


def _account(db, name, pin, sheet_frequency=None):
    account = Account(name=name, account_type=AccountType.BAR, city="Dover", rep=Rep(name=f"Rep {name}"),
                      override_interval_days=pin)
    if sheet_frequency is not None:
        account.route_snapshot = RouteSnapshot(source_file="sheet.csv", source_service_frequency=sheet_frequency)
    db.add(account)
    db.commit()
    return account


@pytest.mark.parametrize(
    ("frequency", "days"),
    [("Weekly", 7), ("Bi-Weekly", 14), ("Biweekly", 14), ("Monthly", 30), ("Every 3-4 Weeks", 28),
     ("3 weeks", 21), ("Call Only", None), ("Drop", None), (None, None)],
)
def test_the_old_import_rules_are_reproduced(frequency, days):
    assert old_sheet_interval(frequency) == days


def test_only_pins_that_match_the_sheet_are_cleared_and_only_with_apply(db):
    sheet_pin = _account(db, "Sheet Pin", 14, "Bi-Weekly")
    manager_pin = _account(db, "Manager Pin", 21, "Weekly")  # differs from the sheet: a person set it
    no_sheet = _account(db, "Not On Sheet", 7)
    no_pin = _account(db, "No Pin", None, "Monthly")

    assert clear_sheet_intervals(db, apply=False) == 1
    assert sheet_pin.override_interval_days == 14  # a dry run changes nothing

    assert clear_sheet_intervals(db, apply=True) == 1
    db.expire_all()
    assert [a.override_interval_days for a in (sheet_pin, manager_pin, no_sheet, no_pin)] == [None, 21, 7, None]
    assert clear_sheet_intervals(db, apply=True) == 0  # safe to run again
