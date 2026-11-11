"""let a manager set each rep's week

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-11 18:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0007'
down_revision: str | Sequence[str] | None = '0006'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('reps', schema=None) as batch_op:
        batch_op.add_column(sa.Column('standard_weekdays', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('standard_start', sa.Time(), nullable=True))
        batch_op.add_column(sa.Column('standard_end', sa.Time(), nullable=True))
        batch_op.add_column(sa.Column('max_stops_per_day', sa.Integer(), nullable=True))

    op.create_table('rep_work_days',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('rep_id', sa.Integer(), nullable=False),
    sa.Column('day', sa.Date(), nullable=False),
    sa.Column('start', sa.Time(), nullable=True),
    sa.Column('end', sa.Time(), nullable=True),
    sa.ForeignKeyConstraint(['rep_id'], ['reps.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('rep_id', 'day', name='uq_rep_work_days_rep_day')
    )
    with op.batch_alter_table('rep_work_days', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_rep_work_days_rep_id'), ['rep_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('rep_work_days', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_rep_work_days_rep_id'))
    op.drop_table('rep_work_days')

    with op.batch_alter_table('reps', schema=None) as batch_op:
        batch_op.drop_column('max_stops_per_day')
        batch_op.drop_column('standard_end')
        batch_op.drop_column('standard_start')
        batch_op.drop_column('standard_weekdays')
