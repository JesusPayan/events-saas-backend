"""SALES-ADV-02: plantillas de cotización (partidas reutilizables por empresa)."""
from datetime import datetime, timezone

from app.extensions import db


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class QuoteTemplate(db.Model):
    __tablename__ = "quote_templates"

    id = db.Column(db.BigInteger().with_variant(db.Integer, "sqlite"), primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(500), nullable=True)
    # Partidas en el mismo formato que acepta POST /quotes (se validan al usarse).
    items = db.Column(db.JSON, nullable=False)
    notes = db.Column(db.Text, nullable=True)
    terms_conditions = db.Column(db.Text, nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        db.UniqueConstraint("tenant_id", "name", name="uq_quote_templates_tenant_name"),
    )

    def to_dict(self):
        return {"id": self.id, "name": self.name, "description": self.description, "items": self.items,
                "item_count": len(self.items or []), "notes": self.notes,
                "terms_conditions": self.terms_conditions, "is_active": self.is_active,
                "created_at": self.created_at.isoformat() if self.created_at else None,
                "updated_at": self.updated_at.isoformat() if self.updated_at else None}
