"""baseline current schema

Baselines the schema that existed before Alembic was introduced, when tables
were created by ``Base.metadata.create_all``. Running this on a fresh database
produces exactly the schema the application already expected.

**Existing developer databases** were created by ``create_all`` and already
contain these tables, so ``alembic upgrade head`` would fail on them. Mark them
as already-at-this-revision instead::

    alembic stamp 0001

Revision ID: 0001
Revises:
Create Date: 2026-09-22

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Declared once at module level so upgrade() and downgrade() cannot drift.
# On PostgreSQL these become real CREATE TYPE objects; on SQLite they are
# VARCHAR + CHECK constraints and the explicit drops below are no-ops.
account_type = sa.Enum(
    "LIQUOR_STORE", "RESTAURANT", "GROCERY", "BAR", name="accounttype"
)
rep_role = sa.Enum("SALES_UPSELL", "ROUTE_PEDAL", name="reprole")


def upgrade() -> None:
    """Create the baseline tables.

    The enum types are created implicitly by the first ``create_table`` that
    references them; SQLAlchemy emits the second reference with a check so the
    type is not created twice. Verified against PostgreSQL 16, not just SQLite.
    """
    op.create_table(
        "reps",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("role", rep_role, nullable=False),
        sa.Column("hire_date", sa.Date(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "accounts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("account_type", account_type, nullable=False),
        sa.Column("city", sa.String(), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("rep_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["rep_id"], ["reps.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "prospects",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("account_type", account_type, nullable=False),
        sa.Column("city", sa.String(), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "visits",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("rep_id", sa.Integer(), nullable=False),
        sa.Column("visit_date", sa.Date(), nullable=False),
        sa.Column("sale_amount", sa.Float(), nullable=False),
        sa.Column("dwell_minutes", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["rep_id"], ["reps.id"]),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    """Drop the baseline tables and their enum types.

    ``drop_table`` alone does NOT remove a PostgreSQL enum type -- autogenerate
    omits this, which leaves ``accounttype`` and ``reprole`` orphaned in the
    database and makes downgrade/upgrade a non-round-trip. Verified against
    PostgreSQL 16. ``checkfirst=True`` keeps the drops harmless on SQLite.
    """
    op.drop_table("visits")
    op.drop_table("prospects")
    op.drop_table("accounts")
    op.drop_table("reps")

    bind = op.get_bind()
    account_type.drop(bind, checkfirst=True)
    rep_role.drop(bind, checkfirst=True)
