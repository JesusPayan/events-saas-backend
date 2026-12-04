"""AGENDA-CORE-01: productos de EasiAcc Suite y terminología configurable.

Aditiva:
- ``billing_plans.product_code`` y ``tenant_subscriptions.product_code`` (``'events'`` por defecto: todos los
  planes y suscripciones existentes quedan como Events, sin cambiar su comportamiento).
- Índice ``(tenant_id, product_code, status)`` en ``tenant_subscriptions``.
- Tabla ``tenant_terminology`` (vacía).
- Siembra la bandera ``suite.agenda`` **apagada** (EasiAcc Agenda en vista previa).

Revision ID: c19000000001
Revises: c18000000001
"""
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = 'c19000000001'
down_revision = 'c18000000001'
branch_labels = None
depends_on = None

FLAG = 'suite.agenda'


def upgrade():
    op.add_column('billing_plans', sa.Column('product_code', sa.String(30), nullable=False,
                                             server_default='events'))
    op.add_column('tenant_subscriptions', sa.Column('product_code', sa.String(30), nullable=False,
                                                    server_default='events'))
    op.create_index('ix_tenant_subscriptions_tenant_product', 'tenant_subscriptions',
                    ['tenant_id', 'product_code', 'status'])
    op.create_table(
        'tenant_terminology',
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('app_code', sa.String(30), nullable=False),
        sa.Column('term_key', sa.String(40), nullable=False),
        sa.Column('singular', sa.String(40), nullable=False),
        sa.Column('plural', sa.String(40), nullable=False),
        sa.Column('updated_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('tenant_id', 'app_code', 'term_key', name='uq_tenant_terminology_term'),
    )
    conn = op.get_bind()
    exists = conn.execute(sa.text('SELECT 1 FROM feature_flags WHERE code = :code'), {'code': FLAG}).first()
    if exists is None:
        conn.execute(sa.text('INSERT INTO feature_flags (code, enabled, description, updated_at) '
                             'VALUES (:code, :enabled, :description, :updated_at)'),
                     {'code': FLAG, 'enabled': False,
                      'description': 'AGENDA-CORE-01: EasiAcc Agenda (vista previa) visible para empresas con '
                                     'suscripción de Agenda.',
                      'updated_at': datetime.now(timezone.utc).replace(tzinfo=None)})


def downgrade():
    op.get_bind().execute(sa.text('DELETE FROM feature_flags WHERE code = :code'), {'code': FLAG})
    op.drop_table('tenant_terminology')
    op.drop_index('ix_tenant_subscriptions_tenant_product', table_name='tenant_subscriptions')
    op.drop_column('tenant_subscriptions', 'product_code')
    op.drop_column('billing_plans', 'product_code')
