"""AGENDA-NOTIF-01: avisos a los clientes de Agenda (correo y WhatsApp) y su configuración por empresa.

- ``agenda_notification_settings``: una fila por empresa (sin fila = valores por defecto: correo y recordatorio de
  24 h encendidos, recordatorio de 2 h y WhatsApp apagados).
- ``agenda_notifications``: un aviso por (cita, evento, canal, sufijo) gracias a ``dedupe_key`` única. Se encola en la
  misma transacción que el cambio de la cita y se **redacta al enviarse** con el estado vigente de la cita (si la cita
  cambió y el aviso ya no aplica, se omite con motivo). Guarda lo enviado sin el enlace privado.
"""
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Index

from app.extensions import db


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


_PK = db.BigInteger().with_variant(db.Integer, "sqlite")

EVENTS = ("created", "confirmed", "rescheduled", "canceled", "hold_expired", "reminder_24h", "reminder_2h", "summary")
CHANNELS = ("email", "whatsapp")
STATUSES = ("queued", "sending", "sent", "failed", "skipped")


class AgendaNotificationSettings(db.Model):
    __tablename__ = "agenda_notification_settings"

    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), primary_key=True, autoincrement=False)
    email_enabled = db.Column(db.Boolean, nullable=False, default=True, server_default="1")
    remind_24h = db.Column(db.Boolean, nullable=False, default=True, server_default="1")
    remind_2h = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    whatsapp_enabled = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    extra_message = db.Column(db.String(300), nullable=True)
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class AgendaNotification(db.Model):
    __tablename__ = "agenda_notifications"
    __table_args__ = (
        CheckConstraint("channel IN ('email','whatsapp')", name="ck_agenda_notifications_channel"),
        CheckConstraint("status IN ('queued','sending','sent','failed','skipped')",
                        name="ck_agenda_notifications_status"),
        Index("ix_agenda_notifications_appointment", "appointment_id"),
        Index("ix_agenda_notifications_queue", "status", "next_attempt_at"),
    )

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    appointment_id = db.Column(db.BigInteger, db.ForeignKey("agenda_appointments.id"), nullable=False)
    event = db.Column(db.String(20), nullable=False)
    channel = db.Column(db.String(10), nullable=False)
    dedupe_key = db.Column(db.String(160), nullable=False, unique=True)
    status = db.Column(db.String(10), nullable=False, default="queued")
    skip_reason = db.Column(db.String(40), nullable=True)
    recipient = db.Column(db.String(254), nullable=True)
    subject = db.Column(db.String(200), nullable=True)
    body = db.Column(db.Text, nullable=True)
    appointment_status = db.Column(db.String(30), nullable=True)
    attempts = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    last_error = db.Column(db.String(300), nullable=True)
    provider = db.Column(db.String(20), nullable=True)
    provider_message_id = db.Column(db.String(120), nullable=True)
    requested_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    next_attempt_at = db.Column(db.DateTime, nullable=True)
    sent_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
