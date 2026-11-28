"""FIN-01 + TEN-ADM: egresos registrados, fecha de reverso de pagos y estado administrativo de empresas.

Aditiva y no destructiva:
- Crea ``finance_expenses`` y ``finance_expense_revisions`` (vacías: no se generan movimientos
  estimados para historia previa).
- ``billing_mp_payments.reversed_at``: NULL para reversos anteriores (se informan como «sin fecha»).
- ``tenants``: motivo, fecha y actor del último cambio de estado y ``archived_at`` (baja lógica).
- Permisos ``finance.read`` y ``finance.manage`` para los roles owner y admin existentes.

Revision ID: c09000000001
Revises: c08000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c09000000001'
down_revision = 'c08000000001'
branch_labels = None
depends_on = None

PK = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')
NEW_PERMISSIONS = {"finance.read": ("owner", "admin"), "finance.manage": ("owner", "admin")}


def upgrade():
    op.create_table(
        'finance_expenses',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('scope', sa.String(10), nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=True),
        sa.Column('expense_date', sa.Date(), nullable=False),
        sa.Column('amount', sa.Numeric(14, 2), nullable=False),
        sa.Column('currency', sa.String(3), nullable=False, server_default='MXN'),
        sa.Column('category', sa.String(40), nullable=False),
        sa.Column('description', sa.String(500), nullable=False),
        sa.Column('event_id', sa.BigInteger(), sa.ForeignKey('events.id'), nullable=True),
        sa.Column('status', sa.String(10), nullable=False, server_default='active'),
        sa.Column('version', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint("scope IN ('platform', 'tenant')", name='ck_finance_expense_scope'),
        sa.CheckConstraint("status IN ('active', 'voided')", name='ck_finance_expense_status'),
        sa.CheckConstraint('amount > 0', name='ck_finance_expense_amount'),
        sa.CheckConstraint("(scope = 'tenant' AND tenant_id IS NOT NULL) OR "
                           "(scope = 'platform' AND tenant_id IS NULL)", name='ck_finance_expense_owner'),
    )
    op.create_index('ix_finance_expenses_scope_date', 'finance_expenses', ['scope', 'tenant_id', 'expense_date'])
    op.create_table(
        'finance_expense_revisions',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('expense_id', sa.BigInteger(), sa.ForeignKey('finance_expenses.id'), nullable=False),
        sa.Column('action', sa.String(20), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('reason', sa.String(500), nullable=True),
        sa.Column('before', sa.JSON(), nullable=True),
        sa.Column('after', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_finance_expense_revisions_expense_id', 'finance_expense_revisions', ['expense_id'])

    with op.batch_alter_table('billing_mp_payments') as batch:
        batch.add_column(sa.Column('reversed_at', sa.DateTime(), nullable=True))
    with op.batch_alter_table('tenants') as batch:
        batch.add_column(sa.Column('status_reason', sa.String(500), nullable=True))
        batch.add_column(sa.Column('status_changed_at', sa.DateTime(), nullable=True))
        batch.add_column(sa.Column('status_changed_by', sa.BigInteger(), nullable=True))
        batch.add_column(sa.Column('archived_at', sa.DateTime(), nullable=True))
        batch.create_foreign_key('fk_tenants_status_changed_by', 'users', ['status_changed_by'], ['id'])

    conn = op.get_bind()
    for code, role_names in NEW_PERMISSIONS.items():
        if conn.execute(sa.text("SELECT id FROM permissions WHERE code = :code"), {"code": code}).scalar() is None:
            conn.execute(sa.text("INSERT INTO permissions (code) VALUES (:code)"), {"code": code})
        conn.execute(sa.text(
            "INSERT INTO role_permissions (role_id, permission_id) "
            "SELECT r.id, p.id FROM roles r JOIN permissions p ON p.code = :code "
            "WHERE r.name IN :names AND NOT EXISTS ("
            "  SELECT 1 FROM role_permissions rp WHERE rp.role_id = r.id AND rp.permission_id = p.id)"
        ).bindparams(sa.bindparam("names", expanding=True)), {"code": code, "names": list(role_names)})


def downgrade():
    conn = op.get_bind()
    conn.execute(sa.text(
        "DELETE FROM role_permissions WHERE permission_id IN "
        "(SELECT id FROM (SELECT id FROM permissions WHERE code IN ('finance.read', 'finance.manage')) AS p)"))
    # Las empresas archivadas vuelven a «suspendida» para que v1.3.0 (que no conoce el archivo)
    # las siga bloqueando; no se borra ninguna empresa.
    conn.execute(sa.text("UPDATE tenants SET status = 'suspended' WHERE status = 'archived'"))
    with op.batch_alter_table('tenants') as batch:
        batch.drop_constraint('fk_tenants_status_changed_by', type_='foreignkey')
        batch.drop_column('archived_at')
        batch.drop_column('status_changed_by')
        batch.drop_column('status_changed_at')
        batch.drop_column('status_reason')
    with op.batch_alter_table('billing_mp_payments') as batch:
        batch.drop_column('reversed_at')
    # Los índices se eliminan con sus tablas (MySQL no permite quitar antes el índice de una FK).
    op.drop_table('finance_expense_revisions')
    op.drop_table('finance_expenses')
