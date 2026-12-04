"""AGENDA-CATALOG-01: servicios (categorías, variantes, sucursales, recursos requeridos) y profesionales
(servicios, sucursales, horario semanal y ausencias) de EasiAcc Agenda.

Aditiva: diez tablas nuevas y vacías. No modifica tablas existentes.

Revision ID: c21000000001
Revises: c20000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c21000000001'
down_revision = 'c20000000001'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('agenda_professionals',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=True),
    sa.Column('display_name', sa.String(length=120), nullable=False),
    sa.Column('email', sa.String(length=160), nullable=True),
    sa.Column('phone', sa.String(length=30), nullable=True),
    sa.Column('bio', sa.String(length=1000), nullable=True),
    sa.Column('color', sa.String(length=7), server_default='#2563EB', nullable=False),
    sa.Column('online_booking', sa.Boolean(), server_default='1', nullable=False),
    sa.Column('status', sa.String(length=20), server_default='active', nullable=False),
    sa.Column('sort_order', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_by', sa.BigInteger(), nullable=False),
    sa.Column('updated_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("status IN ('active','inactive')", name='ck_agenda_professionals_status'),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'display_name', name='uq_agenda_professionals_name'),
    sa.UniqueConstraint('tenant_id', 'user_id', name='uq_agenda_professionals_user')
    )
    op.create_index(op.f('ix_agenda_professionals_tenant_id'), 'agenda_professionals', ['tenant_id'], unique=False)
    op.create_table('agenda_service_categories',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('sort_order', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'name', name='uq_agenda_service_categories_name')
    )
    op.create_index(op.f('ix_agenda_service_categories_tenant_id'), 'agenda_service_categories', ['tenant_id'], unique=False)
    op.create_table('agenda_professional_branches',
    sa.Column('professional_id', sa.BigInteger(), nullable=False),
    sa.Column('branch_id', sa.BigInteger(), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['branch_id'], ['branches.id'], ),
    sa.ForeignKeyConstraint(['professional_id'], ['agenda_professionals.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('professional_id', 'branch_id')
    )
    op.create_index(op.f('ix_agenda_professional_branches_tenant_id'), 'agenda_professional_branches', ['tenant_id'], unique=False)
    op.create_table('agenda_professional_schedules',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('professional_id', sa.BigInteger(), nullable=False),
    sa.Column('branch_id', sa.BigInteger(), nullable=False),
    sa.Column('weekday', sa.SmallInteger(), nullable=False),
    sa.Column('opens_at', sa.Time(), nullable=False),
    sa.Column('closes_at', sa.Time(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint('opens_at < closes_at', name='ck_agenda_professional_schedules_range'),
    sa.CheckConstraint('weekday BETWEEN 0 AND 6', name='ck_agenda_professional_schedules_weekday'),
    sa.ForeignKeyConstraint(['branch_id'], ['branches.id'], ),
    sa.ForeignKeyConstraint(['professional_id'], ['agenda_professionals.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_agenda_professional_schedules_lookup', 'agenda_professional_schedules', ['tenant_id', 'professional_id', 'weekday'], unique=False)
    op.create_table('agenda_professional_time_off',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('professional_id', sa.BigInteger(), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('starts_on', sa.Date(), nullable=False),
    sa.Column('ends_on', sa.Date(), nullable=False),
    sa.Column('starts_time', sa.Time(), nullable=True),
    sa.Column('ends_time', sa.Time(), nullable=True),
    sa.Column('reason', sa.String(length=200), nullable=True),
    sa.Column('created_by', sa.BigInteger(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("kind IN ('vacation','sick','personal','training','other')", name='ck_agenda_professional_time_off_kind'),
    sa.CheckConstraint('starts_on <= ends_on', name='ck_agenda_professional_time_off_dates'),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['professional_id'], ['agenda_professionals.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_agenda_professional_time_off_lookup', 'agenda_professional_time_off', ['tenant_id', 'professional_id', 'starts_on'], unique=False)
    op.create_table('agenda_services',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('category_id', sa.BigInteger(), nullable=True),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('description', sa.String(length=1000), nullable=True),
    sa.Column('duration_minutes', sa.Integer(), nullable=False),
    sa.Column('buffer_before_minutes', sa.Integer(), server_default='0', nullable=False),
    sa.Column('buffer_after_minutes', sa.Integer(), server_default='0', nullable=False),
    sa.Column('price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('currency', sa.String(length=3), server_default='MXN', nullable=False),
    sa.Column('deposit_type', sa.String(length=10), server_default='none', nullable=False),
    sa.Column('deposit_value', sa.Numeric(precision=12, scale=2), server_default='0', nullable=False),
    sa.Column('max_clients', sa.Integer(), server_default='1', nullable=False),
    sa.Column('online_booking', sa.Boolean(), server_default='1', nullable=False),
    sa.Column('status', sa.String(length=20), server_default='active', nullable=False),
    sa.Column('sort_order', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_by', sa.BigInteger(), nullable=False),
    sa.Column('updated_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("currency IN ('MXN','USD')", name='ck_agenda_services_currency'),
    sa.CheckConstraint("deposit_type IN ('none','fixed','percent')", name='ck_agenda_services_deposit_type'),
    sa.CheckConstraint("status IN ('active','inactive')", name='ck_agenda_services_status'),
    sa.CheckConstraint('duration_minutes BETWEEN 5 AND 720', name='ck_agenda_services_duration'),
    sa.CheckConstraint('price >= 0 AND deposit_value >= 0', name='ck_agenda_services_amounts'),
    sa.ForeignKeyConstraint(['category_id'], ['agenda_service_categories.id'], ),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'name', name='uq_agenda_services_name')
    )
    op.create_index(op.f('ix_agenda_services_tenant_id'), 'agenda_services', ['tenant_id'], unique=False)
    op.create_index('ix_agenda_services_tenant_status', 'agenda_services', ['tenant_id', 'status'], unique=False)
    op.create_table('agenda_professional_services',
    sa.Column('professional_id', sa.BigInteger(), nullable=False),
    sa.Column('service_id', sa.BigInteger(), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('custom_price', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('custom_duration_minutes', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['professional_id'], ['agenda_professionals.id'], ),
    sa.ForeignKeyConstraint(['service_id'], ['agenda_services.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('professional_id', 'service_id')
    )
    op.create_index(op.f('ix_agenda_professional_services_tenant_id'), 'agenda_professional_services', ['tenant_id'], unique=False)
    op.create_table('agenda_service_branches',
    sa.Column('service_id', sa.BigInteger(), nullable=False),
    sa.Column('branch_id', sa.BigInteger(), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['branch_id'], ['branches.id'], ),
    sa.ForeignKeyConstraint(['service_id'], ['agenda_services.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('service_id', 'branch_id')
    )
    op.create_index(op.f('ix_agenda_service_branches_tenant_id'), 'agenda_service_branches', ['tenant_id'], unique=False)
    op.create_table('agenda_service_resources',
    sa.Column('service_id', sa.BigInteger(), nullable=False),
    sa.Column('resource_type', sa.String(length=20), nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('quantity', sa.SmallInteger(), server_default='1', nullable=False),
    sa.CheckConstraint('quantity BETWEEN 1 AND 5', name='ck_agenda_service_resources_quantity'),
    sa.ForeignKeyConstraint(['service_id'], ['agenda_services.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('service_id', 'resource_type')
    )
    op.create_index(op.f('ix_agenda_service_resources_tenant_id'), 'agenda_service_resources', ['tenant_id'], unique=False)
    op.create_table('agenda_service_variants',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('service_id', sa.BigInteger(), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('duration_minutes', sa.Integer(), nullable=False),
    sa.Column('price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('status', sa.String(length=20), server_default='active', nullable=False),
    sa.Column('sort_order', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("status IN ('active','inactive')", name='ck_agenda_service_variants_status'),
    sa.CheckConstraint('duration_minutes BETWEEN 5 AND 720', name='ck_agenda_service_variants_duration'),
    sa.CheckConstraint('price >= 0', name='ck_agenda_service_variants_price'),
    sa.ForeignKeyConstraint(['service_id'], ['agenda_services.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('service_id', 'name', name='uq_agenda_service_variants_name')
    )
    op.create_index('ix_agenda_service_variants_tenant_service', 'agenda_service_variants', ['tenant_id', 'service_id'], unique=False)

def downgrade():
    # Solo DROP TABLE (MySQL no permite borrar antes un índice que usa una llave foránea). Orden inverso de dependencias.
    for table in ('agenda_service_variants', 'agenda_service_resources', 'agenda_service_branches',
                  'agenda_professional_services', 'agenda_services', 'agenda_professional_time_off',
                  'agenda_professional_schedules', 'agenda_professional_branches', 'agenda_service_categories',
                  'agenda_professionals'):
        op.drop_table(table)
