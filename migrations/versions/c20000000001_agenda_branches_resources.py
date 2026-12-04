"""AGENDA-CORE-02: sucursales (Core), horarios semanales, excepciones y recursos de Agenda.

Aditiva: cuatro tablas nuevas y vacías (``branches``, ``branch_schedules``, ``schedule_exceptions``,
``agenda_resources``). No modifica tablas existentes.

Revision ID: c20000000001
Revises: c19000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c20000000001'
down_revision = 'c19000000001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'branches',
        sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('name', sa.String(120), nullable=False),
        sa.Column('slug', sa.String(80), nullable=False),
        sa.Column('status', sa.String(20), nullable=False, server_default='active'),
        sa.Column('timezone', sa.String(64), nullable=False),
        sa.Column('phone', sa.String(30), nullable=True),
        sa.Column('email', sa.String(160), nullable=True),
        sa.Column('address_line', sa.String(200), nullable=True),
        sa.Column('neighborhood', sa.String(120), nullable=True),
        sa.Column('city', sa.String(120), nullable=True),
        sa.Column('state', sa.String(120), nullable=True),
        sa.Column('postal_code', sa.String(10), nullable=True),
        sa.Column('country', sa.String(2), nullable=False, server_default='MX'),
        sa.Column('latitude', sa.Numeric(9, 6), nullable=True),
        sa.Column('longitude', sa.Numeric(9, 6), nullable=True),
        sa.Column('notes', sa.String(500), nullable=True),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('updated_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('tenant_id', 'slug', name='uq_branches_tenant_slug'),
        sa.UniqueConstraint('tenant_id', 'name', name='uq_branches_tenant_name'),
        sa.CheckConstraint("status IN ('active','inactive')", name='ck_branches_status'),
    )
    op.create_index('ix_branches_tenant_id', 'branches', ['tenant_id'])

    op.create_table(
        'branch_schedules',
        sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('branch_id', sa.BigInteger(), sa.ForeignKey('branches.id'), nullable=False),
        sa.Column('weekday', sa.SmallInteger(), nullable=False),
        sa.Column('opens_at', sa.Time(), nullable=False),
        sa.Column('closes_at', sa.Time(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint('weekday BETWEEN 0 AND 6', name='ck_branch_schedules_weekday'),
        sa.CheckConstraint('opens_at < closes_at', name='ck_branch_schedules_range'),
    )
    op.create_index('ix_branch_schedules_tenant_branch_weekday', 'branch_schedules',
                    ['tenant_id', 'branch_id', 'weekday'])

    op.create_table(
        'schedule_exceptions',
        sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('branch_id', sa.BigInteger(), sa.ForeignKey('branches.id'), nullable=False),
        sa.Column('starts_on', sa.Date(), nullable=False),
        sa.Column('ends_on', sa.Date(), nullable=False),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('opens_at', sa.Time(), nullable=True),
        sa.Column('closes_at', sa.Time(), nullable=True),
        sa.Column('reason', sa.String(200), nullable=True),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint("kind IN ('closed','special_hours')", name='ck_schedule_exceptions_kind'),
        sa.CheckConstraint('starts_on <= ends_on', name='ck_schedule_exceptions_dates'),
    )
    op.create_index('ix_schedule_exceptions_tenant_branch_start', 'schedule_exceptions',
                    ['tenant_id', 'branch_id', 'starts_on'])

    op.create_table(
        'agenda_resources',
        sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('branch_id', sa.BigInteger(), sa.ForeignKey('branches.id'), nullable=False),
        sa.Column('name', sa.String(120), nullable=False),
        sa.Column('resource_type', sa.String(20), nullable=False),
        sa.Column('capacity', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('status', sa.String(20), nullable=False, server_default='active'),
        sa.Column('notes', sa.String(500), nullable=True),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('updated_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('tenant_id', 'branch_id', 'name', name='uq_agenda_resources_branch_name'),
        sa.CheckConstraint("status IN ('active','inactive')", name='ck_agenda_resources_status'),
        sa.CheckConstraint('capacity BETWEEN 1 AND 100', name='ck_agenda_resources_capacity'),
    )
    op.create_index('ix_agenda_resources_tenant_id', 'agenda_resources', ['tenant_id'])


def downgrade():
    # Solo DROP TABLE: MySQL no permite borrar antes un índice que usa una llave foránea; cada tabla se lleva sus
    # índices. Orden inverso de dependencias.
    op.drop_table('agenda_resources')
    op.drop_table('schedule_exceptions')
    op.drop_table('branch_schedules')
    op.drop_table('branches')
