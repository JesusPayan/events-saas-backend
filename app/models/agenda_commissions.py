"""AGENDA-COMMISSIONS-01: comisiones de profesionales de EasiAcc Agenda.

- ``agenda_commission_rules``: cuánto gana un profesional por servicio (porcentaje del precio o monto fijo). Alcance
  por profesional y/o servicio (nulo = todos); una regla por alcance (``scope_key``), que se desactiva en lugar de
  borrarse.
- ``agenda_commissions``: comisión **congelada** por partida de una cita completada (tasa, base y monto del momento);
  una por partida (``appointment_item_id`` único). Cambiar una regla no cambia comisiones ya generadas.
- ``agenda_commission_settlements``: liquidación (pago al profesional) de comisiones pendientes de un profesional y
  una moneda. Anular una liquidación exige motivo y regresa sus comisiones a pendientes; nada se borra.
"""
from sqlalchemy import CheckConstraint, Index, UniqueConstraint

from app.extensions import db
from app.models.agenda_booking import utc_now

_PK = db.BigInteger().with_variant(db.Integer, "sqlite")

RATE_TYPES = ("percent", "fixed")
RULE_STATUSES = ("active", "inactive")
SETTLEMENT_STATUSES = ("paid", "voided")


class AgendaCommissionRule(db.Model):
    __tablename__ = "agenda_commission_rules"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    professional_id = db.Column(db.BigInteger, db.ForeignKey("agenda_professionals.id"), nullable=True)
    service_id = db.Column(db.BigInteger, db.ForeignKey("agenda_services.id"), nullable=True)
    scope_key = db.Column(db.String(41), nullable=False)  # "<professional_id|0>:<service_id|0>"
    rate_type = db.Column(db.String(10), nullable=False)
    rate_value = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=True)  # solo para monto fijo
    status = db.Column(db.String(10), nullable=False, default="active", server_default="active")
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("tenant_id", "scope_key", name="uq_agenda_commission_rule_scope"),
        CheckConstraint("rate_type IN ('percent','fixed')", name="ck_agenda_commission_rule_type"),
        CheckConstraint("status IN ('active','inactive')", name="ck_agenda_commission_rule_status"),
    )


class AgendaCommission(db.Model):
    __tablename__ = "agenda_commissions"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    appointment_id = db.Column(db.BigInteger, db.ForeignKey("agenda_appointments.id"), nullable=False)
    appointment_item_id = db.Column(db.BigInteger, db.ForeignKey("agenda_appointment_items.id"), nullable=False,
                                    unique=True)
    professional_id = db.Column(db.BigInteger, db.ForeignKey("agenda_professionals.id"), nullable=False)
    rule_id = db.Column(db.BigInteger, db.ForeignKey("agenda_commission_rules.id"), nullable=True)
    service_name = db.Column(db.String(120), nullable=False)
    service_date = db.Column(db.Date, nullable=False)  # fecha local de la cita en su sucursal
    rate_type = db.Column(db.String(10), nullable=False)
    rate_value = db.Column(db.Numeric(12, 2), nullable=False)
    base_amount = db.Column(db.Numeric(12, 2), nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    settlement_id = db.Column(db.BigInteger, db.ForeignKey("agenda_commission_settlements.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        Index("ix_agenda_commissions_pro", "tenant_id", "professional_id", "settlement_id", "service_date"),
        Index("ix_agenda_commissions_date", "tenant_id", "service_date"),
    )


class AgendaCommissionSettlement(db.Model):
    __tablename__ = "agenda_commission_settlements"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    professional_id = db.Column(db.BigInteger, db.ForeignKey("agenda_professionals.id"), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    date_to = db.Column(db.Date, nullable=False)
    total = db.Column(db.Numeric(12, 2), nullable=False)
    items_count = db.Column(db.Integer, nullable=False)
    notes = db.Column(db.String(300), nullable=True)
    status = db.Column(db.String(10), nullable=False, default="paid", server_default="paid")
    void_reason = db.Column(db.String(300), nullable=True)
    voided_at = db.Column(db.DateTime, nullable=True)
    voided_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        CheckConstraint("status IN ('paid','voided')", name="ck_agenda_commission_settlement_status"),
        Index("ix_agenda_commission_settlements_pro", "tenant_id", "professional_id", "created_at"),
    )
