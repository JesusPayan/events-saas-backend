"""AGENDA-WAITLIST-01: lista de espera de Agenda.

Aditiva: tabla nueva `agenda_waitlist_entries`.

Revision ID: c31000000001
Revises: c30000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c31000000001'
down_revision = 'c30000000001'
branch_labels = None
depends_on = None

_PK = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')


def upgrade():
    op.create_table('agenda_waitlist_entries',
    sa.Column('id', _PK, autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('branch_id', sa.BigInteger(), nullable=False),
    sa.Column('service_id', sa.BigInteger(), nullable=False),
    sa.Column('variant_id', sa.BigInteger(), nullable=True),
    sa.Column('professional_id', sa.BigInteger(), nullable=True),
    sa.Column('client_id', sa.BigInteger(), nullable=False),
    sa.Column('date_from', sa.Date(), nullable=False),
    sa.Column('date_to', sa.Date(), nullable=False),
    sa.Column('time_from', sa.String(length=5), nullable=True),
    sa.Column('time_to', sa.String(length=5), nullable=True),
    sa.Column('weekdays', sa.String(length=7), nullable=True),
    sa.Column('notes', sa.String(length=500), nullable=True),
    sa.Column('status', sa.String(length=10), server_default='waiting', nullable=False),
    sa.Column('appointment_id', sa.BigInteger(), nullable=True),
    sa.Column('contacted_at', sa.DateTime(), nullable=True),
    sa.Column('contacted_by', sa.BigInteger(), nullable=True),
    sa.Column('close_reason', sa.String(length=300), nullable=True),
    sa.Column('closed_at', sa.DateTime(), nullable=True),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("status IN ('waiting','booked','canceled','expired')", name='ck_agenda_waitlist_status'),
    sa.CheckConstraint('date_to >= date_from', name='ck_agenda_waitlist_dates'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
    sa.ForeignKeyConstraint(['branch_id'], ['branches.id']),
    sa.ForeignKeyConstraint(['service_id'], ['agenda_services.id']),
    sa.ForeignKeyConstraint(['variant_id'], ['agenda_service_variants.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['professional_id'], ['agenda_professionals.id']),
    sa.ForeignKeyConstraint(['client_id'], ['clients.id']),
    sa.ForeignKeyConstraint(['appointment_id'], ['agenda_appointments.id']),
    sa.ForeignKeyConstraint(['contacted_by'], ['users.id']),
    sa.ForeignKeyConstraint(['created_by'], ['users.id']),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_agenda_waitlist_tenant_status', 'agenda_waitlist_entries',
                    ['tenant_id', 'status', 'date_from'], unique=False)
    op.create_index('ix_agenda_waitlist_client', 'agenda_waitlist_entries', ['tenant_id', 'client_id'], unique=False)


def downgrade():
    op.drop_table('agenda_waitlist_entries')  # los índices se eliminan con la tabla
