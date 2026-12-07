"""AGENDA-CALENDAR-02: series de citas recurrentes (`agenda_appointment_series`) y `agenda_appointments.series_id`.

Aditiva: una tabla nueva y una columna nullable con índice y llave foránea.

Revision ID: c25000000001
Revises: c24000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c25000000001'
down_revision = 'c24000000001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('agenda_appointment_series',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('branch_id', sa.BigInteger(), nullable=False),
    sa.Column('client_id', sa.BigInteger(), nullable=True),
    sa.Column('frequency', sa.String(length=10), nullable=False),
    sa.Column('occurrences', sa.SmallInteger(), nullable=False),
    sa.Column('first_date', sa.Date(), nullable=False),
    sa.Column('local_time', sa.String(length=5), nullable=False),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("frequency IN ('weekly','biweekly','monthly')", name='ck_agenda_appointment_series_frequency'),
    sa.CheckConstraint('occurrences BETWEEN 2 AND 26', name='ck_agenda_appointment_series_occurrences'),
    sa.ForeignKeyConstraint(['branch_id'], ['branches.id'], ),
    sa.ForeignKeyConstraint(['client_id'], ['clients.id'], ),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('agenda_appointment_series', schema=None) as batch_op:
        batch_op.create_index('ix_agenda_appointment_series_tenant', ['tenant_id', 'created_at'], unique=False)

    with op.batch_alter_table('agenda_appointments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('series_id', sa.BigInteger(), nullable=True))
        batch_op.create_index('ix_agenda_appointments_series', ['series_id', 'start_at'], unique=False)
        batch_op.create_foreign_key('fk_agenda_appointments_series', 'agenda_appointment_series', ['series_id'], ['id'])


def downgrade():
    # MySQL exige quitar la llave foránea antes que el índice que la respalda.
    with op.batch_alter_table('agenda_appointments', schema=None) as batch_op:
        batch_op.drop_constraint('fk_agenda_appointments_series', type_='foreignkey')
        batch_op.drop_index('ix_agenda_appointments_series')
        batch_op.drop_column('series_id')
    op.drop_table('agenda_appointment_series')
