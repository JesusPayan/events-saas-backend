
from app.extensions import db
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint


class QuoteItem(db.Model):
    __tablename__ = "quote_items"

    id = db.Column(db.BigInteger().with_variant(db.Integer, "sqlite"), primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, nullable=False)
    quote_id = db.Column(db.BigInteger, nullable=False)

    item_type = db.Column(db.String(20), nullable=False)
    inventory_item_id = db.Column(db.BigInteger, nullable=True)

    description = db.Column(db.String(500), nullable=False)
    quantity = db.Column(db.Numeric(12, 2), nullable=False)
    unit_price = db.Column(db.Numeric(14, 2), nullable=False)

    discount_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    tax_rate = db.Column(db.Numeric(7, 4), nullable=False, default=0)
    subtotal = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    tax_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0)
    total = db.Column(db.Numeric(14, 2), nullable=False, default=0)

    sort_order = db.Column(db.Integer, nullable=False, default=0)

    # CAT-01: partidas de servicios y ofertas del catálogo. Las partidas
    # anteriores conservan los valores por defecto (precio confirmado y sin
    # confirmación pendiente), así que sus importes no cambian.
    offer_id = db.Column(db.BigInteger, nullable=True)
    provider_id = db.Column(db.BigInteger, nullable=True)
    category_id = db.Column(db.BigInteger, db.ForeignKey("catalog_categories.id"), nullable=True)
    pricing_mode = db.Column(db.String(20), nullable=True)
    price_status = db.Column(db.String(20), nullable=False, default="confirmed", server_default="confirmed")
    fulfillment_status = db.Column(db.String(30), nullable=False, default="not_required",
                                   server_default="not_required")
    compliance_status = db.Column(db.String(20), nullable=False, default="not_required",
                                  server_default="not_required")
    service_details = db.Column(db.JSON, nullable=True)

    # NET-01: partida que presta otra organización de la red. ``unit_price`` es el
    # precio de venta al cliente; ``cost_unit_price`` es el precio del proveedor.
    supplier_tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=True)
    network_offer_id = db.Column(db.BigInteger, db.ForeignKey("catalog_offers.id"), nullable=True)
    cost_unit_price = db.Column(db.Numeric(14, 2), nullable=True)
    cost_status = db.Column(db.String(20), nullable=True)

    # INV-ADV-03: partida de kit de inventario (tipo "custom"); al aceptar la cotización se
    # reservan sus componentes en el evento.
    bundle_id = db.Column(db.BigInteger, nullable=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "bundle_id"],
            ["inventory_bundles.tenant_id", "inventory_bundles.id"],
            name="fk_quote_items_bundle_tenant",
        ),
        CheckConstraint(
            "bundle_id IS NULL OR item_type = 'custom'",
            name="ck_quote_items_bundle_custom",
        ),
        UniqueConstraint(
            "tenant_id", "id",
            name="uq_quote_items_tenant_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "quote_id"],
            ["quotes.tenant_id", "quotes.id"],
            name="fk_quote_items_quote_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "inventory_item_id"],
            ["inventory_items.tenant_id", "inventory_items.id"],
            name="fk_quote_items_inventory_tenant",
        ),
        CheckConstraint(
            "quantity > 0",
            name="ck_quote_items_quantity_positive",
        ),
        CheckConstraint(
            "unit_price >= 0 AND discount_amount >= 0 "
            "AND subtotal >= 0 AND tax_amount >= 0 AND total >= 0",
            name="ck_quote_items_amounts_nonnegative",
        ),
        CheckConstraint(
            "tax_rate >= 0 AND tax_rate <= 1",
            name="ck_quote_items_tax_rate",
        ),
        CheckConstraint(
            "item_type IN ('inventory', 'service', 'custom')",
            name="ck_quote_items_type",
        ),
        CheckConstraint(
            "(item_type = 'inventory' AND inventory_item_id IS NOT NULL) "
            "OR (item_type <> 'inventory' AND inventory_item_id IS NULL)",
            name="ck_quote_items_inventory_type",
        ),
        db.Index("ix_quote_items_tenant_quote", "tenant_id", "quote_id"),
        # INV-ADV-03 (migración c12000000001).
        db.Index("ix_quote_items_tenant_bundle", "tenant_id", "bundle_id"),
        ForeignKeyConstraint(
            ["tenant_id", "offer_id"],
            ["catalog_offers.tenant_id", "catalog_offers.id"],
            name="fk_quote_items_offer_tenant",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "provider_id"],
            ["providers.tenant_id", "providers.id"],
            name="fk_quote_items_provider_tenant",
        ),
        CheckConstraint(
            "price_status IN ('confirmed', 'pending')",
            name="ck_quote_items_price_status",
        ),
        CheckConstraint(
            "fulfillment_status IN ('not_required', 'pending_confirmation', "
            "'available', 'confirmed', 'unavailable')",
            name="ck_quote_items_fulfillment_status",
        ),
        CheckConstraint(
            "compliance_status IN ('not_required', 'pending', 'approved')",
            name="ck_quote_items_compliance_status",
        ),
        db.Index("ix_quote_items_tenant_provider", "tenant_id", "provider_id"),
        CheckConstraint(
            "cost_status IS NULL OR cost_status IN ('confirmed', 'pending')",
            name="ck_quote_items_cost_status",
        ),
        CheckConstraint(
            "cost_unit_price IS NULL OR cost_unit_price >= 0",
            name="ck_quote_items_cost_nonnegative",
        ),
        CheckConstraint(
            "(supplier_tenant_id IS NULL AND network_offer_id IS NULL) "
            "OR (supplier_tenant_id IS NOT NULL AND network_offer_id IS NOT NULL "
            "AND supplier_tenant_id <> tenant_id AND item_type <> 'inventory')",
            name="ck_quote_items_network",
        ),
        db.Index("ix_quote_items_supplier", "supplier_tenant_id"),
    )

    quote = db.relationship(
        "Quote",
        back_populates="items",
        foreign_keys=[tenant_id, quote_id],
    )
    db.CheckConstraint(
    'discount_amount <= subtotal',
    name='ck_quote_items_discount_limit'
)
