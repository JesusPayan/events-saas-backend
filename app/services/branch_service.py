"""AGENDA-CORE-02: sucursales (Core), horario semanal, excepciones y recursos de EasiAcc Agenda.

Reglas:
- Todo se filtra por ``tenant_id`` (de ``g.tenant_id``); un id de otra empresa responde 404.
- Las horas son **hora local** en la zona IANA de la sucursal; no hay horarios que crucen la medianoche
  (un horario nocturno se captura como dos intervalos: hasta 23:59 y desde 00:00 del día siguiente).
- Una excepción cubre un rango de fechas locales inclusivo y reemplaza el horario semanal de esos días:
  ``closed`` (cerrado) o ``special_hours`` (un intervalo especial). No se permiten excepciones traslapadas.
- Sucursales y recursos no se borran: se desactivan. Toda escritura se audita.
"""
import re
import unicodedata
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from sqlalchemy import func, select

from app.extensions import db
from app.models import Tenant
from app.models.branches import AgendaResource, Branch, BranchSchedule, ScheduleException

STATUSES = ("active", "inactive")
RESOURCE_TYPES = ("room", "chair", "station", "equipment", "other")
EXCEPTION_KINDS = ("closed", "special_hours")
MAX_INTERVALS_PER_DAY = 6
MAX_EXCEPTION_DAYS = 366
MAX_HOURS_RANGE_DAYS = 62
DEFAULT_TIMEZONE = "America/Mazatlan"

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,78}[a-z0-9])?$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^[0-9+()\- ]{7,30}$")
_POSTAL_RE = re.compile(r"^[A-Za-z0-9\- ]{3,10}$")
_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")

BRANCH_TEXT_FIELDS = {  # campo: longitud máxima (opcionales)
    "address_line": 200, "neighborhood": 120, "city": 120, "state": 120, "notes": 500,
}
BRANCH_FIELDS = {"name", "slug", "status", "timezone", "phone", "email", "postal_code", "country",
                 "latitude", "longitude", *BRANCH_TEXT_FIELDS}
RESOURCE_FIELDS = {"branch_id", "name", "resource_type", "capacity", "status", "notes"}


class BranchError(Exception):
    def __init__(self, code, status=422, **extra):
        super().__init__(code)
        self.code, self.status, self.extra = code, status, extra


def _audit(actor_id, action, tenant_id, target_type, target_id, details):
    from app.services.platform_service import record_audit
    record_audit(actor_id, action, tenant_id=tenant_id, target_type=target_type, target_id=str(target_id),
                 details=details)


# ---------------------------------------------------------------------------------------------- utilidades

def zone(name):
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return ZoneInfo(DEFAULT_TIMEZONE)


def today_in(branch):
    return datetime.now(timezone.utc).astimezone(zone(branch.timezone)).date()


def _text(value, field, max_len, *, required=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise BranchError("required_field", field=field)
        return None
    if not isinstance(value, str):
        raise BranchError("invalid_field", field=field)
    value = " ".join(value.split())
    if len(value) > max_len:
        raise BranchError("field_too_long", field=field, max_length=max_len)
    return value


def _parse_time(value, field):
    if not isinstance(value, str) or not _TIME_RE.fullmatch(value):
        raise BranchError("invalid_time", field=field)
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def _parse_date(value, field):
    if not isinstance(value, str):
        raise BranchError("invalid_date", field=field)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise BranchError("invalid_date", field=field) from None


def _fmt_time(value):
    return value.strftime("%H:%M") if value else None


def slugify(text):
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:80].strip("-") or "sucursal"


def _unique_slug(tenant_id, base, exclude_id=None):
    base = base[:72].strip("-") or "sucursal"
    taken = set(db.session.scalars(select(Branch.slug).where(
        Branch.tenant_id == tenant_id, Branch.slug.like(f"{base}%"),
        *( [Branch.id != exclude_id] if exclude_id else [] ))).all())
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def _coordinate(value, field, limit):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise BranchError("invalid_coordinates", field=field)
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise BranchError("invalid_coordinates", field=field) from None
    if not number.is_finite() or abs(number) > limit:
        raise BranchError("invalid_coordinates", field=field)
    return number.quantize(Decimal("0.000001"))


# ---------------------------------------------------------------------------------------------- sucursales

def serialize_branch(branch, *, include_schedule=False):
    data = {
        "id": branch.id, "name": branch.name, "slug": branch.slug, "status": branch.status,
        "timezone": branch.timezone, "phone": branch.phone, "email": branch.email,
        "address_line": branch.address_line, "neighborhood": branch.neighborhood, "city": branch.city,
        "state": branch.state, "postal_code": branch.postal_code, "country": branch.country,
        "latitude": float(branch.latitude) if branch.latitude is not None else None,
        "longitude": float(branch.longitude) if branch.longitude is not None else None,
        "notes": branch.notes,
        "created_at": branch.created_at.isoformat() if branch.created_at else None,
        "updated_at": branch.updated_at.isoformat() if branch.updated_at else None,
    }
    if include_schedule:
        data["schedule"] = serialize_schedule(branch)
    return data


def list_branches(tenant_id, include_inactive=False):
    query = select(Branch).where(Branch.tenant_id == tenant_id)
    if not include_inactive:
        query = query.where(Branch.status == "active")
    return db.session.scalars(query.order_by(Branch.name, Branch.id)).all()


def get_branch(tenant_id, branch_id, *, lock=False):
    query = select(Branch).where(Branch.tenant_id == tenant_id, Branch.id == branch_id)
    if lock:
        query = query.with_for_update()
    branch = db.session.scalar(query)
    if branch is None:
        raise BranchError("branch_not_found", 404)
    return branch


def _apply_branch_fields(branch, tenant_id, payload, *, creating):
    if not isinstance(payload, dict) or (not creating and not payload):
        raise BranchError("invalid_fields")
    unknown = set(payload) - BRANCH_FIELDS
    if unknown:
        raise BranchError("invalid_fields", fields=sorted(unknown))
    changes = {}

    def put(field, value):
        if getattr(branch, field) != value:
            changes[field] = value
            setattr(branch, field, value)

    if creating or "name" in payload:
        name = _text(payload.get("name"), "name", 120, required=True)
        duplicate = db.session.scalar(select(Branch.id).where(
            Branch.tenant_id == tenant_id, func.lower(Branch.name) == name.lower(),
            *([Branch.id != branch.id] if branch.id else [])))
        if duplicate:
            raise BranchError("branch_name_taken", 409)
        put("name", name)
    if "slug" in payload and payload["slug"] not in (None, ""):
        slug = payload["slug"]
        if not isinstance(slug, str) or not _SLUG_RE.fullmatch(slug):
            raise BranchError("invalid_slug", field="slug")
        taken = db.session.scalar(select(Branch.id).where(
            Branch.tenant_id == tenant_id, Branch.slug == slug, *([Branch.id != branch.id] if branch.id else [])))
        if taken:
            raise BranchError("slug_taken", 409)
        put("slug", slug)
    elif creating:
        put("slug", _unique_slug(tenant_id, slugify(branch.name)))
    if "status" in payload:
        if payload["status"] not in STATUSES:
            raise BranchError("invalid_status", field="status")
        put("status", payload["status"])
    if "timezone" in payload or creating:
        tz_name = payload.get("timezone")
        if tz_name in (None, ""):
            if not creating:
                raise BranchError("invalid_timezone", field="timezone")
            tenant = db.session.get(Tenant, tenant_id)
            tz_name = getattr(tenant, "timezone", None) or DEFAULT_TIMEZONE
            if tz_name not in available_timezones():
                tz_name = DEFAULT_TIMEZONE
        elif not isinstance(tz_name, str) or tz_name not in available_timezones():
            raise BranchError("invalid_timezone", field="timezone")
        put("timezone", tz_name)
    if "phone" in payload:
        phone = _text(payload["phone"], "phone", 30)
        if phone and not _PHONE_RE.fullmatch(phone):
            raise BranchError("invalid_phone", field="phone")
        put("phone", phone)
    if "email" in payload:
        email = _text(payload["email"], "email", 160)
        if email and not _EMAIL_RE.fullmatch(email):
            raise BranchError("invalid_email", field="email")
        put("email", email.lower() if email else None)
    if "postal_code" in payload:
        postal = _text(payload["postal_code"], "postal_code", 10)
        if postal and not _POSTAL_RE.fullmatch(postal):
            raise BranchError("invalid_postal_code", field="postal_code")
        put("postal_code", postal)
    if "country" in payload:
        country = payload["country"]
        if not isinstance(country, str) or not _COUNTRY_RE.fullmatch(country.upper()):
            raise BranchError("invalid_country", field="country")
        put("country", country.upper())
    for field, max_len in BRANCH_TEXT_FIELDS.items():
        if field in payload:
            put(field, _text(payload[field], field, max_len))
    if "latitude" in payload:
        put("latitude", _coordinate(payload["latitude"], "latitude", 90))
    if "longitude" in payload:
        put("longitude", _coordinate(payload["longitude"], "longitude", 180))
    if (branch.latitude is None) != (branch.longitude is None):
        raise BranchError("invalid_coordinates", field="latitude")
    return changes


def _audit_value(value):
    if isinstance(value, Decimal):
        return str(value)
    return value


def _check_branch_limit(tenant_id):
    """Límite de sucursales activas del plan de Agenda (derecho ``agenda.branches``; NULL = sin límite).

    Igual que los demás límites, solo se aplica con ``BILLING_ENFORCE_ENTITLEMENTS``. Bloquea la fila de la
    empresa para serializar altas y reactivaciones concurrentes.
    """
    from flask import current_app
    if not current_app.config.get("BILLING_ENFORCE_ENTITLEMENTS", False):
        return
    from app.services.billing.entitlements_service import entitlement
    db.session.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    result = entitlement(tenant_id, "agenda.branches")
    if not result["allowed"]:
        raise BranchError("billing_entitlement_denied", 403, feature_code="agenda.branches",
                          reason=result["reason"], limit=result["limit"], used=result["used"])


def create_branch(tenant_id, actor_id, payload):
    branch = Branch(tenant_id=tenant_id, created_by=actor_id, status="active", country="MX")
    changes = _apply_branch_fields(branch, tenant_id, payload, creating=True)
    if branch.status == "active":
        _check_branch_limit(tenant_id)
    db.session.add(branch)
    db.session.flush()
    _audit(actor_id, "agenda.branch.created", tenant_id, "branch", branch.id,
           {k: _audit_value(v) for k, v in changes.items()})
    db.session.commit()
    return branch


def update_branch(tenant_id, branch_id, actor_id, payload):
    branch = get_branch(tenant_id, branch_id, lock=True)
    changes = _apply_branch_fields(branch, tenant_id, payload, creating=False)
    if changes.get("status") == "active":
        _check_branch_limit(tenant_id)
    if changes:
        branch.updated_by = actor_id
        action = "agenda.branch.updated"
        if set(changes) == {"status"}:
            action = "agenda.branch.activated" if changes["status"] == "active" else "agenda.branch.deactivated"
        _audit(actor_id, action, tenant_id, "branch", branch.id, {k: _audit_value(v) for k, v in changes.items()})
    db.session.commit()
    return branch


# ---------------------------------------------------------------------------------------------- horario semanal

def _schedule_rows(branch):
    return db.session.scalars(select(BranchSchedule).where(
        BranchSchedule.tenant_id == branch.tenant_id, BranchSchedule.branch_id == branch.id)
        .order_by(BranchSchedule.weekday, BranchSchedule.opens_at)).all()


def serialize_schedule(branch):
    return [{"weekday": r.weekday, "opens_at": _fmt_time(r.opens_at), "closes_at": _fmt_time(r.closes_at)}
            for r in _schedule_rows(branch)]


def _validate_intervals(intervals):
    """Ordena y valida: inicio < fin, sin traslapes por día y máximo de intervalos por día."""
    by_day = {}
    for weekday, opens, closes in intervals:
        if opens >= closes:
            raise BranchError("invalid_interval", weekday=weekday)
        by_day.setdefault(weekday, []).append((opens, closes))
    for weekday, items in by_day.items():
        if len(items) > MAX_INTERVALS_PER_DAY:
            raise BranchError("too_many_intervals", weekday=weekday, max=MAX_INTERVALS_PER_DAY)
        items.sort()
        for (_, prev_close), (next_open, _) in zip(items, items[1:]):
            if next_open < prev_close:
                raise BranchError("overlapping_intervals", weekday=weekday)
    return by_day


def set_schedule(tenant_id, branch_id, actor_id, payload):
    """Reemplaza el horario semanal completo. ``{"intervals": []}`` deja la sucursal sin horario (cerrada)."""
    if not isinstance(payload, dict) or set(payload) != {"intervals"} or not isinstance(payload["intervals"], list):
        raise BranchError("invalid_fields")
    parsed = []
    for index, item in enumerate(payload["intervals"]):
        if not isinstance(item, dict) or set(item) != {"weekday", "opens_at", "closes_at"}:
            raise BranchError("invalid_interval", index=index)
        weekday = item["weekday"]
        if isinstance(weekday, bool) or not isinstance(weekday, int) or not 0 <= weekday <= 6:
            raise BranchError("invalid_weekday", index=index)
        parsed.append((weekday, _parse_time(item["opens_at"], f"intervals[{index}].opens_at"),
                       _parse_time(item["closes_at"], f"intervals[{index}].closes_at")))
    by_day = _validate_intervals(parsed)

    branch = get_branch(tenant_id, branch_id, lock=True)
    before = serialize_schedule(branch)
    for row in _schedule_rows(branch):
        db.session.delete(row)
    db.session.flush()
    for weekday in sorted(by_day):
        for opens, closes in by_day[weekday]:
            db.session.add(BranchSchedule(tenant_id=tenant_id, branch_id=branch.id, weekday=weekday,
                                          opens_at=opens, closes_at=closes))
    db.session.flush()
    after = serialize_schedule(branch)
    if after != before:
        branch.updated_by = actor_id
        _audit(actor_id, "agenda.branch.schedule_updated", tenant_id, "branch", branch.id,
               {"before": before, "after": after})
    db.session.commit()
    return after


# ---------------------------------------------------------------------------------------------- excepciones

def serialize_exception(row):
    return {"id": row.id, "branch_id": row.branch_id, "starts_on": row.starts_on.isoformat(),
            "ends_on": row.ends_on.isoformat(), "kind": row.kind, "opens_at": _fmt_time(row.opens_at),
            "closes_at": _fmt_time(row.closes_at), "reason": row.reason,
            "created_at": row.created_at.isoformat() if row.created_at else None}


def list_exceptions(tenant_id, branch_id, date_from=None, date_to=None):
    branch = get_branch(tenant_id, branch_id)
    query = select(ScheduleException).where(ScheduleException.tenant_id == tenant_id,
                                            ScheduleException.branch_id == branch.id)
    if date_from:
        query = query.where(ScheduleException.ends_on >= _parse_date(date_from, "from"))
    if date_to:
        query = query.where(ScheduleException.starts_on <= _parse_date(date_to, "to"))
    return db.session.scalars(query.order_by(ScheduleException.starts_on, ScheduleException.id)).all()


def create_exception(tenant_id, branch_id, actor_id, payload):
    allowed = {"starts_on", "ends_on", "kind", "opens_at", "closes_at", "reason"}
    if not isinstance(payload, dict) or not payload or set(payload) - allowed:
        raise BranchError("invalid_fields")
    starts_on = _parse_date(payload.get("starts_on"), "starts_on")
    ends_on = _parse_date(payload.get("ends_on") or payload.get("starts_on"), "ends_on")
    if ends_on < starts_on:
        raise BranchError("invalid_date_range")
    if (ends_on - starts_on).days + 1 > MAX_EXCEPTION_DAYS:
        raise BranchError("date_range_too_long", max_days=MAX_EXCEPTION_DAYS)
    kind = payload.get("kind")
    if kind not in EXCEPTION_KINDS:
        raise BranchError("invalid_kind", field="kind")
    opens = closes = None
    if kind == "special_hours":
        opens = _parse_time(payload.get("opens_at"), "opens_at")
        closes = _parse_time(payload.get("closes_at"), "closes_at")
        if opens >= closes:
            raise BranchError("invalid_interval")
    elif payload.get("opens_at") or payload.get("closes_at"):
        raise BranchError("hours_not_allowed")
    reason = _text(payload.get("reason"), "reason", 200)

    branch = get_branch(tenant_id, branch_id, lock=True)  # serializa altas concurrentes por sucursal
    if ends_on < today_in(branch):
        raise BranchError("exception_in_past")
    overlap = db.session.scalar(select(ScheduleException.id).where(
        ScheduleException.tenant_id == tenant_id, ScheduleException.branch_id == branch.id,
        ScheduleException.starts_on <= ends_on, ScheduleException.ends_on >= starts_on))
    if overlap:
        raise BranchError("exception_overlap", 409, exception_id=overlap)
    row = ScheduleException(tenant_id=tenant_id, branch_id=branch.id, starts_on=starts_on, ends_on=ends_on,
                            kind=kind, opens_at=opens, closes_at=closes, reason=reason, created_by=actor_id)
    db.session.add(row)
    db.session.flush()
    _audit(actor_id, "agenda.branch.exception_created", tenant_id, "branch", branch.id, serialize_exception(row))
    db.session.commit()
    return row


def delete_exception(tenant_id, branch_id, exception_id, actor_id):
    branch = get_branch(tenant_id, branch_id, lock=True)
    row = db.session.scalar(select(ScheduleException).where(
        ScheduleException.tenant_id == tenant_id, ScheduleException.branch_id == branch.id,
        ScheduleException.id == exception_id))
    if row is None:
        raise BranchError("exception_not_found", 404)
    details = serialize_exception(row)
    db.session.delete(row)
    _audit(actor_id, "agenda.branch.exception_deleted", tenant_id, "branch", branch.id, details)
    db.session.commit()


# ---------------------------------------------------------------------------------------------- horario efectivo

def effective_hours(tenant_id, branch_id, date_from=None, days=14):
    """Horario efectivo por día (hora local): excepciones sobre el horario semanal.

    Base del motor de disponibilidad (S4). Una sucursal inactiva no abre ningún día.
    """
    branch = get_branch(tenant_id, branch_id)
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_HOURS_RANGE_DAYS:
        raise BranchError("invalid_days", max=MAX_HOURS_RANGE_DAYS)
    start = _parse_date(date_from, "from") if date_from else today_in(branch)
    end = start + timedelta(days=days - 1)
    weekly = {}
    for row in _schedule_rows(branch):
        weekly.setdefault(row.weekday, []).append({"opens_at": _fmt_time(row.opens_at),
                                                   "closes_at": _fmt_time(row.closes_at)})
    exceptions = db.session.scalars(select(ScheduleException).where(
        ScheduleException.tenant_id == tenant_id, ScheduleException.branch_id == branch.id,
        ScheduleException.starts_on <= end, ScheduleException.ends_on >= start)).all()
    result = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        exception = next((e for e in exceptions if e.starts_on <= day <= e.ends_on), None)
        if branch.status != "active":
            source, intervals = "branch_inactive", []
        elif exception is not None and exception.kind == "closed":
            source, intervals = "exception_closed", []
        elif exception is not None:
            source = "exception_special_hours"
            intervals = [{"opens_at": _fmt_time(exception.opens_at), "closes_at": _fmt_time(exception.closes_at)}]
        else:
            intervals = weekly.get(day.weekday(), [])
            source = "weekly" if intervals else "weekly_closed"
        result.append({"date": day.isoformat(), "weekday": day.weekday(), "open": bool(intervals),
                       "source": source, "intervals": intervals,
                       "exception_id": exception.id if exception is not None else None,
                       "reason": exception.reason if exception is not None else None})
    return {"branch_id": branch.id, "timezone": branch.timezone, "days": result}


# ---------------------------------------------------------------------------------------------- recursos

def serialize_resource(resource):
    return {"id": resource.id, "branch_id": resource.branch_id, "name": resource.name,
            "resource_type": resource.resource_type, "capacity": resource.capacity, "status": resource.status,
            "notes": resource.notes,
            "created_at": resource.created_at.isoformat() if resource.created_at else None,
            "updated_at": resource.updated_at.isoformat() if resource.updated_at else None}


def list_resources(tenant_id, branch_id=None, include_inactive=False):
    query = select(AgendaResource).where(AgendaResource.tenant_id == tenant_id)
    if branch_id is not None:
        get_branch(tenant_id, branch_id)
        query = query.where(AgendaResource.branch_id == branch_id)
    if not include_inactive:
        query = query.where(AgendaResource.status == "active")
    return db.session.scalars(query.order_by(AgendaResource.branch_id, AgendaResource.name)).all()


def get_resource(tenant_id, resource_id, *, lock=False):
    query = select(AgendaResource).where(AgendaResource.tenant_id == tenant_id, AgendaResource.id == resource_id)
    if lock:
        query = query.with_for_update()
    row = db.session.scalar(query)
    if row is None:
        raise BranchError("resource_not_found", 404)
    return row


def _apply_resource_fields(resource, tenant_id, payload, *, creating):
    if not isinstance(payload, dict) or (not creating and not payload):
        raise BranchError("invalid_fields")
    unknown = set(payload) - RESOURCE_FIELDS
    if unknown:
        raise BranchError("invalid_fields", fields=sorted(unknown))
    if not creating and "branch_id" in payload and payload["branch_id"] != resource.branch_id:
        raise BranchError("branch_change_not_allowed")  # un recurso pertenece a una sola sucursal
    changes = {}

    def put(field, value):
        if getattr(resource, field) != value:
            changes[field] = value
            setattr(resource, field, value)

    if creating:
        branch_id = payload.get("branch_id")
        if isinstance(branch_id, bool) or not isinstance(branch_id, int):
            raise BranchError("required_field", field="branch_id")
        branch = get_branch(tenant_id, branch_id, lock=True)
        if branch.status != "active":
            raise BranchError("branch_inactive", 409)
        put("branch_id", branch.id)
    if creating or "name" in payload:
        name = _text(payload.get("name"), "name", 120, required=True)
        duplicate = db.session.scalar(select(AgendaResource.id).where(
            AgendaResource.tenant_id == tenant_id, AgendaResource.branch_id == resource.branch_id,
            func.lower(AgendaResource.name) == name.lower(),
            *([AgendaResource.id != resource.id] if resource.id else [])))
        if duplicate:
            raise BranchError("resource_name_taken", 409)
        put("name", name)
    if creating or "resource_type" in payload:
        resource_type = payload.get("resource_type", "other")
        if resource_type not in RESOURCE_TYPES:
            raise BranchError("invalid_resource_type", field="resource_type")
        put("resource_type", resource_type)
    if creating or "capacity" in payload:
        capacity = payload.get("capacity", 1)
        if isinstance(capacity, bool) or not isinstance(capacity, int) or not 1 <= capacity <= 100:
            raise BranchError("invalid_capacity", field="capacity")
        put("capacity", capacity)
    if "status" in payload:
        if payload["status"] not in STATUSES:
            raise BranchError("invalid_status", field="status")
        if payload["status"] == "active" and not creating:
            branch = get_branch(tenant_id, resource.branch_id)
            if branch.status != "active":
                raise BranchError("branch_inactive", 409)
        put("status", payload["status"])
    if "notes" in payload:
        put("notes", _text(payload["notes"], "notes", 500))
    return changes


def create_resource(tenant_id, actor_id, payload):
    resource = AgendaResource(tenant_id=tenant_id, created_by=actor_id, status="active")
    changes = _apply_resource_fields(resource, tenant_id, payload, creating=True)
    db.session.add(resource)
    db.session.flush()
    _audit(actor_id, "agenda.resource.created", tenant_id, "agenda_resource", resource.id, changes)
    db.session.commit()
    return resource


def update_resource(tenant_id, resource_id, actor_id, payload):
    resource = get_resource(tenant_id, resource_id, lock=True)
    changes = _apply_resource_fields(resource, tenant_id, payload, creating=False)
    if changes:
        resource.updated_by = actor_id
        _audit(actor_id, "agenda.resource.updated", tenant_id, "agenda_resource", resource.id, changes)
    db.session.commit()
    return resource


def count_active_branches(tenant_id):
    return db.session.scalar(select(func.count()).select_from(Branch).where(
        Branch.tenant_id == tenant_id, Branch.status == "active"))
