"""AGENDA-PAYMENTS-01: cobros de citas, reembolsos y enlaces de pago de anticipos en línea.

Aditiva: tablas nuevas `agenda_appointment_payments`, `agenda_payment_refunds` y `agenda_payment_links`; columnas
con valor por defecto en `agenda_booking_pages` (`online_deposits` apagado, `deposit_hold_minutes` = 30).

Revision ID: c28000000001
Revises: c27000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c28000000001'
down_revision = 'c27000000001'
branch_labels = None
depends_on = None

_PK = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')


def upgrade():
    op.create_table('agenda_appointment_payments',
    sa.Column('id', _PK, autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('appointment_id', sa.BigInteger(), nullable=False),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('method', sa.String(length=15), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('refunded_amount', sa.Numeric(precision=12, scale=2), server_default='0', nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('reference', sa.String(length=80), nullable=True),
    sa.Column('notes', sa.String(length=300), nullable=True),
    sa.Column('review_reason', sa.String(length=200), nullable=True),
    sa.Column('provider_payment_id', sa.String(length=40), nullable=True),
    sa.Column('link_id', sa.BigInteger(), nullable=True),
    sa.Column('paid_at', sa.DateTime(), nullable=False),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('cancelled_by', sa.BigInteger(), nullable=True),
    sa.Column('cancelled_at', sa.DateTime(), nullable=True),
    sa.Column('cancel_reason', sa.String(length=300), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint('amount > 0', name='ck_agenda_appointment_payments_amount'),
    sa.CheckConstraint('refunded_amount >= 0 AND refunded_amount <= amount',
                       name='ck_agenda_appointment_payments_refunded'),
    sa.CheckConstraint("kind IN ('deposit', 'payment')", name='ck_agenda_appointment_payments_kind'),
    sa.CheckConstraint("method IN ('cash', 'card', 'transfer', 'other', 'mercadopago')",
                       name='ck_agenda_appointment_payments_method'),
    sa.CheckConstraint("status IN ('pending', 'confirmed', 'refunded', 'cancelled')",
                       name='ck_agenda_appointment_payments_status'),
    sa.ForeignKeyConstraint(['appointment_id'], ['agenda_appointments.id'], ),
    sa.ForeignKeyConstraint(['cancelled_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'provider_payment_id', name='uq_agenda_appointment_payments_provider')
    )
    with op.batch_alter_table('agenda_appointment_payments', schema=None) as batch_op:
        batch_op.create_index('ix_agenda_appointment_payments_appointment', ['appointment_id'], unique=False)
        batch_op.create_index('ix_agenda_appointment_payments_tenant_paid', ['tenant_id', 'paid_at'], unique=False)

    op.create_table('agenda_payment_refunds',
    sa.Column('id', _PK, autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('payment_id', sa.BigInteger(), nullable=False),
    sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('reason', sa.String(length=300), nullable=True),
    sa.Column('source', sa.String(length=15), nullable=False),
    sa.Column('provider_refund_id', sa.String(length=40), nullable=True),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint('amount > 0', name='ck_agenda_payment_refunds_amount'),
    sa.CheckConstraint("source IN ('manual', 'mercadopago', 'provider')", name='ck_agenda_payment_refunds_source'),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['payment_id'], ['agenda_appointment_payments.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('agenda_payment_refunds', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_agenda_payment_refunds_payment_id'), ['payment_id'], unique=False)

    op.create_table('agenda_payment_links',
    sa.Column('id', _PK, autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('appointment_id', sa.BigInteger(), nullable=False),
    sa.Column('public_id', sa.String(length=40), nullable=False),
    sa.Column('external_reference', sa.String(length=64), nullable=False),
    sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('description', sa.String(length=200), nullable=False),
    sa.Column('preference_id', sa.String(length=120), nullable=True),
    sa.Column('checkout_url', sa.String(length=500), nullable=True),
    sa.Column('live_mode', sa.Boolean(), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('provider_payment_id', sa.String(length=40), nullable=True),
    sa.Column('provider_status', sa.String(length=30), nullable=True),
    sa.Column('payment_id', sa.BigInteger(), nullable=True),
    sa.Column('expires_at', sa.DateTime(), nullable=False),
    sa.Column('paid_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('last_checked_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint('amount > 0', name='ck_agenda_payment_links_amount'),
    sa.CheckConstraint("status IN ('open', 'paid', 'cancelled', 'expired')", name='ck_agenda_payment_links_status'),
    sa.ForeignKeyConstraint(['appointment_id'], ['agenda_appointments.id'], ),
    sa.ForeignKeyConstraint(['payment_id'], ['agenda_appointment_payments.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('external_reference'),
    sa.UniqueConstraint('public_id')
    )
    with op.batch_alter_table('agenda_payment_links', schema=None) as batch_op:
        batch_op.create_index('ix_agenda_payment_links_appointment', ['appointment_id'], unique=False)
        batch_op.create_index('ix_agenda_payment_links_status', ['status', 'expires_at'], unique=False)

    with op.batch_alter_table('agenda_booking_pages', schema=None) as batch_op:
        batch_op.add_column(sa.Column('online_deposits', sa.Boolean(), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('deposit_hold_minutes', sa.SmallInteger(), server_default='30', nullable=False))


def downgrade():
    with op.batch_alter_table('agenda_booking_pages', schema=None) as batch_op:
        batch_op.drop_column('deposit_hold_minutes')
        batch_op.drop_column('online_deposits')
    # Borrar la tabla elimina sus índices (MySQL no permite quitar antes los que usa una llave foránea).
    op.drop_table('agenda_payment_links')
    op.drop_table('agenda_payment_refunds')
    op.drop_table('agenda_appointment_payments')
