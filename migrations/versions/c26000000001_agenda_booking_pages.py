"""AGENDA-PUBLIC-01: página pública de reservas (`agenda_booking_pages`) y `agenda_appointments.public_token_hash`.

Aditiva: una tabla nueva y una columna nullable con índice único.

Revision ID: c26000000001
Revises: c25000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c26000000001'
down_revision = 'c25000000001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('agenda_booking_pages',
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('slug', sa.String(length=60), nullable=False),
    sa.Column('enabled', sa.Boolean(), server_default='0', nullable=False),
    sa.Column('headline', sa.String(length=120), nullable=True),
    sa.Column('welcome_text', sa.String(length=500), nullable=True),
    sa.Column('auto_confirm', sa.Boolean(), server_default='0', nullable=False),
    sa.Column('show_prices', sa.Boolean(), server_default='1', nullable=False),
    sa.Column('updated_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], ),
    sa.PrimaryKeyConstraint('tenant_id'),
    sa.UniqueConstraint('slug')
    )
    with op.batch_alter_table('agenda_appointments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('public_token_hash', sa.String(length=64), nullable=True))
        batch_op.create_unique_constraint('uq_agenda_appointments_public_token', ['public_token_hash'])


def downgrade():
    with op.batch_alter_table('agenda_appointments', schema=None) as batch_op:
        batch_op.drop_constraint('uq_agenda_appointments_public_token', type_='unique')
        batch_op.drop_column('public_token_hash')
    op.drop_table('agenda_booking_pages')
