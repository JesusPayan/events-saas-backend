"""WEB-01 (EasiAcc Web): página pública por empresa, catálogo publicado, galería,
solicitudes de cotización, prospectos, notificaciones y estadísticas diarias.

Principios:
- Un solo registro ``websites`` por empresa; el slug es único en toda la plataforma.
- El catálogo público referencia ofertas o artículos existentes (no se duplica el inventario).
- Las solicitudes públicas son oportunidades comerciales: no reservan inventario, no bloquean
  fechas ni crean contratos o eventos confirmados.
"""
from datetime import datetime, timezone

from app.extensions import db

_PK = db.BigInteger().with_variant(db.Integer, "sqlite")


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Website(db.Model):
    __tablename__ = "websites"
    __table_args__ = (
        db.CheckConstraint("status IN ('draft', 'published')", name="ck_websites_status"),
    )

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, unique=True)
    slug = db.Column(db.String(60), nullable=False, unique=True)
    # Intención de la empresa; la visibilidad real depende además del plan y de la plataforma.
    status = db.Column(db.String(10), nullable=False, default="draft")
    template = db.Column(db.String(30), nullable=False, default="classic")
    draft = db.Column(db.JSON, nullable=False)
    published = db.Column(db.JSON, nullable=True)
    published_at = db.Column(db.DateTime, nullable=True)
    published_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    # Suspensión administrativa por la plataforma (incumplimiento); conserva todo.
    platform_suspended_at = db.Column(db.DateTime, nullable=True)
    platform_suspended_reason = db.Column(db.String(500), nullable=True)
    # Acceso comercial especial otorgado por la plataforma (además del plan).
    grant_until = db.Column(db.DateTime, nullable=True)
    grant_reason = db.Column(db.String(500), nullable=True)
    grant_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    folio_year = db.Column(db.Integer, nullable=False, default=0)
    folio_seq = db.Column(db.Integer, nullable=False, default=0)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class WebsiteMedia(db.Model):
    __tablename__ = "website_media"
    __table_args__ = (
        db.Index("ix_website_media_tenant_kind", "tenant_id", "kind"),
    )

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    # brand | gallery | item
    kind = db.Column(db.String(10), nullable=False)
    # Nombre aleatorio (no adivinable) de los archivos derivados en disco.
    file_key = db.Column(db.String(40), nullable=False, unique=True)
    width = db.Column(db.Integer, nullable=False)
    height = db.Column(db.Integer, nullable=False)
    bytes_total = db.Column(db.Integer, nullable=False)
    caption = db.Column(db.String(200), nullable=True)
    category = db.Column(db.String(60), nullable=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    published = db.Column(db.Boolean, nullable=False, default=True)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class WebsiteCatalogItem(db.Model):
    """Selección pública de una oferta del catálogo (CAT-01) o de un artículo de inventario."""
    __tablename__ = "website_catalog_items"
    __table_args__ = (
        db.CheckConstraint("source_type IN ('offer', 'inventory')", name="ck_web_item_source"),
        db.CheckConstraint("(source_type = 'offer' AND offer_id IS NOT NULL AND inventory_item_id IS NULL) OR "
                           "(source_type = 'inventory' AND inventory_item_id IS NOT NULL AND offer_id IS NULL)",
                           name="ck_web_item_ref"),
        db.UniqueConstraint("tenant_id", "offer_id", name="uq_web_item_offer"),
        db.UniqueConstraint("tenant_id", "inventory_item_id", name="uq_web_item_inventory"),
        db.Index("ix_web_items_public", "tenant_id", "published", "sort_order"),
    )

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    source_type = db.Column(db.String(10), nullable=False)
    offer_id = db.Column(db.BigInteger, db.ForeignKey("catalog_offers.id"), nullable=True)
    inventory_item_id = db.Column(db.BigInteger, db.ForeignKey("inventory_items.id"), nullable=True)
    public_name = db.Column(db.String(180), nullable=False)
    public_description = db.Column(db.String(2000), nullable=True)
    category_label = db.Column(db.String(80), nullable=True)
    # Precio público opcional, capturado por la empresa (nunca costos internos).
    public_price = db.Column(db.Numeric(14, 2), nullable=True)
    price_prefix = db.Column(db.String(20), nullable=True)   # p. ej. «Desde»
    unit_label = db.Column(db.String(40), nullable=True)     # p. ej. «por pieza»
    media_ids = db.Column(db.JSON, nullable=True)
    is_package = db.Column(db.Boolean, nullable=False, default=False)
    package_includes = db.Column(db.String(2000), nullable=True)
    featured = db.Column(db.Boolean, nullable=False, default=False)
    quotable = db.Column(db.Boolean, nullable=False, default=True)
    max_quantity = db.Column(db.Integer, nullable=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    published = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class WebsiteFaq(db.Model):
    __tablename__ = "website_faqs"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)
    question = db.Column(db.String(300), nullable=False)
    answer = db.Column(db.String(2000), nullable=False)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    published = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class WebLead(db.Model):
    """Prospecto por empresa; se identifica por correo o teléfono normalizados."""
    __tablename__ = "web_leads"
    __table_args__ = (
        db.UniqueConstraint("tenant_id", "email_norm", name="uq_web_leads_email"),
        db.Index("ix_web_leads_phone", "tenant_id", "phone_norm"),
    )

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    full_name = db.Column(db.String(180), nullable=False)
    email = db.Column(db.String(254), nullable=True)
    email_norm = db.Column(db.String(254), nullable=True)
    phone = db.Column(db.String(30), nullable=True)
    phone_norm = db.Column(db.String(20), nullable=True)
    whatsapp = db.Column(db.String(30), nullable=True)
    client_id = db.Column(db.BigInteger, db.ForeignKey("clients.id"), nullable=True)
    marketing_consent = db.Column(db.Boolean, nullable=False, default=False)
    marketing_consent_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)


REQUEST_STATUSES = ("new", "pending_contact", "contacted", "analysis", "quote_sent", "negotiation",
                    "won", "lost", "cancelled")
SOURCES = ("landing", "whatsapp", "facebook", "instagram", "google", "qr", "campaign", "direct", "other")


class WebQuoteRequest(db.Model):
    __tablename__ = "web_quote_requests"
    __table_args__ = (
        db.UniqueConstraint("tenant_id", "folio", name="uq_web_requests_folio"),
        db.Index("ix_web_requests_tenant_status", "tenant_id", "status", "created_at"),
        db.Index("ix_web_requests_dedupe", "tenant_id", "dedupe_hash", "created_at"),
        db.CheckConstraint("origin IN ('web', 'manual')", name="ck_web_requests_origin"),
        db.CheckConstraint("probability IS NULL OR (probability >= 0 AND probability <= 100)",
                           name="ck_web_requests_probability"),
        db.CheckConstraint("estimated_value IS NULL OR estimated_value >= 0", name="ck_web_requests_value"),
    )

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    lead_id = db.Column(db.BigInteger, db.ForeignKey("web_leads.id"), nullable=False)
    folio = db.Column(db.String(30), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="new")
    event_type = db.Column(db.String(60), nullable=True)
    event_date = db.Column(db.Date, nullable=True)
    start_time = db.Column(db.String(5), nullable=True)
    end_time = db.Column(db.String(5), nullable=True)
    guests = db.Column(db.Integer, nullable=True)
    location = db.Column(db.String(255), nullable=True)
    budget = db.Column(db.Numeric(14, 2), nullable=True)
    comments = db.Column(db.String(2000), nullable=True)
    preferred_contact = db.Column(db.String(10), nullable=True)
    source = db.Column(db.String(20), nullable=False, default="landing")
    utm = db.Column(db.JSON, nullable=True)
    referrer_host = db.Column(db.String(120), nullable=True)
    # Solo las solicitudes del sitio público (origin = web) registran aceptación del aviso de privacidad.
    privacy_accepted_at = db.Column(db.DateTime, nullable=True)
    privacy_hash = db.Column(db.String(64), nullable=True)
    dedupe_hash = db.Column(db.String(64), nullable=False)
    assigned_to = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    next_contact_at = db.Column(db.DateTime, nullable=True)
    lost_reason = db.Column(db.String(500), nullable=True)
    first_contact_at = db.Column(db.DateTime, nullable=True)
    client_id = db.Column(db.BigInteger, db.ForeignKey("clients.id"), nullable=True)
    event_id = db.Column(db.BigInteger, db.ForeignKey("events.id"), nullable=True)
    quote_id = db.Column(db.BigInteger, db.ForeignKey("quotes.id"), nullable=True)
    # SALES-ADV-01: datos de la oportunidad en el pipeline de ventas.
    origin = db.Column(db.String(10), nullable=False, default="web", server_default="web")
    title = db.Column(db.String(180), nullable=True)
    estimated_value = db.Column(db.Numeric(14, 2), nullable=True)
    probability = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class WebQuoteRequestItem(db.Model):
    __tablename__ = "web_quote_request_items"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    request_id = db.Column(db.BigInteger, db.ForeignKey("web_quote_requests.id"), nullable=False, index=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    catalog_item_id = db.Column(db.BigInteger, db.ForeignKey("website_catalog_items.id"), nullable=True)
    name_snapshot = db.Column(db.String(180), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=1)


class WebLeadActivity(db.Model):
    __tablename__ = "web_lead_activities"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    request_id = db.Column(db.BigInteger, db.ForeignKey("web_quote_requests.id"), nullable=False, index=True)
    # note | call | followup | whatsapp | email | status | system
    kind = db.Column(db.String(12), nullable=False)
    body = db.Column(db.String(2000), nullable=True)
    data = db.Column(db.JSON, nullable=True)
    actor_id = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class TenantNotification(db.Model):
    """Notificación dentro de la aplicación, por usuario destinatario."""
    __tablename__ = "tenant_notifications"
    __table_args__ = (
        db.UniqueConstraint("user_id", "dedupe_key", name="uq_tenant_notifications_dedupe"),
        db.Index("ix_tenant_notifications_inbox", "tenant_id", "user_id", "read_at"),
    )

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    user_id = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    kind = db.Column(db.String(40), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    body = db.Column(db.String(500), nullable=True)
    link = db.Column(db.String(200), nullable=True)
    dedupe_key = db.Column(db.String(120), nullable=False)
    read_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class NotificationDelivery(db.Model):
    """Envío por correo con trazabilidad, reintentos e idempotencia."""
    __tablename__ = "notification_deliveries"
    __table_args__ = (
        db.Index("ix_notification_deliveries_pending", "status", "next_attempt_at"),
    )

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=True)
    channel = db.Column(db.String(10), nullable=False, default="email")
    recipient = db.Column(db.String(254), nullable=False)
    subject = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    dedupe_key = db.Column(db.String(160), nullable=False, unique=True)
    status = db.Column(db.String(10), nullable=False, default="pending")  # pending | sent | failed
    attempts = db.Column(db.Integer, nullable=False, default=0)
    last_error = db.Column(db.String(300), nullable=True)
    next_attempt_at = db.Column(db.DateTime, nullable=True)
    sent_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class WebsiteDailyStat(db.Model):
    """Contadores diarios agregados (sin cookies ni datos personales)."""
    __tablename__ = "website_daily_stats"

    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), primary_key=True)
    day = db.Column(db.Date, primary_key=True)
    page_views = db.Column(db.Integer, nullable=False, default=0)
    catalog_views = db.Column(db.Integer, nullable=False, default=0)
    requests = db.Column(db.Integer, nullable=False, default=0)
    sources = db.Column(db.JSON, nullable=True)
