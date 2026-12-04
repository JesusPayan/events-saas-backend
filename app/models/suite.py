"""AGENDA-CORE-01: datos de EasiAcc Suite por empresa."""
from app.extensions import db
from app.models.identity import now


class TenantTerminology(db.Model):
    """Término personalizado de una app para una empresa (lista cerrada en ``suite_registry.TERMINOLOGY``).

    Solo se guardan los términos que la empresa cambió; el resto usa el valor por defecto del registro.
    """
    __tablename__ = "tenant_terminology"
    id = db.Column(db.BigInteger().with_variant(db.Integer, "sqlite"), primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    app_code = db.Column(db.String(30), nullable=False)
    term_key = db.Column(db.String(40), nullable=False)
    singular = db.Column(db.String(40), nullable=False)
    plural = db.Column(db.String(40), nullable=False)
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    updated_at = db.Column(db.DateTime, nullable=False, default=now, onupdate=now)
    __table_args__ = (
        db.UniqueConstraint("tenant_id", "app_code", "term_key", name="uq_tenant_terminology_term"),
    )
