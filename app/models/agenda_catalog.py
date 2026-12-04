"""AGENDA-CATALOG-01: servicios y profesionales de EasiAcc Agenda.

- Precios en ``DECIMAL(12,2)``, moneda MXN o USD (sin conversión). El precio es el que paga el cliente final.
- Los horarios de profesionales son **hora local** de la sucursal donde atienden (igual que ``branch_schedules``).
- Nada se borra salvo categorías sin uso, variantes y ausencias: servicios y profesionales se desactivan.
"""
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Index, UniqueConstraint

from app.extensions import db


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


_PK = db.BigInteger().with_variant(db.Integer, "sqlite")


class AgendaServiceCategory(db.Model):
    __tablename__ = "agenda_service_categories"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)
    name = db.Column(db.String(80), nullable=False)
    sort_order = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_agenda_service_categories_name"),)


class AgendaService(db.Model):
    __tablename__ = "agenda_services"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)
    category_id = db.Column(db.BigInteger, db.ForeignKey("agenda_service_categories.id"), nullable=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(1000), nullable=True)
    duration_minutes = db.Column(db.Integer, nullable=False)
    buffer_before_minutes = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    buffer_after_minutes = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    price = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False, default="MXN", server_default="MXN")
    deposit_type = db.Column(db.String(10), nullable=False, default="none", server_default="none")
    deposit_value = db.Column(db.Numeric(12, 2), nullable=False, default=0, server_default="0")
    max_clients = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    online_booking = db.Column(db.Boolean, nullable=False, default=True, server_default="1")
    status = db.Column(db.String(20), nullable=False, default="active", server_default="active")
    sort_order = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_agenda_services_name"),
        Index("ix_agenda_services_tenant_status", "tenant_id", "status"),
        CheckConstraint("status IN ('active','inactive')", name="ck_agenda_services_status"),
        CheckConstraint("deposit_type IN ('none','fixed','percent')", name="ck_agenda_services_deposit_type"),
        CheckConstraint("currency IN ('MXN','USD')", name="ck_agenda_services_currency"),
        CheckConstraint("duration_minutes BETWEEN 5 AND 720", name="ck_agenda_services_duration"),
        CheckConstraint("price >= 0 AND deposit_value >= 0", name="ck_agenda_services_amounts"),
    )


class AgendaServiceVariant(db.Model):
    """Variante con duración y precio propios (p. ej. «Cabello largo»); hereda buffers y anticipo del servicio."""
    __tablename__ = "agenda_service_variants"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    service_id = db.Column(db.BigInteger, db.ForeignKey("agenda_services.id"), nullable=False)
    name = db.Column(db.String(80), nullable=False)
    duration_minutes = db.Column(db.Integer, nullable=False)
    price = db.Column(db.Numeric(12, 2), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="active", server_default="active")
    sort_order = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("service_id", "name", name="uq_agenda_service_variants_name"),
        Index("ix_agenda_service_variants_tenant_service", "tenant_id", "service_id"),
        CheckConstraint("status IN ('active','inactive')", name="ck_agenda_service_variants_status"),
        CheckConstraint("duration_minutes BETWEEN 5 AND 720", name="ck_agenda_service_variants_duration"),
        CheckConstraint("price >= 0", name="ck_agenda_service_variants_price"),
    )


class AgendaServiceBranch(db.Model):
    """Sucursales donde se ofrece un servicio."""
    __tablename__ = "agenda_service_branches"

    service_id = db.Column(db.BigInteger, db.ForeignKey("agenda_services.id"), primary_key=True)
    branch_id = db.Column(db.BigInteger, db.ForeignKey("branches.id"), primary_key=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)


class AgendaServiceResource(db.Model):
    """Recurso requerido por un servicio, por **tipo** (la sucursal asigna uno disponible de ese tipo)."""
    __tablename__ = "agenda_service_resources"

    service_id = db.Column(db.BigInteger, db.ForeignKey("agenda_services.id"), primary_key=True)
    resource_type = db.Column(db.String(20), primary_key=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)
    quantity = db.Column(db.SmallInteger, nullable=False, default=1, server_default="1")

    __table_args__ = (CheckConstraint("quantity BETWEEN 1 AND 5", name="ck_agenda_service_resources_quantity"),)


class AgendaProfessional(db.Model):
    __tablename__ = "agenda_professionals"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)
    user_id = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    display_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(160), nullable=True)
    phone = db.Column(db.String(30), nullable=True)
    bio = db.Column(db.String(1000), nullable=True)
    color = db.Column(db.String(7), nullable=False, default="#2563EB", server_default="#2563EB")
    online_booking = db.Column(db.Boolean, nullable=False, default=True, server_default="1")
    status = db.Column(db.String(20), nullable=False, default="active", server_default="active")
    sort_order = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_agenda_professionals_user"),
        UniqueConstraint("tenant_id", "display_name", name="uq_agenda_professionals_name"),
        CheckConstraint("status IN ('active','inactive')", name="ck_agenda_professionals_status"),
    )


class AgendaProfessionalService(db.Model):
    """Servicios que realiza un profesional, con precio o duración especiales opcionales."""
    __tablename__ = "agenda_professional_services"

    professional_id = db.Column(db.BigInteger, db.ForeignKey("agenda_professionals.id"), primary_key=True)
    service_id = db.Column(db.BigInteger, db.ForeignKey("agenda_services.id"), primary_key=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)
    custom_price = db.Column(db.Numeric(12, 2), nullable=True)
    custom_duration_minutes = db.Column(db.Integer, nullable=True)


class AgendaProfessionalBranch(db.Model):
    __tablename__ = "agenda_professional_branches"

    professional_id = db.Column(db.BigInteger, db.ForeignKey("agenda_professionals.id"), primary_key=True)
    branch_id = db.Column(db.BigInteger, db.ForeignKey("branches.id"), primary_key=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)


class AgendaProfessionalSchedule(db.Model):
    """Horario semanal del profesional en una sucursal (hora local de esa sucursal; 0 = lunes)."""
    __tablename__ = "agenda_professional_schedules"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    professional_id = db.Column(db.BigInteger, db.ForeignKey("agenda_professionals.id"), nullable=False)
    branch_id = db.Column(db.BigInteger, db.ForeignKey("branches.id"), nullable=False)
    weekday = db.Column(db.SmallInteger, nullable=False)
    opens_at = db.Column(db.Time, nullable=False)
    closes_at = db.Column(db.Time, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        Index("ix_agenda_professional_schedules_lookup", "tenant_id", "professional_id", "weekday"),
        CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_agenda_professional_schedules_weekday"),
        CheckConstraint("opens_at < closes_at", name="ck_agenda_professional_schedules_range"),
    )


class AgendaProfessionalTimeOff(db.Model):
    """Ausencia del profesional: días completos o un horario (hora local) en cada día del rango."""
    __tablename__ = "agenda_professional_time_off"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    professional_id = db.Column(db.BigInteger, db.ForeignKey("agenda_professionals.id"), nullable=False)
    kind = db.Column(db.String(20), nullable=False)
    starts_on = db.Column(db.Date, nullable=False)
    ends_on = db.Column(db.Date, nullable=False)
    starts_time = db.Column(db.Time, nullable=True)
    ends_time = db.Column(db.Time, nullable=True)
    reason = db.Column(db.String(200), nullable=True)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        Index("ix_agenda_professional_time_off_lookup", "tenant_id", "professional_id", "starts_on"),
        CheckConstraint("kind IN ('vacation','sick','personal','training','other')",
                        name="ck_agenda_professional_time_off_kind"),
        CheckConstraint("starts_on <= ends_on", name="ck_agenda_professional_time_off_dates"),
    )
