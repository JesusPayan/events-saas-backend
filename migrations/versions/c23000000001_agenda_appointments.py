"""AGENDA-BOOKING-02: reserva de citas. Precios congelados (`agenda_appointment_items`), historial de cambios
(`agenda_appointment_history`) y notas / motivo de cancelación en `agenda_appointments`.

Aditiva: dos tablas nuevas y dos columnas nulas en una tabla de S4 (vacía fuera de pruebas).

Revision ID: c23000000001
Revises: c22000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c23000000001'
down_revision = 'c22000000001'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('agenda_appointment_history',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('appointment_id', sa.BigInteger(), nullable=False),
    sa.Column('event', sa.String(length=20), nullable=False),
    sa.Column('from_status', sa.String(length=30), nullable=True),
    sa.Column('to_status', sa.String(length=30), nullable=False),
    sa.Column('reason', sa.String(length=300), nullable=True),
    sa.Column('details', sa.JSON(), nullable=True),
    sa.Column('changed_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("event IN ('created','status_changed','rescheduled')", name='ck_agenda_history_event'),
    sa.ForeignKeyConstraint(['appointment_id'], ['agenda_appointments.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['changed_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_agenda_appointment_history_appt', 'agenda_appointment_history', ['appointment_id', 'created_at'], unique=False)
    op.create_table('agenda_appointment_items',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('appointment_id', sa.BigInteger(), nullable=False),
    sa.Column('service_id', sa.BigInteger(), nullable=False),
    sa.Column('variant_id', sa.BigInteger(), nullable=True),
    sa.Column('service_name', sa.String(length=120), nullable=False),
    sa.Column('variant_name', sa.String(length=80), nullable=True),
    sa.Column('duration_minutes', sa.Integer(), nullable=False),
    sa.Column('price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('deposit_amount', sa.Numeric(precision=12, scale=2), server_default='0', nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['appointment_id'], ['agenda_appointments.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['service_id'], ['agenda_services.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.ForeignKeyConstraint(['variant_id'], ['agenda_service_variants.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_agenda_appointment_items_appointment_id'), 'agenda_appointment_items', ['appointment_id'], unique=False)
    op.add_column('agenda_appointments', sa.Column('notes', sa.String(length=1000), nullable=True))
    op.add_column('agenda_appointments', sa.Column('cancel_reason', sa.String(length=300), nullable=True))

def downgrade():
    # Solo DROP TABLE / DROP COLUMN (MySQL no permite borrar antes un índice que usa una llave foránea).
    op.drop_column('agenda_appointments', 'cancel_reason')
    op.drop_column('agenda_appointments', 'notes')
    for table in ('agenda_appointment_items', 'agenda_appointment_history'):
        op.drop_table(table)
