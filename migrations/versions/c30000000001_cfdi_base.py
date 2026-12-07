"""AGENDA-BILLING-01 / CFDI-01 (base): datos fiscales de las empresas y facturas de los cobros de EasiAcc.

Aditiva: tablas nuevas `tenant_fiscal_profiles` y `billing_invoices`. No modifica tablas existentes.

Revision ID: c30000000001
Revises: c29000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c30000000001'
down_revision = 'c29000000001'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('billing_invoices',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('mp_payment_id', sa.Integer(), nullable=False),
    sa.Column('product_code', sa.String(length=30), server_default='events', nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('status_reason', sa.String(length=60), nullable=True),
    sa.Column('amount', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('description', sa.String(length=200), nullable=False),
    sa.Column('recipient', sa.JSON(), nullable=True),
    sa.Column('provider', sa.String(length=20), nullable=True),
    sa.Column('provider_invoice_id', sa.String(length=120), nullable=True),
    sa.Column('uuid', sa.String(length=36), nullable=True),
    sa.Column('test_mode', sa.Boolean(), server_default='0', nullable=False),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_error', sa.String(length=300), nullable=True),
    sa.Column('next_attempt_at', sa.DateTime(), nullable=True),
    sa.Column('review_reason', sa.String(length=60), nullable=True),
    sa.Column('stamped_at', sa.DateTime(), nullable=True),
    sa.Column('canceled_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("status IN ('pending','needs_fiscal_data','stamping','stamped','failed','canceled')", name='ck_billing_invoices_status'),
    sa.ForeignKeyConstraint(['mp_payment_id'], ['billing_mp_payments.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('mp_payment_id'),
    sa.UniqueConstraint('uuid')
    )
    op.create_index('ix_billing_invoices_queue', 'billing_invoices', ['status', 'next_attempt_at'], unique=False)
    op.create_index('ix_billing_invoices_tenant', 'billing_invoices', ['tenant_id', 'id'], unique=False)
    op.create_table('tenant_fiscal_profiles',
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('rfc', sa.String(length=13), nullable=False),
    sa.Column('legal_name', sa.String(length=254), nullable=False),
    sa.Column('tax_regime', sa.String(length=3), nullable=False),
    sa.Column('postal_code', sa.String(length=5), nullable=False),
    sa.Column('cfdi_use', sa.String(length=4), nullable=False),
    sa.Column('email', sa.String(length=254), nullable=True),
    sa.Column('updated_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], ),
    sa.PrimaryKeyConstraint('tenant_id')
    )

def downgrade():
    op.drop_table('tenant_fiscal_profiles')
    op.drop_table('billing_invoices')  # los índices se eliminan con la tabla
