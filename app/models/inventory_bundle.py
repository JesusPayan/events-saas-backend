"""INV-ADV-01: paquetes de inventario (kits) y su reserva por evento.

Un paquete no tiene existencias propias: reservarlo reserva sus componentes en las
``inventory_reservations`` del evento (una fila por artículo). ``inventory_bundle_reservations``
guarda cuántos paquetes se reservaron para trazabilidad y para poder liberarlos.
"""
from datetime import datetime, timezone

from app.extensions import db

PK = db.BigInteger().with_variant(db.Integer, "sqlite")


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(value):
    return value.isoformat() + "Z" if value else None


class InventoryBundle(db.Model):
    __tablename__ = "inventory_bundles"

    id = db.Column(PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)
    code = db.Column(db.String(60), nullable=False)
    name = db.Column(db.String(180), nullable=False)
    description = db.Column(db.Text)
    rental_price = db.Column(db.Numeric(12, 2))
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        db.UniqueConstraint("tenant_id", "code", name="uq_inventory_bundle_tenant_code"),
        db.UniqueConstraint("tenant_id", "id", name="uq_inventory_bundle_tenant_id"),
    )

    def to_dict(self, components=None):
        data = {
            "id": self.id, "code": self.code, "name": self.name, "description": self.description,
            "rental_price": str(self.rental_price) if self.rental_price is not None else None,
            "is_active": self.is_active, "created_at": _iso(self.created_at), "updated_at": _iso(self.updated_at),
        }
        if components is not None:
            data["components"] = components
        return data


class InventoryBundleItem(db.Model):
    __tablename__ = "inventory_bundle_items"

    id = db.Column(PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)
    bundle_id = db.Column(db.BigInteger, nullable=False, index=True)
    inventory_item_id = db.Column(db.BigInteger, nullable=False, index=True)
    quantity = db.Column(db.Integer, nullable=False)

    __table_args__ = (
        db.UniqueConstraint("bundle_id", "inventory_item_id", name="uq_inventory_bundle_item"),
        db.CheckConstraint("quantity > 0", name="ck_inventory_bundle_item_quantity"),
        db.ForeignKeyConstraint(["tenant_id", "bundle_id"], ["inventory_bundles.tenant_id", "inventory_bundles.id"],
                                name="fk_inventory_bundle_item_bundle"),
        db.ForeignKeyConstraint(["tenant_id", "inventory_item_id"],
                                ["inventory_items.tenant_id", "inventory_items.id"],
                                name="fk_inventory_bundle_item_item"),
    )


class InventoryBundleReservation(db.Model):
    __tablename__ = "inventory_bundle_reservations"

    id = db.Column(PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)
    event_id = db.Column(db.BigInteger, nullable=False, index=True)
    bundle_id = db.Column(db.BigInteger, nullable=False, index=True)
    quantity = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="reserved", server_default="reserved")
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        db.UniqueConstraint("tenant_id", "event_id", "bundle_id", name="uq_inventory_bundle_reservation"),
        db.CheckConstraint("quantity >= 0", name="ck_inventory_bundle_reservation_quantity"),
        db.ForeignKeyConstraint(["tenant_id", "bundle_id"], ["inventory_bundles.tenant_id", "inventory_bundles.id"],
                                name="fk_inventory_bundle_reservation_bundle"),
        db.ForeignKeyConstraint(["tenant_id", "event_id"], ["events.tenant_id", "events.id"],
                                name="fk_inventory_bundle_reservation_event"),
    )

    def to_dict(self):
        return {"id": self.id, "event_id": self.event_id, "bundle_id": self.bundle_id, "quantity": self.quantity,
                "status": self.status, "created_at": _iso(self.created_at), "updated_at": _iso(self.updated_at)}
