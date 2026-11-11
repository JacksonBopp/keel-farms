"""SRS S-N1.1: the privacy check finds real names and addresses in tracked
files and reports only where they are. All names here are invented."""

import subprocess
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import privacy_check
from app.db.base import Base
from app.db.models import Account, AccountType, Rep, RepRole


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    rep = Rep(name="Quinn", role=RepRole.ROUTE_PEDAL, hire_date=date(2020, 1, 1))
    session.add_all(
        [
            rep,
            Account(
                name="Marlin's Taproom",
                quickbooks_name="Marlins Taproom LLC",
                account_type=AccountType.BAR,
                city="Dover",
                street_address="4471-2 Sandpiper Rd Suite 9",
                rep=rep,
            ),
            # Too common, or a chain brand on its own: never reported.
            Account(name="Unknown", account_type=AccountType.OTHER, city="Dover", rep=rep),
            Account(name="Publix", account_type=AccountType.GROCERY, city="Dover", rep=rep),
        ]
    )
    session.commit()
    yield session
    session.close()


def _repo(tmp_path, files: dict[str, str]):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    return tmp_path


def test_real_terms_cover_both_spellings_reps_and_a_house_number_with_its_street(db, monkeypatch):
    monkeypatch.setattr(privacy_check, "load_known_reps", dict)

    terms = privacy_check.real_terms(db)

    assert terms == {
        "marlins taproom": "account",
        "marlins taproom llc": "account",
        "4471 sandpiper": "address",
        "quinn": "rep",
    }


def test_it_finds_every_spelling_in_tracked_files_and_says_where(db, monkeypatch, tmp_path):
    monkeypatch.setattr(privacy_check, "load_known_reps", dict)
    root = _repo(
        tmp_path,
        {
            "a.py": 'NAME = "Marlin\'s Taproom"\nOK = "Harbor Tap"\n',
            "b.md": "Quinn visits 4471 Sandpiper Road on Mondays.\nPublix and Unknown are fine.\n",
        },
    )
    (root / "untracked.txt").write_text("MARLINS TAPROOM", encoding="utf-8")

    hits = privacy_check.find(privacy_check.real_terms(db), root)

    assert sorted(hits) == [("a.py", 1, "account"), ("b.md", 1, "address"), ("b.md", 1, "rep")]
