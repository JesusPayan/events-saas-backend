"""CUSTOMER-PORTAL-01: enlaces de cotización para el cliente final.

Aditiva: crea ``quote_share_links`` (vacía). Solo se guarda el hash del token.

Revision ID: c15000000001
Revises: c14000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c15000000001'
down_revision = 'c14000000001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'quote_share_links',
        sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False, index=True),
        sa.Column('quote_id', sa.BigInteger(), nullable=False, index=True),
        sa.Column('token_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('revoked_at', sa.DateTime(), nullable=True),
        sa.Column('first_viewed_at', sa.DateTime(), nullable=True),
        sa.Column('last_viewed_at', sa.DateTime(), nullable=True),
        sa.Column('view_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('response', sa.String(20), nullable=True),
        sa.Column('responded_at', sa.DateTime(), nullable=True),
        sa.Column('responder_name', sa.String(180), nullable=True),
        sa.Column('response_message', sa.String(2000), nullable=True),
        sa.ForeignKeyConstraint(['tenant_id', 'quote_id'], ['quotes.tenant_id', 'quotes.id'],
                                name='fk_quote_share_links_quote'),
        sa.CheckConstraint("response IS NULL OR response IN ('accepted', 'changes_requested')",
                           name='ck_quote_share_links_response'),
    )


def downgrade():
    op.drop_table('quote_share_links')
