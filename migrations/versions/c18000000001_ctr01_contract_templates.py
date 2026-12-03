"""CTR-01: plantillas de cláusulas de contrato.

Aditiva: crea ``contract_templates`` (vacía).

Revision ID: c18000000001
Revises: c17000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c18000000001'
down_revision = 'c17000000001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'contract_templates',
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False, index=True),
        sa.Column('name', sa.String(120), nullable=False),
        sa.Column('description', sa.String(500), nullable=True),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('is_default', sa.Boolean(), nullable=False),
        sa.Column('active', sa.Boolean(), nullable=False),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('updated_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('tenant_id', 'name', name='uq_contract_templates_name'),
    )


def downgrade():
    op.drop_table('contract_templates')
