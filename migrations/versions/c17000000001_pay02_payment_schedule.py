"""PAY-02: calendario de pagos de contratos.

Aditiva: crea ``contract_payment_installments`` (vacía).

Revision ID: c17000000001
Revises: c16000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c17000000001'
down_revision = 'c16000000001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'contract_payment_installments',
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('contract_id', sa.BigInteger(), nullable=False),
        sa.Column('sequence', sa.Integer(), nullable=False),
        sa.Column('label', sa.String(120), nullable=False),
        sa.Column('due_date', sa.Date(), nullable=False),
        sa.Column('amount', sa.Numeric(14, 2), nullable=False),
        sa.Column('notes', sa.String(500), nullable=True),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id', 'contract_id'], ['contracts.tenant_id', 'contracts.id'],
                                name='fk_payment_installments_contract'),
        sa.UniqueConstraint('tenant_id', 'contract_id', 'sequence', name='uq_payment_installments_sequence'),
        sa.CheckConstraint('amount > 0', name='ck_payment_installments_amount'),
        sa.CheckConstraint('sequence > 0', name='ck_payment_installments_sequence'),
    )
    op.create_index('ix_payment_installments_tenant_due', 'contract_payment_installments', ['tenant_id', 'due_date'])


def downgrade():
    op.drop_table('contract_payment_installments')
