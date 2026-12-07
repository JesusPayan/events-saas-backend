"""AGENDA-BOOKING-01: reglas de reserva por empresa y ocupación de la agenda (citas y recursos apartados),
base del motor de disponibilidad. En S4 las citas solo se leen; su creación llega en S5.

Aditiva: tres tablas nuevas y vacías. No modifica tablas existentes.

Revision ID: c22000000001
Revises: c21000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c22000000001'
down_revision = 'c21000000001'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('agenda_booking_settings',
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('slot_interval_minutes', sa.SmallInteger(), server_default='15', nullable=False),
    sa.Column('min_advance_minutes', sa.Integer(), server_default='60', nullable=False),
    sa.Column('max_advance_days', sa.SmallInteger(), server_default='60', nullable=False),
    sa.Column('updated_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint('max_advance_days BETWEEN 1 AND 365', name='ck_agenda_booking_settings_max_days'),
    sa.CheckConstraint('min_advance_minutes BETWEEN 0 AND 43200', name='ck_agenda_booking_settings_min_advance'),
    sa.CheckConstraint('slot_interval_minutes BETWEEN 5 AND 120', name='ck_agenda_booking_settings_interval'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], ),
    sa.PrimaryKeyConstraint('tenant_id')
    )
    op.create_table('agenda_appointments',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('branch_id', sa.BigInteger(), nullable=False),
    sa.Column('professional_id', sa.BigInteger(), nullable=False),
    sa.Column('service_id', sa.BigInteger(), nullable=False),
    sa.Column('variant_id', sa.BigInteger(), nullable=True),
    sa.Column('client_id', sa.BigInteger(), nullable=True),
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.Column('start_at', sa.DateTime(), nullable=False),
    sa.Column('end_at', sa.DateTime(), nullable=False),
    sa.Column('occupied_from', sa.DateTime(), nullable=False),
    sa.Column('occupied_until', sa.DateTime(), nullable=False),
    sa.Column('hold_expires_at', sa.DateTime(), nullable=True),
    sa.Column('source', sa.String(length=20), server_default='panel', nullable=False),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("status IN ('pending_confirmation','pending_payment','confirmed','checked_in','in_progress','completed','canceled','no_show','expired')", name='ck_agenda_appointments_status'),
    sa.CheckConstraint('end_at > start_at', name='ck_agenda_appointments_range'),
    sa.CheckConstraint('occupied_from <= start_at AND occupied_until >= end_at', name='ck_agenda_appointments_occupied'),
    sa.ForeignKeyConstraint(['branch_id'], ['branches.id'], ),
    sa.ForeignKeyConstraint(['client_id'], ['clients.id'], ),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['professional_id'], ['agenda_professionals.id'], ),
    sa.ForeignKeyConstraint(['service_id'], ['agenda_services.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.ForeignKeyConstraint(['variant_id'], ['agenda_service_variants.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_agenda_appointments_branch_start', 'agenda_appointments', ['branch_id', 'start_at'], unique=False)
    op.create_index('ix_agenda_appointments_pro_occupied', 'agenda_appointments', ['professional_id', 'occupied_from', 'occupied_until'], unique=False)
    op.create_index('ix_agenda_appointments_tenant_start', 'agenda_appointments', ['tenant_id', 'start_at'], unique=False)
    op.create_table('agenda_appointment_resources',
    sa.Column('appointment_id', sa.BigInteger(), nullable=False),
    sa.Column('resource_id', sa.BigInteger(), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('occupied_from', sa.DateTime(), nullable=False),
    sa.Column('occupied_until', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['appointment_id'], ['agenda_appointments.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['resource_id'], ['agenda_resources.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('appointment_id', 'resource_id')
    )
    op.create_index('ix_agenda_appointment_resources_occupied', 'agenda_appointment_resources', ['resource_id', 'occupied_from', 'occupied_until'], unique=False)

def downgrade():
    # Solo DROP TABLE (MySQL no permite borrar antes un índice que usa una llave foránea). Orden inverso de dependencias.
    for table in ('agenda_appointment_resources', 'agenda_appointments', 'agenda_booking_settings'):
        op.drop_table(table)
