"""Shared pytest fixtures.

`db_session` was previously copy-pasted, byte for byte, into seven test
modules. Consolidating it means a change to how tests get a database (a
different dialect, a pooling change, a new fixture-scoped cleanup) happens in
one place rather than seven, and can't half-land.

Note that tests build their schema from `Base.metadata`, while the application
builds it from Alembic migrations. That is deliberate -- it keeps the suite
fast and dependency-free -- but it means the two could drift apart.
`test_migrations.py` exists to make that drift a test failure rather than a
production surprise.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base


@pytest.fixture()
def db_session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()
