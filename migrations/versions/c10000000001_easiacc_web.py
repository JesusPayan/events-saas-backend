"""WEB-01 (EasiAcc Web): página pública por empresa, catálogo publicado, galería, solicitudes de
cotización, prospectos, notificaciones y estadísticas diarias.

Aditiva y no destructiva:
- Crea las tablas nuevas (vacías). No modifica datos comerciales existentes.
- Derecho de plan ``website``: 1 en Empresarial (``enterprise``) y 0 en Básico y Profesional.
  NO cambia precios.
- Permisos ``website.manage`` y ``website.requests`` para owner/admin; ``website.requests`` para staff.

Revision ID: c10000000001
Revises: c09000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c10000000001'
down_revision = 'c09000000001'
branch_labels = None
depends_on = None

PK = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')
NEW_PERMISSIONS = {"website.manage": ("owner", "admin"), "website.requests": ("owner", "admin", "staff")}
PLAN_WEBSITE = {"enterprise": 1, "basic": 0, "professional": 0}


def _ts():
    return [sa.Column('created_at', sa.DateTime(), nullable=False)]


def upgrade():
    op.create_table(
        'websites',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('slug', sa.String(60), nullable=False),
        sa.Column('status', sa.String(10), nullable=False, server_default='draft'),
        sa.Column('template', sa.String(30), nullable=False, server_default='classic'),
        sa.Column('draft', sa.JSON(), nullable=False),
        sa.Column('published', sa.JSON(), nullable=True),
        sa.Column('published_at', sa.DateTime(), nullable=True),
        sa.Column('published_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('platform_suspended_at', sa.DateTime(), nullable=True),
        sa.Column('platform_suspended_reason', sa.String(500), nullable=True),
        sa.Column('grant_until', sa.DateTime(), nullable=True),
        sa.Column('grant_reason', sa.String(500), nullable=True),
        sa.Column('grant_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('folio_year', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('folio_seq', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('tenant_id', name='uq_websites_tenant'),
        sa.UniqueConstraint('slug', name='uq_websites_slug'),
        sa.CheckConstraint("status IN ('draft', 'published')", name='ck_websites_status'),
    )
    op.create_table(
        'website_media',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('kind', sa.String(10), nullable=False),
        sa.Column('file_key', sa.String(40), nullable=False),
        sa.Column('width', sa.Integer(), nullable=False),
        sa.Column('height', sa.Integer(), nullable=False),
        sa.Column('bytes_total', sa.Integer(), nullable=False),
        sa.Column('caption', sa.String(200), nullable=True),
        sa.Column('category', sa.String(60), nullable=True),
        sa.Column('sort_order', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('published', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('file_key', name='uq_website_media_key'),
    )
    op.create_index('ix_website_media_tenant_kind', 'website_media', ['tenant_id', 'kind'])
    op.create_table(
        'website_catalog_items',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('source_type', sa.String(10), nullable=False),
        sa.Column('offer_id', sa.BigInteger(), sa.ForeignKey('catalog_offers.id'), nullable=True),
        sa.Column('inventory_item_id', sa.BigInteger(), sa.ForeignKey('inventory_items.id'), nullable=True),
        sa.Column('public_name', sa.String(180), nullable=False),
        sa.Column('public_description', sa.String(2000), nullable=True),
        sa.Column('category_label', sa.String(80), nullable=True),
        sa.Column('public_price', sa.Numeric(14, 2), nullable=True),
        sa.Column('price_prefix', sa.String(20), nullable=True),
        sa.Column('unit_label', sa.String(40), nullable=True),
        sa.Column('media_ids', sa.JSON(), nullable=True),
        sa.Column('is_package', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('package_includes', sa.String(2000), nullable=True),
        sa.Column('featured', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('quotable', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('max_quantity', sa.Integer(), nullable=True),
        sa.Column('sort_order', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('published', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint("source_type IN ('offer', 'inventory')", name='ck_web_item_source'),
        sa.CheckConstraint("(source_type = 'offer' AND offer_id IS NOT NULL AND inventory_item_id IS NULL) OR "
                           "(source_type = 'inventory' AND inventory_item_id IS NOT NULL AND offer_id IS NULL)",
                           name='ck_web_item_ref'),
        sa.UniqueConstraint('tenant_id', 'offer_id', name='uq_web_item_offer'),
        sa.UniqueConstraint('tenant_id', 'inventory_item_id', name='uq_web_item_inventory'),
    )
    op.create_index('ix_web_items_public', 'website_catalog_items', ['tenant_id', 'published', 'sort_order'])
    op.create_table(
        'website_faqs',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('question', sa.String(300), nullable=False),
        sa.Column('answer', sa.String(2000), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('published', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_website_faqs_tenant_id', 'website_faqs', ['tenant_id'])
    op.create_table(
        'web_leads',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('full_name', sa.String(180), nullable=False),
        sa.Column('email', sa.String(254), nullable=True),
        sa.Column('email_norm', sa.String(254), nullable=True),
        sa.Column('phone', sa.String(30), nullable=True),
        sa.Column('phone_norm', sa.String(20), nullable=True),
        sa.Column('whatsapp', sa.String(30), nullable=True),
        sa.Column('client_id', sa.BigInteger(), sa.ForeignKey('clients.id'), nullable=True),
        sa.Column('marketing_consent', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('marketing_consent_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('tenant_id', 'email_norm', name='uq_web_leads_email'),
    )
    op.create_index('ix_web_leads_phone', 'web_leads', ['tenant_id', 'phone_norm'])
    op.create_table(
        'web_quote_requests',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('lead_id', sa.BigInteger(), sa.ForeignKey('web_leads.id'), nullable=False),
        sa.Column('folio', sa.String(30), nullable=False),
        sa.Column('status', sa.String(20), nullable=False, server_default='new'),
        sa.Column('event_type', sa.String(60), nullable=True),
        sa.Column('event_date', sa.Date(), nullable=True),
        sa.Column('start_time', sa.String(5), nullable=True),
        sa.Column('end_time', sa.String(5), nullable=True),
        sa.Column('guests', sa.Integer(), nullable=True),
        sa.Column('location', sa.String(255), nullable=True),
        sa.Column('budget', sa.Numeric(14, 2), nullable=True),
        sa.Column('comments', sa.String(2000), nullable=True),
        sa.Column('preferred_contact', sa.String(10), nullable=True),
        sa.Column('source', sa.String(20), nullable=False, server_default='landing'),
        sa.Column('utm', sa.JSON(), nullable=True),
        sa.Column('referrer_host', sa.String(120), nullable=True),
        sa.Column('privacy_accepted_at', sa.DateTime(), nullable=False),
        sa.Column('privacy_hash', sa.String(64), nullable=True),
        sa.Column('dedupe_hash', sa.String(64), nullable=False),
        sa.Column('assigned_to', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('next_contact_at', sa.DateTime(), nullable=True),
        sa.Column('lost_reason', sa.String(500), nullable=True),
        sa.Column('first_contact_at', sa.DateTime(), nullable=True),
        sa.Column('client_id', sa.BigInteger(), sa.ForeignKey('clients.id'), nullable=True),
        sa.Column('event_id', sa.BigInteger(), sa.ForeignKey('events.id'), nullable=True),
        sa.Column('quote_id', sa.BigInteger(), sa.ForeignKey('quotes.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('tenant_id', 'folio', name='uq_web_requests_folio'),
    )
    op.create_index('ix_web_requests_tenant_status', 'web_quote_requests', ['tenant_id', 'status', 'created_at'])
    op.create_index('ix_web_requests_dedupe', 'web_quote_requests', ['tenant_id', 'dedupe_hash', 'created_at'])
    op.create_table(
        'web_quote_request_items',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('request_id', sa.BigInteger(), sa.ForeignKey('web_quote_requests.id'), nullable=False),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('catalog_item_id', sa.BigInteger(), sa.ForeignKey('website_catalog_items.id'), nullable=True),
        sa.Column('name_snapshot', sa.String(180), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=False, server_default='1'),
    )
    op.create_index('ix_web_quote_request_items_request_id', 'web_quote_request_items', ['request_id'])
    op.create_table(
        'web_lead_activities',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('request_id', sa.BigInteger(), sa.ForeignKey('web_quote_requests.id'), nullable=False),
        sa.Column('kind', sa.String(12), nullable=False),
        sa.Column('body', sa.String(2000), nullable=True),
        sa.Column('data', sa.JSON(), nullable=True),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_web_lead_activities_request_id', 'web_lead_activities', ['request_id'])
    op.create_table(
        'tenant_notifications',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('user_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('kind', sa.String(40), nullable=False),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('body', sa.String(500), nullable=True),
        sa.Column('link', sa.String(200), nullable=True),
        sa.Column('dedupe_key', sa.String(120), nullable=False),
        sa.Column('read_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('user_id', 'dedupe_key', name='uq_tenant_notifications_dedupe'),
    )
    op.create_index('ix_tenant_notifications_inbox', 'tenant_notifications', ['tenant_id', 'user_id', 'read_at'])
    op.create_table(
        'notification_deliveries',
        sa.Column('id', PK, primary_key=True, autoincrement=True),
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), nullable=True),
        sa.Column('channel', sa.String(10), nullable=False, server_default='email'),
        sa.Column('recipient', sa.String(254), nullable=False),
        sa.Column('subject', sa.String(200), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('dedupe_key', sa.String(160), nullable=False),
        sa.Column('status', sa.String(10), nullable=False, server_default='pending'),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('last_error', sa.String(300), nullable=True),
        sa.Column('next_attempt_at', sa.DateTime(), nullable=True),
        sa.Column('sent_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('dedupe_key', name='uq_notification_deliveries_key'),
    )
    op.create_index('ix_notification_deliveries_pending', 'notification_deliveries', ['status', 'next_attempt_at'])
    op.create_table(
        'website_daily_stats',
        sa.Column('tenant_id', sa.BigInteger(), sa.ForeignKey('tenants.id'), primary_key=True),
        sa.Column('day', sa.Date(), primary_key=True),
        sa.Column('page_views', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('catalog_views', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('requests', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('sources', sa.JSON(), nullable=True),
    )

    conn = op.get_bind()
    for code, limit in PLAN_WEBSITE.items():
        plan_id = conn.execute(sa.text("SELECT id FROM billing_plans WHERE code = :c"), {"c": code}).scalar()
        if plan_id is None:
            continue
        exists = conn.execute(sa.text("SELECT id FROM billing_plan_entitlements WHERE plan_id = :p AND "
                                      "feature_code = 'website'"), {"p": plan_id}).scalar()
        if exists is None:
            conn.execute(sa.text("INSERT INTO billing_plan_entitlements (plan_id, feature_code, limit_value) "
                                 "VALUES (:p, 'website', :v)"), {"p": plan_id, "v": limit})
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
        "(SELECT id FROM (SELECT id FROM permissions WHERE code IN ('website.manage', 'website.requests')) AS p)"))
    conn.execute(sa.text("DELETE FROM billing_plan_entitlements WHERE feature_code = 'website'"))
    # Los índices se eliminan con sus tablas (MySQL no permite quitar antes el índice de una FK).
    for table in ('website_daily_stats', 'notification_deliveries', 'tenant_notifications', 'web_lead_activities',
                  'web_quote_request_items', 'web_quote_requests', 'web_leads', 'website_faqs',
                  'website_catalog_items', 'website_media', 'websites'):
        op.drop_table(table)
