"""AGENDA-WAITLIST-01: lista de espera de EasiAcc Agenda.

- El negocio registra a un cliente que quiere un horario que hoy no está libre: sucursal, servicio (y variante),
  profesional opcional, rango de fechas (máx. ``MAX_RANGE_DAYS``) y, opcionalmente, ventana de horas **locales** de la
  sucursal y días de la semana.
- ``matches`` usa el mismo motor de disponibilidad que el panel y filtra por la ventana del cliente.
- ``book`` crea la cita con ``agenda_booking_service`` (mismos bloqueos y validaciones; si el horario ya no está libre
  responde ``slot_unavailable``) y cierra la entrada como ``booked``.
- ``candidates`` dice, para una cita cancelada, qué clientes en espera encajan en ese horario.
- Las entradas cuyo rango terminó pasan a ``expired`` (``expire``, en el cron ``flask agenda expire-holds``; las
  consultas ya las muestran vencidas aunque el cron no haya corrido).
No envía avisos al cliente: el negocio lo contacta y lo marca como contactado.
"""
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select

from app.extensions import db
from app.models.agenda_booking import BLOCKING_STATUSES, AgendaWaitlistEntry
from app.models.agenda_catalog import AgendaProfessional, AgendaService, AgendaServiceVariant
from app.models.branches import Branch
from app.models.crm import Client
from app.services import agenda_availability_service as engine
from app.services import agenda_booking_service as booking
from app.services.agenda_catalog_service import CatalogError
from app.services.branch_service import _audit, _parse_date, _text, zone

UTC = timezone.utc
MAX_RANGE_DAYS = 90
MAX_MATCH_DAYS = engine.MAX_AVAILABILITY_DAYS
MAX_WAITING_PER_CLIENT = 10
CREATE_FIELDS = {"branch_id", "service_id", "variant_id", "professional_id", "client_id", "client", "date_from",
                 "date_to", "time_from", "time_to", "weekdays", "notes"}
UPDATE_FIELDS = {"professional_id", "date_from", "date_to", "time_from", "time_to", "weekdays", "notes"}
BOOK_FIELDS = {"start_at", "professional_id", "status", "notes"}
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
OPEN = "waiting"


def _now(now=None):
    return (now or datetime.now(UTC)).astimezone(UTC).replace(tzinfo=None)


def _today(branch, now):
    return now.replace(tzinfo=UTC).astimezone(zone(branch.timezone)).date()


# ---------------------------------------------------------------------------------------------- validación

def _time(value, field):
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _TIME_RE.match(value):
        raise CatalogError("invalid_time", field=field)
    return value


def _weekdays(value):
    if value is None:
        return None
    if not isinstance(value, list) or not value or len(value) > 7 or any(
            isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= 6 for d in value):
        raise CatalogError("invalid_weekdays", field="weekdays")
    days = sorted(set(value))
    return None if len(days) == 7 else "".join(str(d) for d in days)


def _branch(tenant_id, branch_id):
    branch_id = engine._int_param(branch_id, "branch_id", required=True)
    branch = db.session.scalar(select(Branch).where(Branch.tenant_id == tenant_id, Branch.id == branch_id))
    if branch is None:
        raise CatalogError("branch_not_found", 404)
    if branch.status != "active":
        raise CatalogError("branch_inactive", 409)
    return branch


def _check_professional(tenant_id, branch_id, service, professional_id):
    if professional_id is None:
        return None
    professional_id = engine._int_param(professional_id, "professional_id")
    if not engine._eligible(tenant_id, branch_id, service, professional_id, False):
        raise CatalogError("professional_not_eligible", 409)
    return professional_id


def _apply_window(entry, payload, branch, now, *, creating):
    if creating or "date_from" in payload:
        entry.date_from = _parse_date(payload.get("date_from"), "date_from")
    if creating or "date_to" in payload:
        entry.date_to = _parse_date(payload.get("date_to"), "date_to")
    if entry.date_to < entry.date_from:
        raise CatalogError("invalid_range", field="date_to")
    if (entry.date_to - entry.date_from).days >= MAX_RANGE_DAYS:
        raise CatalogError("range_too_long", field="date_to", max_days=MAX_RANGE_DAYS)
    if entry.date_to < _today(branch, now):
        raise CatalogError("date_in_past", field="date_to")
    if creating or "time_from" in payload:
        entry.time_from = _time(payload.get("time_from"), "time_from")
    if creating or "time_to" in payload:
        entry.time_to = _time(payload.get("time_to"), "time_to")
    if entry.time_from and entry.time_to and entry.time_to <= entry.time_from:
        raise CatalogError("invalid_time_range", field="time_to")
    if creating or "weekdays" in payload:
        entry.weekdays = _weekdays(payload.get("weekdays"))
    if creating or "notes" in payload:
        entry.notes = _text(payload.get("notes"), "notes", 500)


# ---------------------------------------------------------------------------------------------- estado

def _effective_status(entry, today):
    if entry.status == OPEN and entry.date_to < today:
        return "expired"
    return entry.status


def expire(now=None):
    """Marca como vencidas las entradas en espera cuyo rango terminó (en la zona de su sucursal). Idempotente."""
    now = _now(now)
    count = 0
    rows = db.session.execute(select(AgendaWaitlistEntry, Branch).join(Branch, Branch.id == AgendaWaitlistEntry.branch_id)
                              .where(AgendaWaitlistEntry.status == OPEN,
                                     AgendaWaitlistEntry.date_to < (now + timedelta(days=1)).date())).all()
    for entry, branch in rows:
        if entry.date_to < _today(branch, now):
            entry.status, entry.closed_at = "expired", now
            count += 1
    db.session.commit()
    return count


def get_entry(tenant_id, entry_id, *, lock=False):
    stmt = select(AgendaWaitlistEntry).where(AgendaWaitlistEntry.tenant_id == tenant_id,
                                             AgendaWaitlistEntry.id == entry_id)
    if lock:
        stmt = stmt.with_for_update()
    entry = db.session.scalar(stmt)
    if entry is None:
        raise CatalogError("waitlist_entry_not_found", 404)
    return entry


def _open_entry(tenant_id, entry_id, now, *, lock=False):
    entry = get_entry(tenant_id, entry_id, lock=lock)
    branch = db.session.get(Branch, entry.branch_id)
    status = _effective_status(entry, _today(branch, now))
    if status != OPEN:
        raise CatalogError("waitlist_entry_closed", 409, entry_status=status)
    return entry, branch


# ---------------------------------------------------------------------------------------------- serialización

def serialize(entry, *, refs=None, now=None):
    now = _now(now)
    refs = refs if refs is not None else _refs([entry])
    branch = refs["branches"].get(entry.branch_id)
    client = refs["clients"].get(entry.client_id)
    service = refs["services"].get(entry.service_id)
    variant = refs["variants"].get(entry.variant_id) if entry.variant_id else None
    pro = refs["professionals"].get(entry.professional_id) if entry.professional_id else None
    return {
        "id": entry.id, "status": _effective_status(entry, _today(branch, now)),
        "branch": {"id": branch.id, "name": branch.name, "timezone": branch.timezone},
        "service": {"id": service.id, "name": service.name} if service else None,
        "variant": {"id": variant.id, "name": variant.name} if variant else None,
        "professional": {"id": pro.id, "display_name": pro.display_name} if pro else None,
        "client": {"id": client.id, "name": " ".join(p for p in (client.first_name, client.last_name) if p),
                   "phone": client.phone, "email": client.email} if client else None,
        "date_from": entry.date_from.isoformat(), "date_to": entry.date_to.isoformat(),
        "time_from": entry.time_from, "time_to": entry.time_to,
        "weekdays": [int(d) for d in entry.weekdays] if entry.weekdays else None,
        "notes": entry.notes, "appointment_id": entry.appointment_id,
        "contacted_at": engine._iso(entry.contacted_at) if entry.contacted_at else None,
        "close_reason": entry.close_reason,
        "closed_at": engine._iso(entry.closed_at) if entry.closed_at else None,
        "created_at": engine._iso(entry.created_at),
    }


def _refs(entries):
    """Carga por lotes lo que muestra cada entrada (sin una consulta por entrada)."""
    def load(model, ids):
        ids = [i for i in set(ids) if i]
        return {r.id: r for r in db.session.scalars(select(model).where(model.id.in_(ids)))} if ids else {}
    return {"branches": load(Branch, (e.branch_id for e in entries)),
            "clients": load(Client, (e.client_id for e in entries)),
            "services": load(AgendaService, (e.service_id for e in entries)),
            "variants": load(AgendaServiceVariant, (e.variant_id for e in entries)),
            "professionals": load(AgendaProfessional, (e.professional_id for e in entries))}


# ---------------------------------------------------------------------------------------------- operaciones

def create(tenant_id, actor_id, payload, *, now=None):
    if not isinstance(payload, dict) or set(payload) - CREATE_FIELDS:
        raise CatalogError("invalid_fields")
    now = _now(now)
    branch = _branch(tenant_id, payload.get("branch_id"))
    service, variant = engine._load_service(tenant_id, branch.id,
                                            engine._int_param(payload.get("service_id"), "service_id", required=True),
                                            engine._int_param(payload.get("variant_id"), "variant_id"), False)
    professional_id = _check_professional(tenant_id, branch.id, service, payload.get("professional_id"))
    client = booking._client(tenant_id, payload)
    entry = AgendaWaitlistEntry(tenant_id=tenant_id, branch_id=branch.id, service_id=service.id,
                                variant_id=variant.id if variant else None, professional_id=professional_id,
                                status=OPEN, created_by=actor_id)
    _apply_window(entry, payload, branch, now, creating=True)
    if client.id is not None:
        waiting = db.session.scalar(select(func.count()).select_from(AgendaWaitlistEntry).where(
            AgendaWaitlistEntry.tenant_id == tenant_id, AgendaWaitlistEntry.client_id == client.id,
            AgendaWaitlistEntry.status == OPEN, AgendaWaitlistEntry.date_to >= _today(branch, now)))
        if waiting >= MAX_WAITING_PER_CLIENT:
            raise CatalogError("waitlist_limit_reached", 409, max=MAX_WAITING_PER_CLIENT)
        duplicate = db.session.scalar(select(AgendaWaitlistEntry.id).where(
            AgendaWaitlistEntry.tenant_id == tenant_id, AgendaWaitlistEntry.client_id == client.id,
            AgendaWaitlistEntry.branch_id == branch.id, AgendaWaitlistEntry.service_id == service.id,
            AgendaWaitlistEntry.status == OPEN, AgendaWaitlistEntry.date_to >= _today(branch, now)))
        if duplicate is not None:
            raise CatalogError("waitlist_duplicate", 409, entry_id=duplicate)
    else:
        db.session.add(client)
        db.session.flush()
    entry.client_id = client.id
    db.session.add(entry)
    db.session.flush()
    _audit(actor_id, "agenda.waitlist.created", tenant_id, "agenda_waitlist_entry", entry.id,
           {"branch_id": branch.id, "service_id": service.id, "client_id": client.id,
            "date_from": entry.date_from.isoformat(), "date_to": entry.date_to.isoformat()})
    return entry


def update(tenant_id, actor_id, entry_id, payload, *, now=None):
    if not isinstance(payload, dict) or not payload or set(payload) - UPDATE_FIELDS:
        raise CatalogError("invalid_fields")
    now = _now(now)
    entry, branch = _open_entry(tenant_id, entry_id, now, lock=True)
    if "professional_id" in payload:
        service = db.session.get(AgendaService, entry.service_id)
        entry.professional_id = _check_professional(tenant_id, branch.id, service, payload["professional_id"])
    _apply_window(entry, payload, branch, now, creating=False)
    db.session.flush()
    _audit(actor_id, "agenda.waitlist.updated", tenant_id, "agenda_waitlist_entry", entry.id,
           {"fields": sorted(payload)})
    return entry


def mark_contacted(tenant_id, actor_id, entry_id, *, now=None):
    now = _now(now)
    entry, _ = _open_entry(tenant_id, entry_id, now, lock=True)
    entry.contacted_at, entry.contacted_by = now, actor_id
    db.session.flush()
    _audit(actor_id, "agenda.waitlist.contacted", tenant_id, "agenda_waitlist_entry", entry.id, {})
    return entry


def cancel(tenant_id, actor_id, entry_id, reason, *, now=None):
    now = _now(now)
    entry, _ = _open_entry(tenant_id, entry_id, now, lock=True)
    reason = _text(reason, "reason", 300, required=True)
    if len(reason) < 3:
        raise CatalogError("required_field", field="reason")
    entry.status, entry.close_reason, entry.closed_at = "canceled", reason, now
    db.session.flush()
    _audit(actor_id, "agenda.waitlist.canceled", tenant_id, "agenda_waitlist_entry", entry.id, {"reason": reason})
    return entry


def list_entries(tenant_id, *, status=None, branch_id=None, service_id=None, client_id=None, q=None, now=None,
                 limit=200):
    now = _now(now)
    if status not in (None, "", "all", *("waiting", "booked", "canceled", "expired")):
        raise CatalogError("invalid_status", field="status")
    stmt = select(AgendaWaitlistEntry).where(AgendaWaitlistEntry.tenant_id == tenant_id)
    today_utc = now.date()
    if status in (None, "", OPEN):
        # En espera: el rango puede terminar «hoy» en la zona de la sucursal (se afina abajo).
        stmt = stmt.where(AgendaWaitlistEntry.status == OPEN,
                          AgendaWaitlistEntry.date_to >= today_utc - timedelta(days=1))
    elif status == "expired":
        stmt = stmt.where(or_(AgendaWaitlistEntry.status == "expired",
                              (AgendaWaitlistEntry.status == OPEN)
                              & (AgendaWaitlistEntry.date_to < today_utc + timedelta(days=1))))
    elif status != "all":
        stmt = stmt.where(AgendaWaitlistEntry.status == status)
    for column, value in ((AgendaWaitlistEntry.branch_id, branch_id), (AgendaWaitlistEntry.service_id, service_id),
                          (AgendaWaitlistEntry.client_id, client_id)):
        if value is not None:
            stmt = stmt.where(column == value)
    if q:
        term = f"%{booking._SEARCH_RE.sub(lambda m: chr(92) + m.group(0), q.strip()[:80])}%"
        stmt = stmt.join(Client, Client.id == AgendaWaitlistEntry.client_id).where(or_(
            Client.first_name.ilike(term), Client.last_name.ilike(term), Client.phone.ilike(term),
            Client.email.ilike(term)))
    rows = db.session.scalars(stmt.order_by(AgendaWaitlistEntry.created_at, AgendaWaitlistEntry.id)
                              .limit(limit + 1)).all()
    refs = _refs(rows)
    items = [serialize(e, refs=refs, now=now) for e in rows[:limit]]
    if status in (None, "", OPEN, "expired"):
        wanted = OPEN if status in (None, "") else status
        items = [i for i in items if i["status"] == wanted]
    return {"items": items, "truncated": len(rows) > limit}


def _fits(entry, start_utc, tz):
    local = start_utc.replace(tzinfo=UTC).astimezone(tz)
    if not entry.date_from <= local.date() <= entry.date_to:
        return False
    if entry.weekdays and str(local.weekday()) not in entry.weekdays:
        return False
    hhmm = local.strftime("%H:%M")
    if entry.time_from and hhmm < entry.time_from:
        return False
    if entry.time_to and hhmm >= entry.time_to:
        return False
    return True


def matches(tenant_id, entry_id, *, date_from=None, now=None):
    """Horarios libres hoy (motor de disponibilidad del panel) dentro de lo que pidió el cliente; hasta 14 días."""
    now = _now(now)
    entry, branch = _open_entry(tenant_id, entry_id, now)
    tz = zone(branch.timezone)
    first = max(entry.date_from, _today(branch, now))
    if date_from:
        first = max(first, _parse_date(date_from, "from"))
    if first > entry.date_to:
        return {"entry_id": entry.id, "timezone": branch.timezone, "from": first.isoformat(), "days": []}
    days = min((entry.date_to - first).days + 1, MAX_MATCH_DAYS)
    result = engine.availability(tenant_id, branch_id=entry.branch_id, service_id=entry.service_id,
                                 variant_id=entry.variant_id, professional_id=entry.professional_id,
                                 date_from=first.isoformat(), days=days, apply_policy=False, now=now)
    out = []
    for day in result["days"]:
        slots = [s for s in day["slots"]
                 if _fits(entry, datetime.fromisoformat(s["start_at"].replace("Z", "")), tz)]
        if slots:
            out.append({"date": day["date"], "slots": slots})
    last = first + timedelta(days=days - 1)
    return {"entry_id": entry.id, "timezone": branch.timezone, "from": first.isoformat(), "to": last.isoformat(),
            "more": last < entry.date_to, "days": out}


def book(tenant_id, actor_id, entry_id, payload, *, now=None):
    """Agenda la cita de la entrada con el motor de reservas y la cierra como ``booked`` (misma transacción)."""
    if not isinstance(payload, dict) or set(payload) - BOOK_FIELDS:
        raise CatalogError("invalid_fields")
    now = _now(now)
    entry, branch = _open_entry(tenant_id, entry_id, now, lock=True)
    start = booking.parse_start(payload.get("start_at"))
    if not _fits(entry, start, zone(branch.timezone)):
        raise CatalogError("outside_waitlist_window", 409)
    professional_id = payload.get("professional_id", entry.professional_id)
    if entry.professional_id is not None and professional_id != entry.professional_id:
        raise CatalogError("professional_mismatch", 409)
    data = {"branch_id": entry.branch_id, "service_id": entry.service_id, "start_at": payload.get("start_at"),
            "client_id": entry.client_id, "status": payload.get("status", "confirmed"),
            "notes": payload.get("notes", entry.notes)}
    if entry.variant_id:
        data["variant_id"] = entry.variant_id
    if professional_id is not None:
        data["professional_id"] = professional_id
    if data["status"] not in ("confirmed", "pending_confirmation"):
        raise CatalogError("invalid_status", field="status")
    appointment = booking.create_appointment(tenant_id, actor_id, data, now=now)
    entry.status, entry.appointment_id, entry.closed_at = "booked", appointment.id, now
    db.session.flush()
    _audit(actor_id, "agenda.waitlist.booked", tenant_id, "agenda_waitlist_entry", entry.id,
           {"appointment_id": appointment.id, "start_at": engine._iso(appointment.start_at)})
    return entry, appointment


def candidates(tenant_id, appointment_id, *, now=None, limit=20):
    """Clientes en espera que encajan en el horario de una cita (útil al cancelarla): misma sucursal y servicio,
    profesional indistinto o el mismo, y el inicio dentro de su rango, días y horas. En orden de llegada."""
    now = _now(now)
    appointment = booking.get_appointment(tenant_id, appointment_id)
    branch = db.session.get(Branch, appointment.branch_id)
    tz = zone(branch.timezone)
    local_day = appointment.start_at.replace(tzinfo=UTC).astimezone(tz).date()
    rows = db.session.scalars(select(AgendaWaitlistEntry).where(
        AgendaWaitlistEntry.tenant_id == tenant_id, AgendaWaitlistEntry.status == OPEN,
        AgendaWaitlistEntry.branch_id == appointment.branch_id,
        AgendaWaitlistEntry.service_id == appointment.service_id,
        or_(AgendaWaitlistEntry.professional_id.is_(None),
            AgendaWaitlistEntry.professional_id == appointment.professional_id),
        AgendaWaitlistEntry.date_from <= local_day, AgendaWaitlistEntry.date_to >= local_day,
        AgendaWaitlistEntry.client_id != func.coalesce(appointment.client_id, 0))
        .order_by(AgendaWaitlistEntry.created_at, AgendaWaitlistEntry.id)).all()
    fitting = [e for e in rows if _fits(e, appointment.start_at, tz)
               and _effective_status(e, _today(branch, now)) == OPEN][:limit]
    refs = _refs(fitting)
    return {"appointment_id": appointment.id, "slot_free": appointment.status not in BLOCKING_STATUSES,
            "items": [serialize(e, refs=refs, now=now) for e in fitting]}


def waiting_count(tenant_id, *, now=None):
    now = _now(now)
    return db.session.scalar(select(func.count()).select_from(AgendaWaitlistEntry).where(
        AgendaWaitlistEntry.tenant_id == tenant_id, AgendaWaitlistEntry.status == OPEN,
        AgendaWaitlistEntry.date_to >= now.date()))
