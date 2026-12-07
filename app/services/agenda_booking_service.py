"""AGENDA-BOOKING-02: reserva transaccional de citas, apartados, máquina de estados, historial y reprogramación.

Invariantes:

- **Sin doble reserva.** Crear o reprogramar corre en una transacción ``READ COMMITTED`` (MySQL) que bloquea con
  ``FOR UPDATE`` las filas de los profesionales candidatos y luego las de los recursos requeridos, siempre en orden de
  id (mismo orden en toda la app ⇒ sin interbloqueos), y vuelve a calcular la disponibilidad con el **mismo motor**
  (``agenda_availability_service``) antes de insertar. Si el horario ya no está libre: ``409 slot_unavailable``.
- **Precio congelado.** Precio, duración y anticipo de la opción elegida se copian a ``agenda_appointment_items``.
  Reprogramar conserva precio y anticipo; la duración se recalcula con la configuración vigente.
- **Estados** (tabla única ``TRANSITIONS``) con historial (quién, cuándo, de/a, motivo). ``expired`` solo lo asigna
  el sistema (``flask agenda expire-holds``); el motor ya ignora apartados vencidos aunque el cron no haya corrido.
- Las funciones de escritura **no hacen commit**: la ruta confirma junto con la clave de idempotencia.
"""
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select

from app.extensions import db
from app.models.agenda_booking import (
    APPOINTMENT_STATUSES, AgendaAppointment, AgendaAppointmentHistory, AgendaAppointmentItem, AgendaAppointmentResource,
)
from app.models.agenda_catalog import AgendaProfessional
from app.models.branches import AgendaResource, Branch
from app.models.crm import Client
from app.models.tenant import Tenant
from app.services import agenda_availability_service as engine
from app.services.agenda_catalog_service import CatalogError
from app.services.branch_service import DEFAULT_TIMEZONE, _EMAIL_RE, _PHONE_RE, _parse_date, _text, zone

UTC = timezone.utc
INITIAL_STATUSES = ("confirmed", "pending_confirmation", "pending_payment")
TRANSITIONS = {
    "pending_confirmation": ("confirmed", "canceled"),
    "pending_payment": ("confirmed", "canceled"),
    "confirmed": ("checked_in", "in_progress", "completed", "no_show", "canceled"),
    "checked_in": ("in_progress", "completed", "canceled"),
    "in_progress": ("completed",),
}
RESCHEDULABLE = ("pending_confirmation", "pending_payment", "confirmed")
AFTER_START_ONLY = ("completed", "no_show")
HOLD_MINUTES = (5, 1440)
DEFAULT_HOLD_MINUTES = 30
MAX_LIST_DAYS = 62
CREATE_FIELDS = {"branch_id", "service_id", "variant_id", "professional_id", "start_at", "client_id", "client", "notes",
                 "status", "hold_minutes", "apply_policy"}
_SEARCH_RE = re.compile(r"[%_\\]")


def _now(now=None):
    return (now or datetime.now(UTC)).astimezone(UTC).replace(tzinfo=None)


def begin_read_committed():
    """Inicia una transacción nueva en ``READ COMMITTED`` (MySQL) para que las lecturas posteriores a los bloqueos
    vean lo que confirmaron otras transacciones. Debe llamarse antes de cualquier consulta de la operación."""
    db.session.rollback()
    if db.session.get_bind().dialect.name == "mysql":
        db.session.connection(execution_options={"isolation_level": "READ COMMITTED"})


# ---------------------------------------------------------------------------------------------- validación

def parse_start(value):
    if not isinstance(value, str) or not value:
        raise CatalogError("start_at_required", field="start_at")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise CatalogError("invalid_start_at", field="start_at") from None
    if parsed.tzinfo is None or parsed.second or parsed.microsecond:
        raise CatalogError("invalid_start_at", field="start_at")
    return parsed.astimezone(UTC).replace(tzinfo=None)


def _bool(value, field, default):
    if value is None:
        return default
    if not isinstance(value, bool):
        raise CatalogError("invalid_boolean", field=field)
    return value


def _client(tenant_id, payload, *, optional=False):
    client_id, data = payload.get("client_id"), payload.get("client")
    if optional and client_id is None and data is None:
        return None
    if (client_id is None) == (data is None):
        raise CatalogError("client_required", field="client_id")
    if client_id is not None:
        if isinstance(client_id, bool) or not isinstance(client_id, int):
            raise CatalogError("invalid_id", field="client_id")
        client = db.session.scalar(select(Client).where(Client.tenant_id == tenant_id, Client.id == client_id,
                                                        Client.status == "active"))
        if client is None:
            raise CatalogError("client_not_found", 404)
        return client
    if not isinstance(data, dict) or set(data) - {"first_name", "last_name", "phone", "email"}:
        raise CatalogError("invalid_field", field="client")
    email, phone = _text(data.get("email"), "client.email", 180), _text(data.get("phone"), "client.phone", 30)
    if email and not _EMAIL_RE.match(email):
        raise CatalogError("invalid_email", field="client.email")
    if phone and not _PHONE_RE.match(phone):
        raise CatalogError("invalid_phone", field="client.phone")
    if not email and not phone:
        raise CatalogError("client_contact_required", field="client.phone")
    client = Client(tenant_id=tenant_id, client_type="individual", status="active", email=email, phone=phone,
                    first_name=_text(data.get("first_name"), "client.first_name", 100, required=True),
                    last_name=_text(data.get("last_name"), "client.last_name", 150))
    return client


# ---------------------------------------------------------------------------------------------- bloqueos

def _lock_professionals(tenant_id, ids):
    if ids:
        db.session.execute(select(AgendaProfessional.id).where(
            AgendaProfessional.tenant_id == tenant_id, AgendaProfessional.id.in_(sorted(set(ids))))
            .order_by(AgendaProfessional.id).with_for_update())


def _lock_resources(tenant_id, branch_id, units):
    if units:
        db.session.execute(select(AgendaResource.id).where(
            AgendaResource.tenant_id == tenant_id, AgendaResource.branch_id == branch_id,
            AgendaResource.resource_type.in_(list(units))).order_by(AgendaResource.id).with_for_update())


def _find_slot(result, start):
    key = engine._iso(start)
    for day in result["days"]:
        for slot in day["slots"]:
            if slot["start_at"] == key:
                return slot
    return None


def _reserve(tenant_id, *, branch_id, service_id, variant_id, professional_id, start, apply_policy, now,
             exclude=None, keep_professional=None, exact=False, online_only=False):
    """Bloquea, recalcula y devuelve (oferta, recursos) para ``start``. Lanza ``slot_unavailable`` si ya no cabe."""
    branch_id = engine._int_param(branch_id, "branch_id", required=True)
    branch = db.session.scalar(select(Branch).where(Branch.tenant_id == tenant_id, Branch.id == branch_id))
    if branch is None:
        raise CatalogError("branch_not_found", 404)
    day = start.replace(tzinfo=UTC).astimezone(zone(branch.timezone)).date().isoformat()
    query = dict(branch_id=branch_id, service_id=service_id, variant_id=variant_id, professional_id=professional_id,
                 date_from=day, days=1, apply_policy=apply_policy, now=now.replace(tzinfo=UTC),
                 exclude_appointment_id=exclude, _exact_start=start if exact else None, online_only=online_only)
    first = {}
    slot = _find_slot(engine.availability(tenant_id, _context=first, **query), start)
    if slot is None:
        raise CatalogError("slot_unavailable", 409)
    candidates = [p["id"] for p in slot["professionals"]]
    # Orden global de bloqueo: profesionales (por id) y después recursos (por id).
    _lock_professionals(tenant_id, candidates + ([keep_professional] if keep_professional else []))
    _lock_resources(tenant_id, first["branch"].id, first["units"])
    ctx = {}
    slot = _find_slot(engine.availability(tenant_id, _context=ctx, **query), start)
    free = {p["id"] for p in slot["professionals"]} if slot else set()
    chosen = next((pid for pid in candidates if pid in free), None)
    if chosen is None:
        raise CatalogError("slot_unavailable", 409)
    offer, service = ctx["offers"][chosen], ctx["service"]
    end = start + timedelta(minutes=offer.duration)
    occ_from = start - timedelta(minutes=service.buffer_before_minutes)
    occ_until = end + timedelta(minutes=service.buffer_after_minutes)
    taken, _ = engine._session(offer, service, start, end, occ_from, occ_until)
    if taken:
        resources = _session_resources(tenant_id, chosen, service.id, start, now, exclude)
    else:
        resources = engine.assign_resources(ctx["units"], ctx["resource_busy"], occ_from, occ_until)
        if resources is None:
            raise CatalogError("slot_unavailable", 409)
    return ctx, offer, (start, end, occ_from, occ_until), resources


def _session_resources(tenant_id, professional_id, service_id, start, now, exclude):
    """Recursos de una sesión grupal ya abierta (los lugares nuevos comparten sala, equipo…)."""
    query = select(AgendaAppointment.id).where(
        AgendaAppointment.tenant_id == tenant_id, AgendaAppointment.professional_id == professional_id,
        AgendaAppointment.service_id == service_id, AgendaAppointment.start_at == start)
    first = db.session.scalar(engine._active_appointments(query, now, exclude).order_by(AgendaAppointment.id))
    return list(db.session.scalars(select(AgendaAppointmentResource.resource_id).where(
        AgendaAppointmentResource.appointment_id == first)))


def _history(appointment, event, to_status, actor_id, *, from_status=None, reason=None, details=None):
    db.session.add(AgendaAppointmentHistory(
        tenant_id=appointment.tenant_id, appointment_id=appointment.id, event=event, from_status=from_status,
        to_status=to_status, reason=reason, details=details, changed_by=actor_id))
    # AGENDA-NOTIF-01: todo cambio de la cita pasa por aquí; se encola el aviso al cliente en la misma transacción.
    from app.services.agenda_notification_service import on_history
    on_history(appointment, event, from_status, to_status, details)
    if to_status == "completed" and from_status != "completed":
        # AGENDA-COMMISSIONS-01: la comisión se congela al completar (en un SAVEPOINT; nunca impide completar).
        from app.services.agenda_commission_service import on_completed
        db.session.flush()
        on_completed(appointment)


def _set_resources(appointment, resources):
    for row in db.session.scalars(select(AgendaAppointmentResource).where(
            AgendaAppointmentResource.appointment_id == appointment.id)):
        db.session.delete(row)
    db.session.flush()
    for resource_id in resources:
        db.session.add(AgendaAppointmentResource(
            appointment_id=appointment.id, resource_id=resource_id, tenant_id=appointment.tenant_id,
            occupied_from=appointment.occupied_from, occupied_until=appointment.occupied_until))


# ---------------------------------------------------------------------------------------------- crear

def _parse_create(payload):
    """Valida los campos de una reserva (sin tocar la base, salvo para buscar al cliente existente)."""
    status = payload.get("status", "confirmed")
    if status not in INITIAL_STATUSES:
        raise CatalogError("invalid_status", field="status")
    hold = payload.get("hold_minutes")
    if hold is not None and status != "pending_payment":
        raise CatalogError("hold_requires_pending_payment", field="hold_minutes")
    if status == "pending_payment":
        hold = DEFAULT_HOLD_MINUTES if hold is None else hold
        if isinstance(hold, bool) or not isinstance(hold, int) or not HOLD_MINUTES[0] <= hold <= HOLD_MINUTES[1]:
            raise CatalogError("invalid_number", field="hold_minutes", min=HOLD_MINUTES[0], max=HOLD_MINUTES[1])
    return {"status": status, "hold": hold, "notes": _text(payload.get("notes"), "notes", 1000),
            "apply_policy": _bool(payload.get("apply_policy"), "apply_policy", False)}


def _book(tenant_id, actor_id, payload, *, client, start, status, hold, notes, apply_policy, now, series_id=None,
          source="panel", online_only=False):
    """Reserva una cita (bloqueo + recálculo + escritura). ``client`` ya validado (puede no estar guardado aún)."""
    ctx, offer, (start, end, occ_from, occ_until), resources = _reserve(
        tenant_id, branch_id=payload.get("branch_id"), service_id=payload.get("service_id"),
        variant_id=payload.get("variant_id"), professional_id=payload.get("professional_id"), start=start,
        apply_policy=apply_policy, now=now, online_only=online_only)
    service, variant = ctx["service"], ctx["variant"]
    if client is not None and client.id is None:
        db.session.add(client)
        db.session.flush()
    appointment = AgendaAppointment(
        tenant_id=tenant_id, branch_id=ctx["branch"].id, professional_id=offer.professional.id, service_id=service.id,
        variant_id=variant.id if variant else None, client_id=client.id if client else None, status=status,
        start_at=start, end_at=end, occupied_from=occ_from, occupied_until=occ_until, source=source, notes=notes,
        created_by=actor_id, series_id=series_id,
        hold_expires_at=now + timedelta(minutes=hold) if status == "pending_payment" else None)
    db.session.add(appointment)
    db.session.flush()
    db.session.add(AgendaAppointmentItem(
        tenant_id=tenant_id, appointment_id=appointment.id, service_id=service.id,
        variant_id=variant.id if variant else None, service_name=service.name,
        variant_name=variant.name if variant else None, duration_minutes=offer.duration, price=offer.price,
        deposit_amount=offer.deposit, currency=service.currency))
    _set_resources(appointment, resources)
    details = {"start_at": engine._iso(start), "professional_id": offer.professional.id}
    if series_id is not None:
        details["series_id"] = series_id
    if source != "panel":
        details["source"] = source
    _history(appointment, "created", status, actor_id, details=details)
    db.session.flush()
    return appointment


def create_appointment(tenant_id, actor_id, payload, *, now=None):
    if not isinstance(payload, dict) or set(payload) - CREATE_FIELDS:
        raise CatalogError("invalid_fields")
    now = _now(now)
    opts = _parse_create(payload)
    start = parse_start(payload.get("start_at"))
    client = _client(tenant_id, payload)
    return _book(tenant_id, actor_id, payload, client=client, start=start, now=now, **opts)


WALK_IN_FIELDS = {"branch_id", "service_id", "variant_id", "professional_id", "client_id", "client", "notes", "status"}
WALK_IN_STATUSES = ("checked_in", "in_progress")


def create_walk_in(tenant_id, actor_id, payload, *, now=None):
    """AGENDA-CALENDAR-01: cliente que llega sin cita. Empieza **ahora** (al minuto), sin alinearse al intervalo, con
    las mismas reglas de ocupación y el mismo bloqueo que una reserva. El cliente es opcional."""
    if not isinstance(payload, dict) or set(payload) - WALK_IN_FIELDS:
        raise CatalogError("invalid_fields")
    now = _now(now)
    status = payload.get("status", "checked_in")
    if status not in WALK_IN_STATUSES:
        raise CatalogError("invalid_status", field="status")
    notes = _text(payload.get("notes"), "notes", 1000)
    client = _client(tenant_id, payload, optional=True)
    start = now.replace(second=0, microsecond=0)
    ctx, offer, (start, end, occ_from, occ_until), resources = _reserve(
        tenant_id, branch_id=payload.get("branch_id"), service_id=payload.get("service_id"),
        variant_id=payload.get("variant_id"), professional_id=payload.get("professional_id"), start=start,
        apply_policy=False, now=now, exact=True)
    service, variant = ctx["service"], ctx["variant"]
    if client is not None and client.id is None:
        db.session.add(client)
        db.session.flush()
    appointment = AgendaAppointment(
        tenant_id=tenant_id, branch_id=ctx["branch"].id, professional_id=offer.professional.id, service_id=service.id,
        variant_id=variant.id if variant else None, client_id=client.id if client else None, status=status,
        start_at=start, end_at=end, occupied_from=occ_from, occupied_until=occ_until, source="walk_in", notes=notes,
        created_by=actor_id)
    db.session.add(appointment)
    db.session.flush()
    db.session.add(AgendaAppointmentItem(
        tenant_id=tenant_id, appointment_id=appointment.id, service_id=service.id,
        variant_id=variant.id if variant else None, service_name=service.name,
        variant_name=variant.name if variant else None, duration_minutes=offer.duration, price=offer.price,
        deposit_amount=offer.deposit, currency=service.currency))
    _set_resources(appointment, resources)
    _history(appointment, "created", status, actor_id,
             details={"start_at": engine._iso(start), "professional_id": offer.professional.id, "walk_in": True})
    db.session.flush()
    return appointment


# ---------------------------------------------------------------------------------------------- consultar

def get_appointment(tenant_id, appointment_id, *, lock=False):
    query = select(AgendaAppointment).where(AgendaAppointment.tenant_id == tenant_id,
                                            AgendaAppointment.id == appointment_id)
    appointment = db.session.scalar(query.with_for_update() if lock else query)
    if appointment is None:
        raise CatalogError("appointment_not_found", 404)
    return appointment


def allowed_transitions(appointment, now=None):
    now = _now(now)
    if _hold_expired(appointment, now):
        return []
    return [t for t in TRANSITIONS.get(appointment.status, ())
            if t not in AFTER_START_ONLY or now >= appointment.start_at]


def _hold_expired(appointment, now):
    return (appointment.status == "pending_payment" and appointment.hold_expires_at is not None
            and appointment.hold_expires_at <= now)


def prefetch(rows):
    """AGENDA-QA-01: carga por lotes lo que ``serialize_appointment`` necesita de cada cita (evita una consulta por cita).

    Profesionales, clientes y sucursales quedan en el mapa de identidad de la sesión (``db.session.get`` ya no consulta)
    y se devuelven los conceptos (primer ``AgendaAppointmentItem`` por id de cada cita) en ``items``.
    """
    if not rows:
        return {"items": {}, "keep": []}
    ids = [a.id for a in rows]
    keep = []
    for model, values in ((AgendaProfessional, {a.professional_id for a in rows}),
                          (Client, {a.client_id for a in rows if a.client_id}),
                          (Branch, {a.branch_id for a in rows})):
        values = list(values)
        for i in range(0, len(values), 500):
            keep.extend(db.session.scalars(select(model).where(model.id.in_(values[i:i + 500]))).all())
    items = {}
    for i in range(0, len(ids), 500):
        for item in db.session.scalars(select(AgendaAppointmentItem).where(
                AgendaAppointmentItem.appointment_id.in_(ids[i:i + 500])).order_by(AgendaAppointmentItem.id)):
            items.setdefault(item.appointment_id, item)
    return {"items": items, "keep": keep}


_NOT_LOADED = object()


def serialize_appointment(a, *, detail=False, branches=None, now=None, preloaded=None):
    branches = branches if branches is not None else {}
    if a.branch_id not in branches:
        branches[a.branch_id] = db.session.get(Branch, a.branch_id)
    tz = zone(branches[a.branch_id].timezone)
    pro = db.session.get(AgendaProfessional, a.professional_id)
    client = db.session.get(Client, a.client_id) if a.client_id else None
    item = preloaded["items"].get(a.id) if preloaded is not None else _NOT_LOADED
    if item is _NOT_LOADED:
        item = db.session.scalar(select(AgendaAppointmentItem).where(AgendaAppointmentItem.appointment_id == a.id)
                                 .order_by(AgendaAppointmentItem.id))
    local = a.start_at.replace(tzinfo=UTC).astimezone(tz)
    data = {
        "id": a.id, "branch_id": a.branch_id, "timezone": branches[a.branch_id].timezone, "status": a.status,
        "start_at": engine._iso(a.start_at), "end_at": engine._iso(a.end_at), "date_local": local.date().isoformat(),
        "start_local": local.strftime("%H:%M"), "end_local": engine._local(a.end_at, tz),
        "professional": {"id": pro.id, "display_name": pro.display_name, "color": pro.color},
        "client": {"id": client.id, "name": " ".join(filter(None, [client.first_name, client.last_name])),
                   "phone": client.phone, "email": client.email} if client else None,
        "service_id": a.service_id, "variant_id": a.variant_id,
        "service_name": item.service_name if item else None, "variant_name": item.variant_name if item else None,
        "price": str(item.price) if item else None, "deposit_amount": str(item.deposit_amount) if item else None,
        "currency": item.currency if item else None, "duration_minutes": item.duration_minutes if item else None,
        "hold_expires_at": engine._iso(a.hold_expires_at) if a.hold_expires_at else None,
        "hold_expired": _hold_expired(a, _now(now)), "source": a.source, "series_id": a.series_id,
    }
    if detail:
        data.update({
            "notes": a.notes, "cancel_reason": a.cancel_reason, "created_at": engine._iso(a.created_at),
            # AGENDA-PUBLIC-02: qué política y aviso de privacidad aceptó el cliente al reservar en línea.
            "consent": {"policy_version_id": a.policy_version_id, "accepted_at": engine._iso(a.consent_at)}
            if a.policy_version_id else None,
            # AGENDA-PAYMENTS-01: precio, anticipo, cobrado y saldo (el detalle de cobros está en /payments).
            "payments": _payment_summary(a),
            "allowed_transitions": allowed_transitions(a, now),
            "can_reschedule": a.status in RESCHEDULABLE and not _hold_expired(a, _now(now)),
            "resources": [{"id": r.id, "name": r.name, "resource_type": r.resource_type}
                          for r in db.session.scalars(select(AgendaResource).join(
                              AgendaAppointmentResource, AgendaAppointmentResource.resource_id == AgendaResource.id)
                              .where(AgendaAppointmentResource.appointment_id == a.id).order_by(AgendaResource.id))],
            "history": [{"event": h.event, "from_status": h.from_status, "to_status": h.to_status, "reason": h.reason,
                         "details": h.details, "changed_by": h.changed_by, "created_at": engine._iso(h.created_at)}
                        for h in db.session.scalars(select(AgendaAppointmentHistory).where(
                            AgendaAppointmentHistory.appointment_id == a.id)
                            .order_by(AgendaAppointmentHistory.created_at, AgendaAppointmentHistory.id))],
        })
    return data


def _payment_summary(appointment):
    from app.services.agenda_payment_service import summary
    return summary(appointment)


def list_appointments(tenant_id, *, date_from=None, date_to=None, branch_id=None, professional_id=None,
                      statuses=None, client_id=None, service_id=None, q=None, now=None):
    now = _now(now)
    if branch_id is not None:
        tz_name = db.session.scalar(select(Branch.timezone).where(Branch.tenant_id == tenant_id, Branch.id == branch_id))
        if tz_name is None:
            raise CatalogError("branch_not_found", 404)
    else:
        tz_name = db.session.scalar(select(Tenant.timezone).where(Tenant.id == tenant_id))
    tz = zone(tz_name or DEFAULT_TIMEZONE)
    first = _parse_date(date_from, "from") if date_from else now.replace(tzinfo=UTC).astimezone(tz).date()
    last = _parse_date(date_to, "to") if date_to else first + timedelta(days=6)
    if last < first:
        raise CatalogError("invalid_date_range")
    if (last - first).days + 1 > MAX_LIST_DAYS:
        raise CatalogError("date_range_too_long", max_days=MAX_LIST_DAYS)
    query = select(AgendaAppointment).where(
        AgendaAppointment.tenant_id == tenant_id,
        AgendaAppointment.start_at >= engine.day_start_utc(first, tz),
        AgendaAppointment.start_at < engine.day_start_utc(last + timedelta(days=1), tz))
    if branch_id is not None:
        query = query.where(AgendaAppointment.branch_id == branch_id)
    if professional_id is not None:
        query = query.where(AgendaAppointment.professional_id == professional_id)
    if client_id is not None:
        query = query.where(AgendaAppointment.client_id == client_id)
    if service_id is not None:
        query = query.where(AgendaAppointment.service_id == service_id)
    q = (q or "").strip()[:80]
    if q:
        # AGENDA-CALENDAR-02: búsqueda por cliente (nombre, teléfono, correo), servicio o notas de la cita.
        like = f"%{_SEARCH_RE.sub(lambda m: chr(92) + m.group(0), q)}%"
        clients = select(Client.id).where(Client.tenant_id == tenant_id, or_(
            Client.first_name.ilike(like), Client.last_name.ilike(like), Client.phone.ilike(like),
            Client.email.ilike(like), (Client.first_name + " " + func.coalesce(Client.last_name, "")).ilike(like)))
        items = select(AgendaAppointmentItem.appointment_id).where(
            AgendaAppointmentItem.tenant_id == tenant_id, or_(AgendaAppointmentItem.service_name.ilike(like),
                                                              AgendaAppointmentItem.variant_name.ilike(like)))
        query = query.where(or_(AgendaAppointment.client_id.in_(clients), AgendaAppointment.id.in_(items),
                                AgendaAppointment.notes.ilike(like)))
    if statuses:
        unknown = set(statuses) - set(APPOINTMENT_STATUSES)
        if unknown:
            raise CatalogError("invalid_status", field="status")
        query = query.where(AgendaAppointment.status.in_(statuses))
    rows = db.session.scalars(query.order_by(AgendaAppointment.start_at, AgendaAppointment.id).limit(500)).all()
    branches = {}
    preloaded = prefetch(rows)
    return {"from": first.isoformat(), "to": last.isoformat(), "timezone": tz_name,
            "items": [serialize_appointment(a, branches=branches, now=now, preloaded=preloaded) for a in rows]}


def search_clients(tenant_id, q, limit=20):
    query = select(Client).where(Client.tenant_id == tenant_id, Client.status == "active")
    q = (q or "").strip()[:80]
    if q:
        like = f"%{_SEARCH_RE.sub(lambda m: chr(92) + m.group(0), q)}%"
        query = query.where(or_(Client.first_name.ilike(like), Client.last_name.ilike(like),
                                Client.phone.ilike(like), Client.email.ilike(like)))
    rows = db.session.scalars(query.order_by(Client.first_name, Client.id).limit(limit)).all()
    return [{"id": c.id, "name": " ".join(filter(None, [c.first_name, c.last_name])), "phone": c.phone,
             "email": c.email} for c in rows]


# ---------------------------------------------------------------------------------------------- estados

def change_status(tenant_id, appointment_id, actor_id, target, *, reason=None, now=None):
    now = _now(now)
    appointment = get_appointment(tenant_id, appointment_id, lock=True)
    if _hold_expired(appointment, now):
        raise CatalogError("hold_expired", 409)
    if target not in TRANSITIONS.get(appointment.status, ()):
        raise CatalogError("invalid_transition", 409, **{"from": appointment.status, "to": target})
    if target in AFTER_START_ONLY and now < appointment.start_at:
        raise CatalogError("too_early", 409, to=target)
    reason = _text(reason, "reason", 300, required=(target == "canceled"))
    if target == "canceled" and len(reason) < 3:
        raise CatalogError("required_field", field="reason")
    previous = appointment.status
    appointment.status = target
    if target == "canceled":
        appointment.cancel_reason = reason
        from app.services.agenda_payment_service import close_open_links
        close_open_links(appointment.id)  # AGENDA-PAYMENTS-01: un anticipo ya no debe cobrarse
    _history(appointment, "status_changed", target, actor_id, from_status=previous, reason=reason)
    db.session.flush()
    return appointment


def reschedule(tenant_id, appointment_id, actor_id, payload, *, now=None, online_only=False, source=None):
    if not isinstance(payload, dict) or set(payload) - {"start_at", "professional_id", "apply_policy", "reason"}:
        raise CatalogError("invalid_fields")
    now = _now(now)
    start = parse_start(payload.get("start_at"))
    apply_policy = _bool(payload.get("apply_policy"), "apply_policy", False)
    reason = _text(payload.get("reason"), "reason", 300)
    # Orden de bloqueo: cita → profesionales → recursos.
    appointment = get_appointment(tenant_id, appointment_id, lock=True)
    if _hold_expired(appointment, now):
        raise CatalogError("hold_expired", 409)
    if appointment.status not in RESCHEDULABLE:
        raise CatalogError("invalid_transition", 409, **{"from": appointment.status, "to": "rescheduled"})
    item = db.session.scalar(select(AgendaAppointmentItem).where(
        AgendaAppointmentItem.appointment_id == appointment.id).order_by(AgendaAppointmentItem.id))
    professional_id = payload.get("professional_id", appointment.professional_id)
    before = {"start_at": engine._iso(appointment.start_at), "professional_id": appointment.professional_id}
    ctx, offer, (start, end, occ_from, occ_until), resources = _reserve(
        tenant_id, branch_id=appointment.branch_id, service_id=appointment.service_id,
        variant_id=appointment.variant_id, professional_id=professional_id, start=start, apply_policy=apply_policy,
        now=now, exclude=appointment.id, keep_professional=appointment.professional_id, online_only=online_only)
    appointment.professional_id = offer.professional.id
    appointment.start_at, appointment.end_at = start, end
    appointment.occupied_from, appointment.occupied_until = occ_from, occ_until
    if item is not None:
        item.duration_minutes = offer.duration  # precio y anticipo se conservan (congelados al reservar)
    _set_resources(appointment, resources)
    _history(appointment, "rescheduled", appointment.status, actor_id, from_status=appointment.status, reason=reason,
             details={"before": before, "after": {"start_at": engine._iso(start),
                                                  "professional_id": offer.professional.id},
                      **({"source": source} if source else {})})
    db.session.flush()
    return appointment


def expire_holds(now=None):
    """Marca como ``expired`` los apartados vencidos (cron). Devuelve cuántos cambió."""
    now = _now(now)
    rows = db.session.scalars(select(AgendaAppointment).where(
        AgendaAppointment.status == "pending_payment", AgendaAppointment.hold_expires_at.is_not(None),
        AgendaAppointment.hold_expires_at <= now).with_for_update()).all()
    for appointment in rows:
        appointment.status = "expired"
        _history(appointment, "status_changed", "expired", None, from_status="pending_payment",
                 reason="Apartado vencido")
    db.session.commit()
    return len(rows)

