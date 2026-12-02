"""INV-ADV-03: partidas de kit de inventario en cotizaciones.

Aditiva: ``quote_items.bundle_id`` (NULL en todas las partidas existentes) con llave foránea
compuesta por empresa hacia ``inventory_bundles`` y la regla de que una partida de kit es de tipo
``custom`` (no cambia la lista de tipos permitidos).

Revision ID: c12000000001
Revises: c11000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c12000000001'
down_revision = 'c11000000001'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('quote_items', sa.Column('bundle_id', sa.BigInteger(), nullable=True))
    op.create_index('ix_quote_items_tenant_bundle', 'quote_items', ['tenant_id', 'bundle_id'])
    op.create_foreign_key('fk_quote_items_bundle_tenant', 'quote_items', 'inventory_bundles',
                          ['tenant_id', 'bundle_id'], ['tenant_id', 'id'])
    op.create_check_constraint('ck_quote_items_bundle_custom', 'quote_items',
                               "bundle_id IS NULL OR item_type = 'custom'")


def downgrade():
    op.drop_constraint('ck_quote_items_bundle_custom', 'quote_items', type_='check')
    op.drop_constraint('fk_quote_items_bundle_tenant', 'quote_items', type_='foreignkey')
    op.drop_index('ix_quote_items_tenant_bundle', table_name='quote_items')
    op.drop_column('quote_items', 'bundle_id')
