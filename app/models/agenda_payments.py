"""AGENDA-PAYMENTS-01: cobros de citas (anticipos y pagos), enlaces de pago en línea y reembolsos.

- ``agenda_appointment_payments``: cada cobro de una cita, manual (efectivo, tarjeta en terminal, transferencia, otro)
  o en línea (Mercado Pago, con la cuenta de la empresa). Nunca se borra: un registro por error se cancela con motivo
  y los reembolsos acumulan ``refunded_amount`` (neto = ``amount - refunded_amount``).
- ``agenda_payment_links``: preferencia de Checkout Pro para pagar el anticipo de una reserva en línea. El pago se
  confirma siempre consultando la API con el token de la empresa (PAY-01), nunca por el contenido de la notificación.
"""
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Index, UniqueConstraint

from app.extensions import db


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


_PK = db.BigInteger().with_variant(db.Integer, "sqlite")

PAYMENT_KINDS = ("deposit", "payment")
MANUAL_METHODS = ("cash", "card", "transfer", "other")
PAYMENT_METHODS = MANUAL_METHODS + ("mercadopago",)
PAYMENT_STATUSES = ("pending", "confirmed", "refunded", "cancelled")
LINK_STATUSES = ("open", "paid", "cancelled", "expired")


class AgendaAppointmentPayment(db.Model):
    __tablename__ = "agenda_appointment_payments"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    appointment_id = db.Column(db.BigInteger, db.ForeignKey("agenda_appointments.id"), nullable=False)
    kind = db.Column(db.String(10), nullable=False)
    method = db.Column(db.String(15), nullable=False)
    status = db.Column(db.String(10), nullable=False, default="confirmed")
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    refunded_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0, server_default="0")
    currency = db.Column(db.String(3), nullable=False)
    reference = db.Column(db.String(80), nullable=True)
    notes = db.Column(db.String(300), nullable=True)
    review_reason = db.Column(db.String(200), nullable=True)  # pago en línea que requiere revisión
    provider_payment_id = db.Column(db.String(40), nullable=True)
    link_id = db.Column(db.BigInteger, nullable=True)
    paid_at = db.Column(db.DateTime, nullable=False)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)  # NULL = en línea
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    cancelled_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    cancelled_at = db.Column(db.DateTime, nullable=True)
    cancel_reason = db.Column(db.String(300), nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_agenda_appointment_payments_amount"),
        CheckConstraint("refunded_amount >= 0 AND refunded_amount <= amount",
                        name="ck_agenda_appointment_payments_refunded"),
        CheckConstraint("kind IN ('deposit', 'payment')", name="ck_agenda_appointment_payments_kind"),
        CheckConstraint("method IN ('cash', 'card', 'transfer', 'other', 'mercadopago')",
                        name="ck_agenda_appointment_payments_method"),
        CheckConstraint("status IN ('pending', 'confirmed', 'refunded', 'cancelled')",
                        name="ck_agenda_appointment_payments_status"),
        UniqueConstraint("tenant_id", "provider_payment_id", name="uq_agenda_appointment_payments_provider"),
        Index("ix_agenda_appointment_payments_appointment", "appointment_id"),
        Index("ix_agenda_appointment_payments_tenant_paid", "tenant_id", "paid_at"),
    )


class AgendaPaymentRefund(db.Model):
    """Cada reembolso (parcial o total) de un cobro: quién, cuándo, cuánto, por qué y cómo se devolvió."""
    __tablename__ = "agenda_payment_refunds"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    payment_id = db.Column(db.BigInteger, db.ForeignKey("agenda_appointment_payments.id"), nullable=False,
                           index=True)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    reason = db.Column(db.String(300), nullable=True)
    source = db.Column(db.String(15), nullable=False)  # manual | mercadopago | provider (informado por MP)
    provider_refund_id = db.Column(db.String(40), nullable=True)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_agenda_payment_refunds_amount"),
        CheckConstraint("source IN ('manual', 'mercadopago', 'provider')", name="ck_agenda_payment_refunds_source"),
    )


class AgendaPaymentLink(db.Model):
    __tablename__ = "agenda_payment_links"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    appointment_id = db.Column(db.BigInteger, db.ForeignKey("agenda_appointments.id"), nullable=False)
    public_id = db.Column(db.String(40), nullable=False, unique=True)
    external_reference = db.Column(db.String(64), nullable=False, unique=True)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    description = db.Column(db.String(200), nullable=False)
    preference_id = db.Column(db.String(120), nullable=True)
    checkout_url = db.Column(db.String(500), nullable=True)
    live_mode = db.Column(db.Boolean, nullable=False, default=False)
    status = db.Column(db.String(10), nullable=False, default="open")
    provider_payment_id = db.Column(db.String(40), nullable=True)
    provider_status = db.Column(db.String(30), nullable=True)
    payment_id = db.Column(db.BigInteger, db.ForeignKey("agenda_appointment_payments.id"), nullable=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    paid_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    last_checked_at = db.Column(db.DateTime, nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_agenda_payment_links_amount"),
        CheckConstraint("status IN ('open', 'paid', 'cancelled', 'expired')", name="ck_agenda_payment_links_status"),
        Index("ix_agenda_payment_links_appointment", "appointment_id"),
        Index("ix_agenda_payment_links_status", "status", "expires_at"),
    )
