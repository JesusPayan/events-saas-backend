"""AGENDA-CATALOG-01: profesionales de EasiAcc Agenda (servicios que realizan, sucursales, horario y ausencias).

Reglas:
- Un profesional puede vincularse a un usuario **miembro activo** de la empresa (uno por usuario) o existir sin
  cuenta (p. ej. quien no usa el sistema).
- Solo trabaja en sucursales asignadas; su horario semanal es por sucursal, en hora local de esa sucursal, y no puede
  estar en dos sucursales a la vez (sin traslapes en el mismo día de la semana).
- Ausencias: días completos o un horario en cada día del rango; pueden traslaparse (se restan todas).
- Horario efectivo = horario efectivo de la sucursal ∩ horario del profesional − ausencias. Base del motor (S4).
- Se desactivan, nunca se borran. Toda escritura se audita.
"""
import re
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from app.extensions import db
from app.models import Tenant
from app.models.agenda_catalog import (
    AgendaProfessional, AgendaProfessionalBranch, AgendaProfessionalSchedule, AgendaProfessionalService,
    AgendaProfessionalTimeOff, AgendaService,
)
from app.models.branches import Branch
from app.models.identity import Membership, User
from app.services import branch_service
from app.services.agenda_catalog_service import CatalogError, boolean, duration, id_list, integer, money
from app.services.branch_service import (
    MAX_EXCEPTION_DAYS, MAX_INTERVALS_PER_DAY, STATUSES, _EMAIL_RE, _PHONE_RE, _audit,
    _fmt_time, _parse_date, _parse_time, _text,
)

TIME_OFF_KINDS = ("vacation", "sick", "personal", "training", "other")
_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
PROFESSIONAL_FIELDS = {"display_name", "user_id", "email", "phone", "bio", "color", "online_booking", "status",
                       "sort_order", "branch_ids", "services"}


# ---------------------------------------------------------------------------------------------- lectura

def get_professional(tenant_id, professional_id, *, lock=False):
    query = select(AgendaProfessional).where(AgendaProfessional.tenant_id == tenant_id,
                                             AgendaProfessional.id == professional_id)
    row = db.session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise CatalogError("professional_not_found", 404)
    return row


def _branch_ids(p):
    return sorted(db.session.scalars(select(AgendaProfessionalBranch.branch_id).where(
        AgendaProfessionalBranch.tenant_id == p.tenant_id, AgendaProfessionalBranch.professional_id == p.id)).all())


def _services(p):
    rows = db.session.scalars(select(AgendaProfessionalService).where(
        AgendaProfessionalService.tenant_id == p.tenant_id, AgendaProfessionalService.professional_id == p.id)
        .order_by(AgendaProfessionalService.service_id)).all()
    return [{"service_id": r.service_id,
             "custom_price": str(r.custom_price) if r.custom_price is not None else None,
             "custom_duration_minutes": r.custom_duration_minutes} for r in rows]


def _schedule_rows(p):
    return db.session.scalars(select(AgendaProfessionalSchedule).where(
        AgendaProfessionalSchedule.tenant_id == p.tenant_id, AgendaProfessionalSchedule.professional_id == p.id)
        .order_by(AgendaProfessionalSchedule.weekday, AgendaProfessionalSchedule.opens_at)).all()


def serialize_schedule(p):
    return [{"branch_id": r.branch_id, "weekday": r.weekday, "opens_at": _fmt_time(r.opens_at),
             "closes_at": _fmt_time(r.closes_at)} for r in _schedule_rows(p)]


def serialize_professional(p, *, detail=True):
    data = {"id": p.id, "display_name": p.display_name, "user_id": p.user_id, "email": p.email, "phone": p.phone,
            "bio": p.bio, "color": p.color, "online_booking": p.online_booking, "status": p.status,
            "sort_order": p.sort_order, "branch_ids": _branch_ids(p),
            "created_at": p.created_at.isoformat() if p.created_at else None,
            "updated_at": p.updated_at.isoformat() if p.updated_at else None}
    if detail:
        data["services"] = _services(p)
        data["schedule"] = serialize_schedule(p)
    return data


def list_professionals(tenant_id, *, include_inactive=False, branch_id=None, service_id=None):
    query = select(AgendaProfessional).where(AgendaProfessional.tenant_id == tenant_id)
    if not include_inactive:
        query = query.where(AgendaProfessional.status == "active")
    if branch_id is not None:
        query = query.where(AgendaProfessional.id.in_(select(AgendaProfessionalBranch.professional_id).where(
            AgendaProfessionalBranch.tenant_id == tenant_id, AgendaProfessionalBranch.branch_id == branch_id)))
    if service_id is not None:
        query = query.where(AgendaProfessional.id.in_(select(AgendaProfessionalService.professional_id).where(
            AgendaProfessionalService.tenant_id == tenant_id, AgendaProfessionalService.service_id == service_id)))
    return db.session.scalars(query.order_by(AgendaProfessional.sort_order, AgendaProfessional.display_name)).all()


def linkable_members(tenant_id):
    """Miembros activos de la empresa que aún no tienen ficha de profesional (para vincular)."""
    linked = select(AgendaProfessional.user_id).where(AgendaProfessional.tenant_id == tenant_id,
                                                      AgendaProfessional.user_id.is_not(None))
    rows = db.session.execute(select(User.id, User.email).join(Membership, Membership.user_id == User.id).where(
        Membership.tenant_id == tenant_id, Membership.status == "active", User.id.not_in(linked))
        .order_by(User.email)).all()
    return [{"user_id": r.id, "email": r.email} for r in rows]


# ---------------------------------------------------------------------------------------------- escritura

def _check_professional_limit(tenant_id):
    """Profesionales activos del plan de Agenda (derecho ``agenda.professionals``; NULL = sin límite)."""
    from flask import current_app
    if not current_app.config.get("BILLING_ENFORCE_ENTITLEMENTS", False):
        return
    from app.services.billing.entitlements_service import entitlement
    db.session.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    result = entitlement(tenant_id, "agenda.professionals")
    if not result["allowed"]:
        raise CatalogError("billing_entitlement_denied", 403, feature_code="agenda.professionals",
                           reason=result["reason"], limit=result["limit"], used=result["used"])


def _set_branches(p, branch_ids):
    if branch_ids:
        found = set(db.session.scalars(select(Branch.id).where(Branch.tenant_id == p.tenant_id,
                                                               Branch.id.in_(branch_ids))).all())
        missing = sorted(set(branch_ids) - found)
        if missing:
            raise CatalogError("branch_not_found", 404, branch_ids=missing)
    removed = set(_branch_ids(p)) - set(branch_ids)
    if removed:
        scheduled = db.session.scalar(select(AgendaProfessionalSchedule.branch_id).where(
            AgendaProfessionalSchedule.tenant_id == p.tenant_id, AgendaProfessionalSchedule.professional_id == p.id,
            AgendaProfessionalSchedule.branch_id.in_(removed)).limit(1))
        if scheduled is not None:
            raise CatalogError("branch_has_schedule", 409, branch_id=scheduled)
    for row in db.session.scalars(select(AgendaProfessionalBranch).where(
            AgendaProfessionalBranch.tenant_id == p.tenant_id, AgendaProfessionalBranch.professional_id == p.id)).all():
        if row.branch_id in removed:
            db.session.delete(row)
    current = set(_branch_ids(p)) - removed
    for branch_id in branch_ids:
        if branch_id not in current:
            db.session.add(AgendaProfessionalBranch(professional_id=p.id, branch_id=branch_id, tenant_id=p.tenant_id))


def _set_services(p, services):
    if not isinstance(services, list) or len(services) > 500:
        raise CatalogError("invalid_field", field="services")
    wanted = {}
    for index, item in enumerate(services):
        if not isinstance(item, dict) or "service_id" not in item or set(item) - {
                "service_id", "custom_price", "custom_duration_minutes"}:
            raise CatalogError("invalid_field", field=f"services[{index}]")
        service_id = item["service_id"]
        if isinstance(service_id, bool) or not isinstance(service_id, int) or service_id in wanted:
            raise CatalogError("invalid_field", field=f"services[{index}].service_id")
        custom_duration = item.get("custom_duration_minutes")
        wanted[service_id] = (
            money(item.get("custom_price"), f"services[{index}].custom_price", allow_none=True),
            duration(custom_duration, f"services[{index}].custom_duration_minutes")
            if custom_duration is not None else None)
    if wanted:
        found = set(db.session.scalars(select(AgendaService.id).where(
            AgendaService.tenant_id == p.tenant_id, AgendaService.id.in_(list(wanted)))).all())
        missing = sorted(set(wanted) - found)
        if missing:
            raise CatalogError("service_not_found", 404, service_ids=missing)
    for row in db.session.scalars(select(AgendaProfessionalService).where(
            AgendaProfessionalService.tenant_id == p.tenant_id,
            AgendaProfessionalService.professional_id == p.id)).all():
        if row.service_id in wanted:
            row.custom_price, row.custom_duration_minutes = wanted.pop(row.service_id)
        else:
            db.session.delete(row)
    for service_id, (price, minutes) in wanted.items():
        db.session.add(AgendaProfessionalService(professional_id=p.id, service_id=service_id, tenant_id=p.tenant_id,
                                                 custom_price=price, custom_duration_minutes=minutes))


def _apply(p, tenant_id, payload, *, creating):
    if not isinstance(payload, dict) or (not creating and not payload):
        raise CatalogError("invalid_fields")
    unknown = set(payload) - PROFESSIONAL_FIELDS
    if unknown:
        raise CatalogError("invalid_fields", fields=sorted(unknown))
    changes = {}

    def put(field, value):
        if getattr(p, field) != value:
            changes[field] = value
            setattr(p, field, value)

    if creating or "display_name" in payload:
        name = _text(payload.get("display_name"), "display_name", 120, required=True)
        taken = db.session.scalar(select(AgendaProfessional.id).where(
            AgendaProfessional.tenant_id == tenant_id, func.lower(AgendaProfessional.display_name) == name.lower(),
            *([AgendaProfessional.id != p.id] if p.id else [])))
        if taken:
            raise CatalogError("professional_name_taken", 409)
        put("display_name", name)
    if "user_id" in payload:
        user_id = payload["user_id"]
        if user_id is not None:
            if isinstance(user_id, bool) or not isinstance(user_id, int):
                raise CatalogError("invalid_field", field="user_id")
            member = db.session.scalar(select(Membership.id).where(
                Membership.tenant_id == tenant_id, Membership.user_id == user_id, Membership.status == "active"))
            if member is None:
                raise CatalogError("user_not_member", 422, field="user_id")
            linked = db.session.scalar(select(AgendaProfessional.id).where(
                AgendaProfessional.tenant_id == tenant_id, AgendaProfessional.user_id == user_id,
                *([AgendaProfessional.id != p.id] if p.id else [])))
            if linked:
                raise CatalogError("user_already_linked", 409, professional_id=linked)
        put("user_id", user_id)
    if "email" in payload:
        email = _text(payload["email"], "email", 160)
        if email and not _EMAIL_RE.fullmatch(email):
            raise CatalogError("invalid_email", field="email")
        put("email", email.lower() if email else None)
    if "phone" in payload:
        phone = _text(payload["phone"], "phone", 30)
        if phone and not _PHONE_RE.fullmatch(phone):
            raise CatalogError("invalid_phone", field="phone")
        put("phone", phone)
    if "bio" in payload:
        put("bio", _text(payload["bio"], "bio", 1000))
    if "color" in payload:
        if not isinstance(payload["color"], str) or not _COLOR_RE.fullmatch(payload["color"]):
            raise CatalogError("invalid_color", field="color")
        put("color", payload["color"].upper())
    if "online_booking" in payload:
        put("online_booking", boolean(payload["online_booking"], "online_booking"))
    if "status" in payload:
        if payload["status"] not in STATUSES:
            raise CatalogError("invalid_status", field="status")
        put("status", payload["status"])
    if "sort_order" in payload:
        put("sort_order", integer(payload["sort_order"], "sort_order", 0, 9999))
    return changes


def save_professional(tenant_id, actor_id, payload, professional_id=None):
    creating = professional_id is None
    p = (AgendaProfessional(tenant_id=tenant_id, created_by=actor_id, status="active", color="#2563EB",
                            online_booking=True, sort_order=0)
         if creating else get_professional(tenant_id, professional_id, lock=True))
    changes = _apply(p, tenant_id, payload, creating=creating)
    if p.status == "active" and (creating or changes.get("status") == "active"):
        _check_professional_limit(tenant_id)
    if creating:
        db.session.add(p)
    db.session.flush()
    if "branch_ids" in payload:
        branch_ids = id_list(payload["branch_ids"], "branch_ids")
        if branch_ids != _branch_ids(p):
            _set_branches(p, branch_ids)
            changes["branch_ids"] = branch_ids
    if "services" in payload:
        _set_services(p, payload["services"])
        changes["services"] = [{k: str(v) if isinstance(v, Decimal) else v for k, v in s.items()}
                               for s in payload["services"]]
    if changes or creating:
        if not creating:
            p.updated_by = actor_id
        action = "agenda.professional.created" if creating else "agenda.professional.updated"
        if not creating and set(changes) == {"status"}:
            action = ("agenda.professional.activated" if changes["status"] == "active"
                      else "agenda.professional.deactivated")
        _audit(actor_id, action, tenant_id, "agenda_professional", p.id, changes)
    db.session.commit()
    return p


# ---------------------------------------------------------------------------------------------- horario

def set_schedule(tenant_id, professional_id, actor_id, payload):
    """Reemplaza el horario semanal completo del profesional (todas sus sucursales)."""
    if not isinstance(payload, dict) or set(payload) != {"intervals"} or not isinstance(payload["intervals"], list):
        raise CatalogError("invalid_fields")
    p = get_professional(tenant_id, professional_id, lock=True)
    assigned = set(_branch_ids(p))
    parsed = []
    for index, item in enumerate(payload["intervals"]):
        if not isinstance(item, dict) or set(item) != {"branch_id", "weekday", "opens_at", "closes_at"}:
            raise CatalogError("invalid_interval", index=index)
        weekday = item["weekday"]
        if isinstance(weekday, bool) or not isinstance(weekday, int) or not 0 <= weekday <= 6:
            raise CatalogError("invalid_weekday", index=index)
        if item["branch_id"] not in assigned:
            raise CatalogError("branch_not_assigned", index=index, branch_id=item["branch_id"])
        opens = _parse_time(item["opens_at"], f"intervals[{index}].opens_at")
        closes = _parse_time(item["closes_at"], f"intervals[{index}].closes_at")
        if opens >= closes:
            raise CatalogError("invalid_interval", index=index)
        parsed.append((weekday, opens, closes, item["branch_id"]))
    by_day = {}
    for weekday, opens, closes, branch_id in parsed:
        by_day.setdefault(weekday, []).append((opens, closes, branch_id))
    for weekday, items in by_day.items():
        if len(items) > MAX_INTERVALS_PER_DAY:
            raise CatalogError("too_many_intervals", weekday=weekday, max=MAX_INTERVALS_PER_DAY)
        items.sort()
        for (_, prev_close, _b), (next_open, _c, _d) in zip(items, items[1:]):
            if next_open < prev_close:  # no puede estar en dos lugares (ni dos veces en el mismo)
                raise CatalogError("overlapping_intervals", weekday=weekday)
    before = serialize_schedule(p)
    for row in _schedule_rows(p):
        db.session.delete(row)
    db.session.flush()
    for weekday, opens, closes, branch_id in sorted(parsed):
        db.session.add(AgendaProfessionalSchedule(tenant_id=tenant_id, professional_id=p.id, branch_id=branch_id,
                                                  weekday=weekday, opens_at=opens, closes_at=closes))
    db.session.flush()
    after = serialize_schedule(p)
    if after != before:
        p.updated_by = actor_id
        _audit(actor_id, "agenda.professional.schedule_updated", tenant_id, "agenda_professional", p.id,
               {"before": before, "after": after})
    db.session.commit()
    return after


# ---------------------------------------------------------------------------------------------- ausencias

def serialize_time_off(row):
    return {"id": row.id, "professional_id": row.professional_id, "kind": row.kind,
            "starts_on": row.starts_on.isoformat(), "ends_on": row.ends_on.isoformat(),
            "starts_time": _fmt_time(row.starts_time), "ends_time": _fmt_time(row.ends_time),
            "all_day": row.starts_time is None, "reason": row.reason,
            "created_at": row.created_at.isoformat() if row.created_at else None}


def list_time_off(tenant_id, professional_id, date_from=None):
    p = get_professional(tenant_id, professional_id)
    query = select(AgendaProfessionalTimeOff).where(AgendaProfessionalTimeOff.tenant_id == tenant_id,
                                                    AgendaProfessionalTimeOff.professional_id == p.id)
    if date_from:
        query = query.where(AgendaProfessionalTimeOff.ends_on >= _parse_date(date_from, "from"))
    return db.session.scalars(query.order_by(AgendaProfessionalTimeOff.starts_on,
                                             AgendaProfessionalTimeOff.id)).all()


def create_time_off(tenant_id, professional_id, actor_id, payload):
    allowed = {"kind", "starts_on", "ends_on", "starts_time", "ends_time", "reason"}
    if not isinstance(payload, dict) or not payload or set(payload) - allowed:
        raise CatalogError("invalid_fields")
    kind = payload.get("kind", "other")
    if kind not in TIME_OFF_KINDS:
        raise CatalogError("invalid_kind", field="kind")
    starts_on = _parse_date(payload.get("starts_on"), "starts_on")
    ends_on = _parse_date(payload.get("ends_on") or payload.get("starts_on"), "ends_on")
    if ends_on < starts_on:
        raise CatalogError("invalid_date_range")
    if (ends_on - starts_on).days + 1 > MAX_EXCEPTION_DAYS:
        raise CatalogError("date_range_too_long", max_days=MAX_EXCEPTION_DAYS)
    starts_time = ends_time = None
    if payload.get("starts_time") or payload.get("ends_time"):
        starts_time = _parse_time(payload.get("starts_time"), "starts_time")
        ends_time = _parse_time(payload.get("ends_time"), "ends_time")
        if starts_time >= ends_time:
            raise CatalogError("invalid_interval")
    p = get_professional(tenant_id, professional_id, lock=True)
    row = AgendaProfessionalTimeOff(tenant_id=tenant_id, professional_id=p.id, kind=kind, starts_on=starts_on,
                                    ends_on=ends_on, starts_time=starts_time, ends_time=ends_time,
                                    reason=_text(payload.get("reason"), "reason", 200), created_by=actor_id)
    db.session.add(row)
    db.session.flush()
    _audit(actor_id, "agenda.professional.time_off_created", tenant_id, "agenda_professional", p.id,
           serialize_time_off(row))
    db.session.commit()
    return row


def delete_time_off(tenant_id, professional_id, time_off_id, actor_id):
    p = get_professional(tenant_id, professional_id, lock=True)
    row = db.session.scalar(select(AgendaProfessionalTimeOff).where(
        AgendaProfessionalTimeOff.tenant_id == tenant_id, AgendaProfessionalTimeOff.professional_id == p.id,
        AgendaProfessionalTimeOff.id == time_off_id))
    if row is None:
        raise CatalogError("time_off_not_found", 404)
    details = serialize_time_off(row)
    db.session.delete(row)
    _audit(actor_id, "agenda.professional.time_off_deleted", tenant_id, "agenda_professional", p.id, details)
    db.session.commit()


# ---------------------------------------------------------------------------------------------- horario efectivo

def _minutes(value):
    if isinstance(value, str):
        hours, minutes = value.split(":")
        return int(hours) * 60 + int(minutes)
    return value.hour * 60 + value.minute


def _hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def intersect(a, b):
    """Intersección de dos listas de intervalos ``[inicio, fin)`` en minutos, ordenadas y sin traslapes."""
    result, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        start, end = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if start < end:
            result.append((start, end))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return result


def subtract(intervals, blocks):
    """Resta bloques (pueden traslaparse) de intervalos ordenados."""
    result = []
    for start, end in intervals:
        pieces = [(start, end)]
        for b_start, b_end in blocks:
            pieces = [piece for s, e in pieces for piece in ((s, min(e, b_start)), (max(s, b_end), e)) if piece[0] < piece[1]]
        result.extend(pieces)
    return sorted(result)


def effective_hours(tenant_id, professional_id, branch_id, date_from=None, days=14):
    p = get_professional(tenant_id, professional_id)
    if branch_id not in _branch_ids(p):
        raise CatalogError("branch_not_assigned", branch_id=branch_id)
    branch_days = branch_service.effective_hours(tenant_id, branch_id, date_from, days)
    weekly = {}
    for row in _schedule_rows(p):
        if row.branch_id == branch_id:
            weekly.setdefault(row.weekday, []).append((_minutes(row.opens_at), _minutes(row.closes_at)))
    first = _parse_date(branch_days["days"][0]["date"], "from")
    last = first + timedelta(days=len(branch_days["days"]) - 1)
    time_off = db.session.scalars(select(AgendaProfessionalTimeOff).where(
        AgendaProfessionalTimeOff.tenant_id == tenant_id, AgendaProfessionalTimeOff.professional_id == p.id,
        AgendaProfessionalTimeOff.starts_on <= last, AgendaProfessionalTimeOff.ends_on >= first)).all()
    result = []
    for day in branch_days["days"]:
        date = _parse_date(day["date"], "from")
        branch_intervals = [(_minutes(i["opens_at"]), _minutes(i["closes_at"])) for i in day["intervals"]]
        own = sorted(weekly.get(date.weekday(), []))
        intervals = intersect(branch_intervals, own)
        offs = [t for t in time_off if t.starts_on <= date <= t.ends_on]
        if any(t.starts_time is None for t in offs):
            intervals = []
        else:
            intervals = subtract(intervals, [(_minutes(t.starts_time), _minutes(t.ends_time)) for t in offs])
        if p.status != "active":
            reason, intervals = "professional_inactive", []
        elif not day["open"]:
            reason = day["source"]
        elif not own:
            reason = "not_scheduled"
        elif offs and not intervals:
            reason = "time_off"
        elif offs:
            reason = "partial_time_off"
        else:
            reason = "available" if intervals else "no_overlap_with_branch"
        result.append({"date": day["date"], "weekday": day["weekday"], "open": bool(intervals), "reason": reason,
                       "intervals": [{"opens_at": _hhmm(s), "closes_at": _hhmm(e)} for s, e in intervals],
                       "time_off_ids": [t.id for t in offs]})
    return {"professional_id": p.id, "branch_id": branch_id, "timezone": branch_days["timezone"], "days": result}
