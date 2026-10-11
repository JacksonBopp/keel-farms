from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import seed
from app.db.models import Account, Prospect, Rep, Visit


def test_seed_builds_the_synthetic_demo_database(monkeypatch, tmp_path):
    # The hosted demo is rebuilt with this, so it must keep working as the
    # models change (it broke once when a new account type was added).
    engine = create_engine(f"sqlite:///{tmp_path / 'demo.db'}")
    monkeypatch.setattr(seed, "engine", engine)
    monkeypatch.setattr(seed, "SessionLocal", sessionmaker(bind=engine))

    seed.seed()

    db = sessionmaker(bind=engine)()
    try:
        assert db.query(Rep).count() == len(seed.REPS)
        assert db.query(Account).count() == seed.TOTAL_ACCOUNTS
        assert db.query(Visit).count() > 0
        assert db.query(Prospect).count() == seed.TOTAL_PROSPECTS
        # Synthetic only: nothing that looks like it came from a real import.
        assert db.query(Prospect).filter(Prospect.license_number.isnot(None)).count() == 0
        assert db.query(Account).filter(Account.quickbooks_name.isnot(None)).count() == 0
    finally:
        db.close()
