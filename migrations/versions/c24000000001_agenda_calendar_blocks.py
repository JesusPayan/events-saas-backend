"""AGENDA-CALENDAR-01: bloqueos de agenda por profesional o por recurso (`agenda_calendar_blocks`).

Aditiva: una tabla nueva.

Revision ID: c24000000001
Revises: c23000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c24000000001'
down_revision = 'c23000000001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('agenda_calendar_blocks',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.BigInteger(), nullable=False),
    sa.Column('branch_id', sa.BigInteger(), nullable=False),
    sa.Column('professional_id', sa.BigInteger(), nullable=True),
    sa.Column('resource_id', sa.BigInteger(), nullable=True),
    sa.Column('starts_at', sa.DateTime(), nullable=False),
    sa.Column('ends_at', sa.DateTime(), nullable=False),
    sa.Column('reason', sa.String(length=200), nullable=True),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('deleted_at', sa.DateTime(), nullable=True),
    sa.Column('deleted_by', sa.BigInteger(), nullable=True),
    sa.CheckConstraint('ends_at > starts_at', name='ck_agenda_calendar_blocks_range'),
    sa.CheckConstraint('(professional_id IS NULL) <> (resource_id IS NULL)', name='ck_agenda_calendar_blocks_target'),
    sa.ForeignKeyConstraint(['branch_id'], ['branches.id'], ),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['deleted_by'], ['users.id'], ),
    sa.ForeignKeyConstraint(['professional_id'], ['agenda_professionals.id'], ),
    sa.ForeignKeyConstraint(['resource_id'], ['agenda_resources.id'], ),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('agenda_calendar_blocks', schema=None) as batch_op:
        batch_op.create_index('ix_agenda_calendar_blocks_branch', ['tenant_id', 'branch_id', 'starts_at'], unique=False)
        batch_op.create_index('ix_agenda_calendar_blocks_pro', ['professional_id', 'starts_at', 'ends_at'], unique=False)
        batch_op.create_index('ix_agenda_calendar_blocks_resource', ['resource_id', 'starts_at', 'ends_at'], unique=False)


def downgrade():
    # Los índices se van con la tabla (MySQL no deja quitar antes los que usan las llaves foráneas).
    op.drop_table('agenda_calendar_blocks')
