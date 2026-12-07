"""AGENDA-BOOKING-01: configuración de reservas y ocupación de la agenda (citas y recursos).

- ``start_at`` / ``end_at`` / ``occupied_*`` / ``hold_expires_at`` son **UTC sin zona** (``DATETIME``); la hora local
  se obtiene con la zona IANA de la sucursal.
- ``occupied_from`` = inicio − preparación; ``occupied_until`` = fin + limpieza. El motor de disponibilidad compara
  siempre contra la ocupación, no contra la hora de la cita.
- AGENDA-BOOKING-02 (S5): las citas se crean en una transacción que bloquea profesional y recursos; el precio y el
  anticipo quedan **congelados** en ``agenda_appointment_items``; cada cambio queda en
  ``agenda_appointment_history`` (quién, cuándo, de qué estado a cuál y por qué).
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
    notes = db.Column(db.String(1000), nullable=True)
    cancel_reason = db.Column(db.String(300), nullable=True)
    # AGENDA-CALENDAR-02: cita que forma parte de una serie recurrente (nulo = cita suelta).
    series_id = db.Column(db.BigInteger, db.ForeignKey("agenda_appointment_series.id"), nullable=True)
    # AGENDA-PUBLIC-01: SHA-256 del enlace privado que recibe el cliente para consultar, cancelar o reprogramar su cita
    # en el portal. Se busca por el hash; el enlace no se puede reconstruir desde la base.
    public_token_hash = db.Column(db.String(64), nullable=True, unique=True)
    # AGENDA-NOTIF-01: el mismo enlace cifrado (Fernet, ``AGENDA_LINK_KEYS``) para incluirlo en los avisos que se envían
    # después (confirmación, recordatorios). Sin llaves configuradas queda nulo y los avisos no llevan enlace.
    public_token_enc = db.Column(db.Text, nullable=True)
    # AGENDA-NOTIF-01: el cliente aceptó recibir avisos de esta cita por WhatsApp (nulo = no; se puede retirar).
    whatsapp_opt_in_at = db.Column(db.DateTime, nullable=True)
    # AGENDA-PUBLIC-02: versión de aviso de privacidad y política aceptada al reservar en línea, y cuándo.
    policy_version_id = db.Column(db.BigInteger, db.ForeignKey("agenda_policy_versions.id"), nullable=True)
    consent_at = db.Column(db.DateTime, nullable=True)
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
        Index("ix_agenda_appointments_series", "series_id", "start_at"),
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


class AgendaAppointmentItem(db.Model):
    """Servicio de una cita con precio, duración y anticipo **congelados** al reservar."""
    __tablename__ = "agenda_appointment_items"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    appointment_id = db.Column(db.BigInteger, db.ForeignKey("agenda_appointments.id", ondelete="CASCADE"),
                               nullable=False, index=True)
    service_id = db.Column(db.BigInteger, db.ForeignKey("agenda_services.id"), nullable=False)
    variant_id = db.Column(db.BigInteger, db.ForeignKey("agenda_service_variants.id", ondelete="SET NULL"),
                           nullable=True)
    service_name = db.Column(db.String(120), nullable=False)
    variant_name = db.Column(db.String(80), nullable=True)
    duration_minutes = db.Column(db.Integer, nullable=False)
    price = db.Column(db.Numeric(12, 2), nullable=False)
    deposit_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0, server_default="0")
    currency = db.Column(db.String(3), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class AgendaAppointmentHistory(db.Model):
    """Historial de una cita: creación, cambios de estado y reprogramaciones (``changed_by`` nulo = sistema)."""
    __tablename__ = "agenda_appointment_history"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    appointment_id = db.Column(db.BigInteger, db.ForeignKey("agenda_appointments.id", ondelete="CASCADE"),
                               nullable=False)
    event = db.Column(db.String(20), nullable=False)
    from_status = db.Column(db.String(30), nullable=True)
    to_status = db.Column(db.String(30), nullable=False)
    reason = db.Column(db.String(300), nullable=True)
    details = db.Column(db.JSON, nullable=True)
    changed_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        CheckConstraint("event IN ('created','status_changed','rescheduled')", name="ck_agenda_history_event"),
        Index("ix_agenda_appointment_history_appt", "appointment_id", "created_at"),
    )


class AgendaCalendarBlock(db.Model):
    """AGENDA-CALENDAR-01: bloqueo puntual de la agenda de un profesional **o** de un recurso (comida, junta,
    mantenimiento…). Ocupa como una cita para el motor de disponibilidad. Se retira con ``deleted_at`` (no se borra)."""
    __tablename__ = "agenda_calendar_blocks"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    branch_id = db.Column(db.BigInteger, db.ForeignKey("branches.id"), nullable=False)
    professional_id = db.Column(db.BigInteger, db.ForeignKey("agenda_professionals.id"), nullable=True)
    resource_id = db.Column(db.BigInteger, db.ForeignKey("agenda_resources.id"), nullable=True)
    starts_at = db.Column(db.DateTime, nullable=False)
    ends_at = db.Column(db.DateTime, nullable=False)
    reason = db.Column(db.String(200), nullable=True)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    deleted_at = db.Column(db.DateTime, nullable=True)
    deleted_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)

    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="ck_agenda_calendar_blocks_range"),
        CheckConstraint("(professional_id IS NULL) <> (resource_id IS NULL)", name="ck_agenda_calendar_blocks_target"),
        Index("ix_agenda_calendar_blocks_pro", "professional_id", "starts_at", "ends_at"),
        Index("ix_agenda_calendar_blocks_resource", "resource_id", "starts_at", "ends_at"),
        Index("ix_agenda_calendar_blocks_branch", "tenant_id", "branch_id", "starts_at"),
    )


SERIES_FREQUENCIES = ("weekly", "biweekly", "monthly")


class AgendaAppointmentSeries(db.Model):
    """AGENDA-CALENDAR-02: serie de citas recurrentes. Cada cita de la serie es una cita normal (con su propio bloqueo,
    precio congelado e historial); la serie solo guarda la regla con la que se generaron y permite cancelarlas juntas.
    La hora es **local** de la sucursal: se conserva al cruzar un cambio de horario."""
    __tablename__ = "agenda_appointment_series"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    branch_id = db.Column(db.BigInteger, db.ForeignKey("branches.id"), nullable=False)
    client_id = db.Column(db.BigInteger, db.ForeignKey("clients.id"), nullable=True)
    frequency = db.Column(db.String(10), nullable=False)
    occurrences = db.Column(db.SmallInteger, nullable=False)
    first_date = db.Column(db.Date, nullable=False)
    local_time = db.Column(db.String(5), nullable=False)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        CheckConstraint("frequency IN ('weekly','biweekly','monthly')", name="ck_agenda_appointment_series_frequency"),
        CheckConstraint("occurrences BETWEEN 2 AND 26", name="ck_agenda_appointment_series_occurrences"),
        Index("ix_agenda_appointment_series_tenant", "tenant_id", "created_at"),
    )


class AgendaBookingPage(db.Model):
    """AGENDA-PUBLIC-01: página pública de reservas de la empresa (una por empresa, apagada por defecto).

    ``slug`` es único en toda la plataforma (``/reservar/<slug>``). ``auto_confirm`` decide si una reserva en línea
    entra como ``confirmed`` o ``pending_confirmation``."""
    __tablename__ = "agenda_booking_pages"

    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), primary_key=True)
    slug = db.Column(db.String(60), nullable=False, unique=True)
    enabled = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    headline = db.Column(db.String(120), nullable=True)
    welcome_text = db.Column(db.String(500), nullable=True)
    auto_confirm = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    show_prices = db.Column(db.Boolean, nullable=False, default=True, server_default="1")
    # AGENDA-PUBLIC-02: políticas del negocio (el negocio es el responsable de los datos de sus clientes).
    privacy_url = db.Column(db.String(300), nullable=True)
    privacy_text = db.Column(db.Text, nullable=True)
    policy_text = db.Column(db.Text, nullable=True)
    cancel_notice_minutes = db.Column(db.Integer, nullable=True)  # NULL = la anticipación mínima de reservas
    max_online_reschedules = db.Column(db.SmallInteger, nullable=False, default=2, server_default="2")
    # AGENDA-PAYMENTS-01: cobrar el anticipo en línea (Mercado Pago de la empresa) y minutos para pagarlo.
    online_deposits = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    deposit_hold_minutes = db.Column(db.SmallInteger, nullable=False, default=30, server_default="30")
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class AgendaPolicyVersion(db.Model):
    """AGENDA-PUBLIC-02: copia inmutable del aviso de privacidad y la política que aceptó un cliente.

    Se crea una fila por combinación distinta (``content_hash`` = SHA-256 del contenido) y nunca se modifica ni se
    borra: la cita guarda ``policy_version_id`` y ``consent_at`` como prueba de qué aceptó y cuándo."""
    __tablename__ = "agenda_policy_versions"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    content_hash = db.Column(db.String(64), nullable=False)
    privacy_url = db.Column(db.String(300), nullable=True)
    privacy_text = db.Column(db.Text, nullable=True)
    policy_text = db.Column(db.Text, nullable=True)
    cancel_notice_minutes = db.Column(db.Integer, nullable=False)
    max_online_reschedules = db.Column(db.SmallInteger, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    __table_args__ = (db.UniqueConstraint("tenant_id", "content_hash", name="uq_agenda_policy_versions_hash"),)


WAITLIST_STATUSES = ("waiting", "booked", "canceled", "expired")


class AgendaWaitlistEntry(db.Model):
    """AGENDA-WAITLIST-01: cliente que espera un horario que hoy no está libre.

    El negocio la registra (servicio, sucursal, profesional opcional, rango de fechas y ventana de horas **locales** de
    la sucursal) y, cuando se libera un espacio, ve qué clientes encajan y agenda desde la entrada con el mismo motor de
    reservas (sin atajos: si el horario ya no está libre, se rechaza). ``waiting`` → ``booked`` (con la cita) /
    ``canceled`` / ``expired`` (terminó el rango de fechas).
    """
    __tablename__ = "agenda_waitlist_entries"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    branch_id = db.Column(db.BigInteger, db.ForeignKey("branches.id"), nullable=False)
    service_id = db.Column(db.BigInteger, db.ForeignKey("agenda_services.id"), nullable=False)
    variant_id = db.Column(db.BigInteger, db.ForeignKey("agenda_service_variants.id", ondelete="SET NULL"),
                           nullable=True)
    professional_id = db.Column(db.BigInteger, db.ForeignKey("agenda_professionals.id"), nullable=True)
    client_id = db.Column(db.BigInteger, db.ForeignKey("clients.id"), nullable=False)
    date_from = db.Column(db.Date, nullable=False)
    date_to = db.Column(db.Date, nullable=False)
    time_from = db.Column(db.String(5), nullable=True)  # HH:MM local; nulo = cualquier hora
    time_to = db.Column(db.String(5), nullable=True)
    weekdays = db.Column(db.String(7), nullable=True)  # dígitos 0 (lunes) a 6; nulo = cualquier día
    notes = db.Column(db.String(500), nullable=True)
    status = db.Column(db.String(10), nullable=False, default="waiting", server_default="waiting")
    appointment_id = db.Column(db.BigInteger, db.ForeignKey("agenda_appointments.id"), nullable=True)
    contacted_at = db.Column(db.DateTime, nullable=True)
    contacted_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    close_reason = db.Column(db.String(300), nullable=True)
    closed_at = db.Column(db.DateTime, nullable=True)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        CheckConstraint("status IN ('waiting','booked','canceled','expired')", name="ck_agenda_waitlist_status"),
        CheckConstraint("date_to >= date_from", name="ck_agenda_waitlist_dates"),
        Index("ix_agenda_waitlist_tenant_status", "tenant_id", "status", "date_from"),
        Index("ix_agenda_waitlist_client", "tenant_id", "client_id"),
    )
