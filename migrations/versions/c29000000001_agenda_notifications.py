"""AGENDA-NOTIF-01: avisos a clientes de Agenda (correo y WhatsApp) y su configuración.

Aditiva: tablas nuevas `agenda_notification_settings` y `agenda_notifications`; columnas anulables en
`agenda_appointments` (`public_token_enc`, `whatsapp_opt_in_at`).

Revision ID: c29000000001
Revises: c28000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c29000000001'
down_revision = 'c28000000001'
branch_labels = None
depends_on = None

_PK = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')


def upgrade():
    op.create_table('agenda_notification_settings',
    sa.Column('tenant_id', sa.BigInteger(), autoincrement=False, nullable=False),
    sa.Column('email_enabled', sa.Boolean(), server_default='1', nullable=False),
    sa.Column('remind_24h', sa.Boolean(), server_default='1', nullable=False),
    sa.Column('remind_2h', sa.Boolean(), server_default='0', nullable=False),
    sa.Column('whatsapp_enabled', sa.Boolean(), server_default='0', nullable=False),
    sa.Column('extra_message', sa.String(length=300), nullable=True),
    sa.Column('updated_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id']),
    sa.PrimaryKeyConstraint('tenant_id')
    )
    op.create_table('agenda_notifications',
    sa.Column('id', _PK, autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('appointment_id', sa.BigInteger(), nullable=False),
    sa.Column('event', sa.String(length=20), nullable=False),
    sa.Column('channel', sa.String(length=10), nullable=False),
    sa.Column('dedupe_key', sa.String(length=160), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('skip_reason', sa.String(length=40), nullable=True),
    sa.Column('recipient', sa.String(length=254), nullable=True),
    sa.Column('subject', sa.String(length=200), nullable=True),
    sa.Column('body', sa.Text(), nullable=True),
    sa.Column('appointment_status', sa.String(length=30), nullable=True),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_error', sa.String(length=300), nullable=True),
    sa.Column('provider', sa.String(length=20), nullable=True),
    sa.Column('provider_message_id', sa.String(length=120), nullable=True),
    sa.Column('requested_by', sa.BigInteger(), nullable=True),
    sa.Column('next_attempt_at', sa.DateTime(), nullable=True),
    sa.Column('sent_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("channel IN ('email','whatsapp')", name='ck_agenda_notifications_channel'),
    sa.CheckConstraint("status IN ('queued','sending','sent','failed','skipped')",
                       name='ck_agenda_notifications_status'),
    sa.ForeignKeyConstraint(['appointment_id'], ['agenda_appointments.id']),
    sa.ForeignKeyConstraint(['requested_by'], ['users.id']),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id']),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('dedupe_key')
    )
    with op.batch_alter_table('agenda_notifications', schema=None) as batch_op:
        batch_op.create_index('ix_agenda_notifications_appointment', ['appointment_id'], unique=False)
        batch_op.create_index('ix_agenda_notifications_queue', ['status', 'next_attempt_at'], unique=False)
    with op.batch_alter_table('agenda_appointments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('public_token_enc', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('whatsapp_opt_in_at', sa.DateTime(), nullable=True))


def downgrade():
    with op.batch_alter_table('agenda_appointments', schema=None) as batch_op:
        batch_op.drop_column('whatsapp_opt_in_at')
        batch_op.drop_column('public_token_enc')
    op.drop_table('agenda_notifications')
    op.drop_table('agenda_notification_settings')
