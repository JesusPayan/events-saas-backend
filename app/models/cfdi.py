"""AGENDA-BILLING-01 / CFDI-01 (base): datos fiscales de cada empresa y facturas (CFDI) de los cobros de EasiAcc.

La facturación de EasiAcc está separada de la de cada empresa (ADR-C05). El timbrado lo hace un PAC por API (proveedor
pendiente, D-11); aquí solo se guarda el registro, el estado y el folio fiscal. Los certificados (CSD) nunca se guardan
en EasiAcc.
"""
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Index

from app.extensions import db

_PK = db.BigInteger().with_variant(db.Integer, "sqlite")

INVOICE_STATUSES = ("pending", "needs_fiscal_data", "stamping", "stamped", "failed", "canceled")


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TenantFiscalProfile(db.Model):
    """Datos fiscales del receptor (la empresa cliente de EasiAcc). Una fila por empresa."""
    __tablename__ = "tenant_fiscal_profiles"

    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), primary_key=True)
    rfc = db.Column(db.String(13), nullable=False)
    legal_name = db.Column(db.String(254), nullable=False)
    tax_regime = db.Column(db.String(3), nullable=False)    # c_RegimenFiscal del SAT
    postal_code = db.Column(db.String(5), nullable=False)   # domicilio fiscal
    cfdi_use = db.Column(db.String(4), nullable=False)      # c_UsoCFDI del SAT
    email = db.Column(db.String(254), nullable=True)        # a dónde enviar la factura
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class BillingInvoice(db.Model):
    """Factura de un pago de suscripción verificado (``billing_mp_payments``). Una por pago."""
    __tablename__ = "billing_invoices"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    mp_payment_id = db.Column(db.Integer, db.ForeignKey("billing_mp_payments.id"), nullable=False, unique=True)
    product_code = db.Column(db.String(30), nullable=False, default="events", server_default="events")
    status = db.Column(db.String(20), nullable=False, default="pending")
    status_reason = db.Column(db.String(60), nullable=True)
    amount = db.Column(db.Numeric(14, 2), nullable=False)   # total cobrado
    currency = db.Column(db.String(3), nullable=False)
    description = db.Column(db.String(200), nullable=False)
    # Copia de los datos fiscales usados al timbrar (la factura no cambia si la empresa los corrige después).
    recipient = db.Column(db.JSON, nullable=True)
    provider = db.Column(db.String(20), nullable=True)
    provider_invoice_id = db.Column(db.String(120), nullable=True)
    uuid = db.Column(db.String(36), nullable=True, unique=True)  # folio fiscal
    test_mode = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    attempts = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    last_error = db.Column(db.String(300), nullable=True)
    next_attempt_at = db.Column(db.DateTime, nullable=True)
    review_reason = db.Column(db.String(60), nullable=True)  # p. ej. pago reembolsado después de timbrar
    stamped_at = db.Column(db.DateTime, nullable=True)
    canceled_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        CheckConstraint("status IN ('pending','needs_fiscal_data','stamping','stamped','failed','canceled')",
                        name="ck_billing_invoices_status"),
        Index("ix_billing_invoices_tenant", "tenant_id", "id"),
        Index("ix_billing_invoices_queue", "status", "next_attempt_at"),
    )
