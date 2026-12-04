"""AGENDA-CORE-02: sucursales (entidad Core de EasiAcc Suite), horarios, excepciones y recursos de Agenda.

- ``branches`` es Core (decisión D-04): hoy la usa EasiAcc Agenda; POS y Vet la reutilizarán.
- Las horas de ``branch_schedules`` y ``schedule_exceptions`` son **hora local** de la zona IANA de la sucursal.
  Las fechas y horas absolutas (citas, S5) se guardarán en UTC.
- Nada se borra: sucursales y recursos se desactivan (``status``); solo las excepciones se eliminan.
"""
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Index, UniqueConstraint

from app.extensions import db


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


_PK = db.BigInteger().with_variant(db.Integer, "sqlite")


class Branch(db.Model):
    __tablename__ = "branches"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    slug = db.Column(db.String(80), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="active", server_default="active")
    timezone = db.Column(db.String(64), nullable=False)
    phone = db.Column(db.String(30), nullable=True)
    email = db.Column(db.String(160), nullable=True)
    address_line = db.Column(db.String(200), nullable=True)
    neighborhood = db.Column(db.String(120), nullable=True)
    city = db.Column(db.String(120), nullable=True)
    state = db.Column(db.String(120), nullable=True)
    postal_code = db.Column(db.String(10), nullable=True)
    country = db.Column(db.String(2), nullable=False, default="MX", server_default="MX")
    latitude = db.Column(db.Numeric(9, 6), nullable=True)
    longitude = db.Column(db.Numeric(9, 6), nullable=True)
    notes = db.Column(db.String(500), nullable=True)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("tenant_id", "slug", name="uq_branches_tenant_slug"),
        UniqueConstraint("tenant_id", "name", name="uq_branches_tenant_name"),
        CheckConstraint("status IN ('active','inactive')", name="ck_branches_status"),
    )


class BranchSchedule(db.Model):
    """Horario semanal: uno o más intervalos por día (``weekday`` 0 = lunes … 6 = domingo), en hora local."""
    __tablename__ = "branch_schedules"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    branch_id = db.Column(db.BigInteger, db.ForeignKey("branches.id"), nullable=False)
    weekday = db.Column(db.SmallInteger, nullable=False)
    opens_at = db.Column(db.Time, nullable=False)
    closes_at = db.Column(db.Time, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        Index("ix_branch_schedules_tenant_branch_weekday", "tenant_id", "branch_id", "weekday"),
        CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_branch_schedules_weekday"),
        CheckConstraint("opens_at < closes_at", name="ck_branch_schedules_range"),
    )


class ScheduleException(db.Model):
    """Día(s) cerrados u horario especial de una sucursal (festivos, inventario, eventos). Fechas locales inclusivas."""
    __tablename__ = "schedule_exceptions"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    branch_id = db.Column(db.BigInteger, db.ForeignKey("branches.id"), nullable=False)
    starts_on = db.Column(db.Date, nullable=False)
    ends_on = db.Column(db.Date, nullable=False)
    kind = db.Column(db.String(20), nullable=False)
    opens_at = db.Column(db.Time, nullable=True)
    closes_at = db.Column(db.Time, nullable=True)
    reason = db.Column(db.String(200), nullable=True)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        Index("ix_schedule_exceptions_tenant_branch_start", "tenant_id", "branch_id", "starts_on"),
        CheckConstraint("kind IN ('closed','special_hours')", name="ck_schedule_exceptions_kind"),
        CheckConstraint("starts_on <= ends_on", name="ck_schedule_exceptions_dates"),
    )


class AgendaResource(db.Model):
    """Recurso físico de una sucursal (cabina, silla, sala, equipo) con capacidad simultánea."""
    __tablename__ = "agenda_resources"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)
    branch_id = db.Column(db.BigInteger, db.ForeignKey("branches.id"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    resource_type = db.Column(db.String(20), nullable=False, default="other")
    capacity = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    status = db.Column(db.String(20), nullable=False, default="active", server_default="active")
    notes = db.Column(db.String(500), nullable=True)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("tenant_id", "branch_id", "name", name="uq_agenda_resources_branch_name"),
        CheckConstraint("status IN ('active','inactive')", name="ck_agenda_resources_status"),
        CheckConstraint("capacity BETWEEN 1 AND 100", name="ck_agenda_resources_capacity"),
    )
