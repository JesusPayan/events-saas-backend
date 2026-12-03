"""PAY-01: cobro con la cuenta de Mercado Pago de cada empresa.

Aditiva:
- crea ``tenant_payment_connections``, ``payment_oauth_states`` y ``contract_payment_links`` (vacías);
- amplía ``ck_contract_payments_status`` para admitir ``refunded`` (no modifica datos);
- siembra la bandera ``payments.mercadopago_connect`` **apagada**.

Revision ID: c16000000001
Revises: c15000000001
"""
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = 'c16000000001'
down_revision = 'c15000000001'
branch_labels = None
depends_on = None

FLAG = 'payments.mercadopago_connect'
PK = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')


def upgrade():
    op.create_table(
        'tenant_payment_connections',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('provider', sa.String(20), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('provider_user_id', sa.String(40), nullable=True),
        sa.Column('live_mode', sa.Boolean(), nullable=False),
        sa.Column('access_token_enc', sa.Text(), nullable=True),
        sa.Column('refresh_token_enc', sa.Text(), nullable=True),
        sa.Column('token_expires_at', sa.DateTime(), nullable=True),
        sa.Column('scope', sa.String(255), nullable=True),
        sa.Column('last_error', sa.String(60), nullable=True),
        sa.Column('connected_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('connected_at', sa.DateTime(), nullable=True),
        sa.Column('disconnected_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('disconnected_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('tenant_id', 'provider', name='uq_tenant_payment_connections_provider'),
        sa.CheckConstraint("status IN ('active', 'revoked', 'error')", name='ck_tenant_payment_connections_status'),
    )
    op.create_table(
        'payment_oauth_states',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False, index=True),
        sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('state_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('code_verifier_enc', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('used_at', sa.DateTime(), nullable=True),
    )
    op.create_table(
        'contract_payment_links',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('contract_id', sa.BigInteger(), nullable=False),
        sa.Column('public_id', sa.String(40), nullable=False, unique=True),
        sa.Column('external_reference', sa.String(64), nullable=False, unique=True),
        sa.Column('payment_type', sa.String(20), nullable=False),
        sa.Column('amount', sa.Numeric(14, 2), nullable=False),
        sa.Column('currency', sa.String(3), nullable=False),
        sa.Column('description', sa.String(200), nullable=False),
        sa.Column('preference_id', sa.String(120), nullable=True),
        sa.Column('checkout_url', sa.String(500), nullable=True),
        sa.Column('live_mode', sa.Boolean(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('provider_payment_id', sa.String(40), nullable=True),
        sa.Column('provider_status', sa.String(30), nullable=True),
        sa.Column('contract_payment_id', sa.BigInteger(), nullable=True),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('paid_at', sa.DateTime(), nullable=True),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('cancelled_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('cancelled_at', sa.DateTime(), nullable=True),
        sa.Column('last_checked_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id', 'contract_id'], ['contracts.tenant_id', 'contracts.id'],
                                name='fk_contract_payment_links_contract'),
        sa.CheckConstraint('amount > 0', name='ck_contract_payment_links_amount'),
        sa.CheckConstraint("payment_type IN ('advance', 'installment')", name='ck_contract_payment_links_type'),
        sa.CheckConstraint("status IN ('open', 'paid', 'cancelled', 'expired')",
                           name='ck_contract_payment_links_status'),
    )
    op.create_index('ix_contract_payment_links_tenant_contract', 'contract_payment_links',
                    ['tenant_id', 'contract_id'])

    with op.batch_alter_table('contract_payments') as batch:
        batch.drop_constraint('ck_contract_payments_status', type_='check')
        batch.create_check_constraint('ck_contract_payments_status',
                                      "status IN ('pending', 'confirmed', 'cancelled', 'refunded')")

    conn = op.get_bind()
    exists = conn.execute(sa.text('SELECT 1 FROM feature_flags WHERE code = :code'), {'code': FLAG}).first()
    if not exists:
        conn.execute(sa.text('INSERT INTO feature_flags (code, enabled, description, updated_at) '
                             'VALUES (:code, :enabled, :description, :now)'),
                     {'code': FLAG, 'enabled': False,
                      'description': 'PAY-01: las empresas pueden conectar su Mercado Pago y cobrar contratos en línea.',
                      'now': datetime.now(timezone.utc).replace(tzinfo=None)})


def downgrade():
    conn = op.get_bind()
    refunded = conn.execute(sa.text("SELECT COUNT(*) FROM contract_payments WHERE status = 'refunded'")).scalar()
    if refunded:
        raise RuntimeError('Hay pagos de contrato reembolsados (PAY-01); no se puede revertir sin perder ese estado.')
    with op.batch_alter_table('contract_payments') as batch:
        batch.drop_constraint('ck_contract_payments_status', type_='check')
        batch.create_check_constraint('ck_contract_payments_status',
                                      "status IN ('pending', 'confirmed', 'cancelled')")
    conn.execute(sa.text('DELETE FROM feature_flags WHERE code = :code'), {'code': FLAG})
    op.drop_table('contract_payment_links')
    op.drop_table('payment_oauth_states')
    op.drop_table('tenant_payment_connections')
