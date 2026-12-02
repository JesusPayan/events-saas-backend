"""SALES-ADV-02: plantillas de cotización.

Aditiva: crea ``quote_templates`` (vacía). Las versiones de cotización usan la tabla existente
``quote_versions``, que no se modifica.

Revision ID: c14000000001
Revises: c13000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c14000000001'
down_revision = 'c13000000001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'quote_templates',
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False, index=True),
        sa.Column('name', sa.String(120), nullable=False),
        sa.Column('description', sa.String(500), nullable=True),
        sa.Column('items', sa.JSON(), nullable=False),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('terms_conditions', sa.Text(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('tenant_id', 'name', name='uq_quote_templates_tenant_name'),
    )


def downgrade():
    op.drop_table('quote_templates')
