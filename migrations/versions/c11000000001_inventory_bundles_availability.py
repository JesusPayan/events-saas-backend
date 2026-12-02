"""INV-ADV-01 + INV-ADV-02: paquetes de inventario, tiempos de preparación/limpieza y apartados temporales.

Aditiva y no destructiva:
- ``inventory_items.prep_minutes`` y ``cleanup_minutes`` (0 por defecto: la disponibilidad de los
  artículos existentes no cambia hasta que la empresa capture tiempos).
- ``inventory_reservations.expires_at`` (NULL: las reservas existentes siguen confirmadas).
- Tablas nuevas ``inventory_bundles``, ``inventory_bundle_items`` e ``inventory_bundle_reservations``.

Revision ID: c11000000001
Revises: c10000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c11000000001'
down_revision = 'c10000000001'
branch_labels = None
depends_on = None

PK = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')


def upgrade():
    op.add_column('inventory_items', sa.Column('prep_minutes', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('inventory_items', sa.Column('cleanup_minutes', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('inventory_reservations', sa.Column('expires_at', sa.DateTime(), nullable=True))
    op.create_index('ix_reservation_status_expires', 'inventory_reservations', ['status', 'expires_at'])

    op.create_table(
        'inventory_bundles',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False, index=True),
        sa.Column('code', sa.String(60), nullable=False),
        sa.Column('name', sa.String(180), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('rental_price', sa.Numeric(12, 2), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('tenant_id', 'code', name='uq_inventory_bundle_tenant_code'),
        sa.UniqueConstraint('tenant_id', 'id', name='uq_inventory_bundle_tenant_id'),
    )
    op.create_table(
        'inventory_bundle_items',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False, index=True),
        sa.Column('bundle_id', sa.BigInteger(), nullable=False, index=True),
        sa.Column('inventory_item_id', sa.BigInteger(), nullable=False, index=True),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.UniqueConstraint('bundle_id', 'inventory_item_id', name='uq_inventory_bundle_item'),
        sa.CheckConstraint('quantity > 0', name='ck_inventory_bundle_item_quantity'),
        sa.ForeignKeyConstraint(['tenant_id', 'bundle_id'], ['inventory_bundles.tenant_id', 'inventory_bundles.id'],
                                name='fk_inventory_bundle_item_bundle'),
        sa.ForeignKeyConstraint(['tenant_id', 'inventory_item_id'], ['inventory_items.tenant_id', 'inventory_items.id'],
                                name='fk_inventory_bundle_item_item'),
    )
    op.create_table(
        'inventory_bundle_reservations',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False, index=True),
        sa.Column('event_id', sa.BigInteger(), nullable=False, index=True),
        sa.Column('bundle_id', sa.BigInteger(), nullable=False, index=True),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False, server_default='reserved'),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('tenant_id', 'event_id', 'bundle_id', name='uq_inventory_bundle_reservation'),
        sa.CheckConstraint('quantity >= 0', name='ck_inventory_bundle_reservation_quantity'),
        sa.ForeignKeyConstraint(['tenant_id', 'bundle_id'], ['inventory_bundles.tenant_id', 'inventory_bundles.id'],
                                name='fk_inventory_bundle_reservation_bundle'),
        sa.ForeignKeyConstraint(['tenant_id', 'event_id'], ['events.tenant_id', 'events.id'],
                                name='fk_inventory_bundle_reservation_event'),
    )


def downgrade():
    # Solo elimina lo que agrega esta migración.
    op.drop_table('inventory_bundle_reservations')
    op.drop_table('inventory_bundle_items')
    op.drop_table('inventory_bundles')
    op.drop_index('ix_reservation_status_expires', table_name='inventory_reservations')
    op.drop_column('inventory_reservations', 'expires_at')
    op.drop_column('inventory_items', 'cleanup_minutes')
    op.drop_column('inventory_items', 'prep_minutes')
