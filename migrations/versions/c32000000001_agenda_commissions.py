"""AGENDA-COMMISSIONS-01: comisiones de profesionales de Agenda.

Aditiva: tablas nuevas `agenda_commission_rules`, `agenda_commission_settlements` y `agenda_commissions`.

Revision ID: c32000000001
Revises: c31000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c32000000001'
down_revision = 'c31000000001'
branch_labels = None
depends_on = None

_PK = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')


def upgrade():
    op.create_table('agenda_commission_rules',
    sa.Column('id', _PK, autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('professional_id', sa.BigInteger(), nullable=True),
    sa.Column('service_id', sa.BigInteger(), nullable=True),
    sa.Column('scope_key', sa.String(length=41), nullable=False),
    sa.Column('rate_type', sa.String(length=10), nullable=False),
    sa.Column('rate_value', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=True),
    sa.Column('status', sa.String(length=10), server_default='active', nullable=False),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.Column('updated_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("rate_type IN ('percent','fixed')", name='ck_agenda_commission_rule_type'),
    sa.CheckConstraint("status IN ('active','inactive')", name='ck_agenda_commission_rule_status'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
    sa.ForeignKeyConstraint(['professional_id'], ['agenda_professionals.id']),
    sa.ForeignKeyConstraint(['service_id'], ['agenda_services.id']),
    sa.ForeignKeyConstraint(['created_by'], ['users.id']),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id']),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'scope_key', name='uq_agenda_commission_rule_scope')
    )
    op.create_table('agenda_commission_settlements',
    sa.Column('id', _PK, autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('professional_id', sa.BigInteger(), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('date_to', sa.Date(), nullable=False),
    sa.Column('total', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('items_count', sa.Integer(), nullable=False),
    sa.Column('notes', sa.String(length=300), nullable=True),
    sa.Column('status', sa.String(length=10), server_default='paid', nullable=False),
    sa.Column('void_reason', sa.String(length=300), nullable=True),
    sa.Column('voided_at', sa.DateTime(), nullable=True),
    sa.Column('voided_by', sa.BigInteger(), nullable=True),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("status IN ('paid','voided')", name='ck_agenda_commission_settlement_status'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
    sa.ForeignKeyConstraint(['professional_id'], ['agenda_professionals.id']),
    sa.ForeignKeyConstraint(['voided_by'], ['users.id']),
    sa.ForeignKeyConstraint(['created_by'], ['users.id']),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_agenda_commission_settlements_pro', 'agenda_commission_settlements',
                    ['tenant_id', 'professional_id', 'created_at'], unique=False)
    op.create_table('agenda_commissions',
    sa.Column('id', _PK, autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('appointment_id', sa.BigInteger(), nullable=False),
    sa.Column('appointment_item_id', sa.BigInteger(), nullable=False),
    sa.Column('professional_id', sa.BigInteger(), nullable=False),
    sa.Column('rule_id', sa.BigInteger(), nullable=True),
    sa.Column('service_name', sa.String(length=120), nullable=False),
    sa.Column('service_date', sa.Date(), nullable=False),
    sa.Column('rate_type', sa.String(length=10), nullable=False),
    sa.Column('rate_value', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('base_amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('settlement_id', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
    sa.ForeignKeyConstraint(['appointment_id'], ['agenda_appointments.id']),
    sa.ForeignKeyConstraint(['appointment_item_id'], ['agenda_appointment_items.id']),
    sa.ForeignKeyConstraint(['professional_id'], ['agenda_professionals.id']),
    sa.ForeignKeyConstraint(['rule_id'], ['agenda_commission_rules.id']),
    sa.ForeignKeyConstraint(['settlement_id'], ['agenda_commission_settlements.id']),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('appointment_item_id')
    )
    op.create_index('ix_agenda_commissions_pro', 'agenda_commissions',
                    ['tenant_id', 'professional_id', 'settlement_id', 'service_date'], unique=False)
    op.create_index('ix_agenda_commissions_date', 'agenda_commissions', ['tenant_id', 'service_date'], unique=False)


def downgrade():
    op.drop_table('agenda_commissions')
    op.drop_table('agenda_commission_settlements')
    op.drop_table('agenda_commission_rules')
