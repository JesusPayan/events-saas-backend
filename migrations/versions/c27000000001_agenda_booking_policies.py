"""AGENDA-PUBLIC-02: políticas de cancelación, aviso de privacidad del negocio y consentimiento al reservar en línea.

Aditiva: tabla nueva `agenda_policy_versions`, columnas nullable (o con valor por defecto) en `agenda_booking_pages`
y `agenda_appointments`.

Revision ID: c27000000001
Revises: c26000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c27000000001'
down_revision = 'c26000000001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('agenda_policy_versions',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('privacy_url', sa.String(length=300), nullable=True),
    sa.Column('privacy_text', sa.Text(), nullable=True),
    sa.Column('policy_text', sa.Text(), nullable=True),
    sa.Column('cancel_notice_minutes', sa.Integer(), nullable=False),
    sa.Column('max_online_reschedules', sa.SmallInteger(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'content_hash', name='uq_agenda_policy_versions_hash')
    )
    with op.batch_alter_table('agenda_booking_pages', schema=None) as batch_op:
        batch_op.add_column(sa.Column('privacy_url', sa.String(length=300), nullable=True))
        batch_op.add_column(sa.Column('privacy_text', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('policy_text', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('cancel_notice_minutes', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('max_online_reschedules', sa.SmallInteger(), server_default='2', nullable=False))
    with op.batch_alter_table('agenda_appointments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('policy_version_id', sa.BigInteger(), nullable=True))
        batch_op.add_column(sa.Column('consent_at', sa.DateTime(), nullable=True))
        batch_op.create_foreign_key('fk_agenda_appointments_policy_version', 'agenda_policy_versions',
                                    ['policy_version_id'], ['id'])


def downgrade():
    with op.batch_alter_table('agenda_appointments', schema=None) as batch_op:
        batch_op.drop_constraint('fk_agenda_appointments_policy_version', type_='foreignkey')
        batch_op.drop_column('consent_at')
        batch_op.drop_column('policy_version_id')
    with op.batch_alter_table('agenda_booking_pages', schema=None) as batch_op:
        batch_op.drop_column('max_online_reschedules')
        batch_op.drop_column('cancel_notice_minutes')
        batch_op.drop_column('policy_text')
        batch_op.drop_column('privacy_text')
        batch_op.drop_column('privacy_url')
    op.drop_table('agenda_policy_versions')
