"""AGENDA-BOOKING-01: configuración de reservas y ocupación de la agenda (citas y recursos).

- ``start_at`` / ``end_at`` / ``occupied_*`` / ``hold_expires_at`` son **UTC sin zona** (``DATETIME``); la hora local
  se obtiene con la zona IANA de la sucursal.
- ``occupied_from`` = inicio − preparación; ``occupied_until`` = fin + limpieza. El motor de disponibilidad compara
  siempre contra la ocupación, no contra la hora de la cita.
- En S4 el motor solo **lee** estas tablas; la creación transaccional de citas, el historial de estados y los precios
  congelados llegan en S5 (AGENDA-BOOKING-02).
"""
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Index

from app.extensions import db


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


_PK = db.BigInteger().with_variant(db.Integer, "sqlite")

APPOINTMENT_STATUSES = ("pending_confirmation", "pending_payment", "confirmed", "checked_in", "in_progress",
                        "completed", "canceled", "no_show", "expired")
# Estados que ocupan agenda. ``pending_payment`` solo mientras ``hold_expires_at`` no haya vencido.
BLOCKING_STATUSES = ("pending_confirmation", "pending_payment", "confirmed", "checked_in", "in_progress", "completed")


class AgendaBookingSettings(db.Model):
    """Reglas de reserva por empresa (una fila; si no existe se usan los valores por defecto)."""
    __tablename__ = "agenda_booking_settings"

    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), primary_key=True)
    slot_interval_minutes = db.Column(db.SmallInteger, nullable=False, default=15, server_default="15")
    min_advance_minutes = db.Column(db.Integer, nullable=False, default=60, server_default="60")
    max_advance_days = db.Column(db.SmallInteger, nullable=False, default=60, server_default="60")
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        CheckConstraint("slot_interval_minutes BETWEEN 5 AND 120", name="ck_agenda_booking_settings_interval"),
        CheckConstraint("min_advance_minutes BETWEEN 0 AND 43200", name="ck_agenda_booking_settings_min_advance"),
        CheckConstraint("max_advance_days BETWEEN 1 AND 365", name="ck_agenda_booking_settings_max_days"),
    )


class AgendaAppointment(db.Model):
    """Cita (ocupación de un profesional). En S4 solo la lee el motor de disponibilidad."""
    __tablename__ = "agenda_appointments"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    branch_id = db.Column(db.BigInteger, db.ForeignKey("branches.id"), nullable=False)
    professional_id = db.Column(db.BigInteger, db.ForeignKey("agenda_professionals.id"), nullable=False)
    service_id = db.Column(db.BigInteger, db.ForeignKey("agenda_services.id"), nullable=False)
    variant_id = db.Column(db.BigInteger, db.ForeignKey("agenda_service_variants.id", ondelete="SET NULL"),
                           nullable=True)
    client_id = db.Column(db.BigInteger, db.ForeignKey("clients.id"), nullable=True)
    status = db.Column(db.String(30), nullable=False, default="pending_confirmation")
    start_at = db.Column(db.DateTime, nullable=False)
    end_at = db.Column(db.DateTime, nullable=False)
    occupied_from = db.Column(db.DateTime, nullable=False)
    occupied_until = db.Column(db.DateTime, nullable=False)
    hold_expires_at = db.Column(db.DateTime, nullable=True)
    source = db.Column(db.String(20), nullable=False, default="panel", server_default="panel")
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        CheckConstraint("status IN ('pending_confirmation','pending_payment','confirmed','checked_in','in_progress',"
                        "'completed','canceled','no_show','expired')", name="ck_agenda_appointments_status"),
        CheckConstraint("end_at > start_at", name="ck_agenda_appointments_range"),
        CheckConstraint("occupied_from <= start_at AND occupied_until >= end_at",
                        name="ck_agenda_appointments_occupied"),
        Index("ix_agenda_appointments_pro_occupied", "professional_id", "occupied_from", "occupied_until"),
        Index("ix_agenda_appointments_tenant_start", "tenant_id", "start_at"),
        Index("ix_agenda_appointments_branch_start", "branch_id", "start_at"),
    )


class AgendaAppointmentResource(db.Model):
    """Recurso apartado por una cita durante su ocupación (copiada de la cita para consultar por recurso)."""
    __tablename__ = "agenda_appointment_resources"

    appointment_id = db.Column(db.BigInteger, db.ForeignKey("agenda_appointments.id", ondelete="CASCADE"),
                               primary_key=True)
    resource_id = db.Column(db.BigInteger, db.ForeignKey("agenda_resources.id"), primary_key=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    occupied_from = db.Column(db.DateTime, nullable=False)
    occupied_until = db.Column(db.DateTime, nullable=False)

    __table_args__ = (
        Index("ix_agenda_appointment_resources_occupied", "resource_id", "occupied_from", "occupied_until"),
    )
