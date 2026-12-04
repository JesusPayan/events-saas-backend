"""AGENDA-BOOKING-01: motor de disponibilidad de EasiAcc Agenda (único para el panel y, en S8, el portal público).

Portado de agenda-saas (``backend/app/services/availability.py``, rama fase-10, commit fe2c4f8) y extendido con
recursos, variantes, sesiones grupales y los horarios efectivos de AGENDA-CORE-02 / AGENDA-CATALOG-01.

Un inicio ``s`` (UTC) es válido para un profesional si:

1. ``[s − preparación, s + duración]`` cabe en un intervalo laboral: horario efectivo de la sucursal (semanal o día
   especial) ∩ horario del profesional en esa sucursal − ausencias. Todo en **hora local** de la sucursal, convertido
   a UTC día por día con su zona IANA (respeta cambios de horario).
2. ``[s − preparación, s + duración + limpieza]`` no se traslapa con la ocupación de otras citas del profesional
   (en cualquier sucursal) en estados que ocupan agenda; una cita ``pending_payment`` con apartado vencido no ocupa.
3. Para cada tipo de recurso que requiere el servicio hay ``cantidad`` recursos activos de la sucursal con lugar
   libre (citas que lo usan en esa ventana < capacidad). Conteo conservador: nunca permite sobrecupo.
4. ``ahora + anticipación mínima ≤ s`` y ``s`` antes del fin del día ``hoy + días máximos`` (si se aplican las reglas;
   el panel puede omitirlas, pero nunca ofrece horas pasadas).

Los inicios se alinean a múltiplos de ``slot_interval_minutes`` desde la medianoche local de cada día.
Servicios grupales (``max_clients`` > 1): un inicio con una sesión ya abierta del mismo servicio, profesional y
duración se ofrece mientras queden lugares, sin pedir recursos nuevos.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import and_, or_, select

from app.extensions import db
from app.models.agenda_booking import (
    BLOCKING_STATUSES, AgendaAppointment, AgendaAppointmentResource, AgendaBookingSettings, AgendaCalendarBlock,
)
from app.models.agenda_catalog import (
    AgendaProfessional, AgendaProfessionalBranch, AgendaProfessionalService, AgendaService, AgendaServiceBranch,
    AgendaServiceResource, AgendaServiceVariant,
)
from app.models.branches import AgendaResource
from app.services import agenda_professional_service as pros
from app.services import branch_service
from app.services.agenda_catalog_service import CatalogError, deposit_for
from app.services.branch_service import _audit, _parse_date, zone

MAX_AVAILABILITY_DAYS = 14
DEFAULT_SETTINGS = {"slot_interval_minutes": 15, "min_advance_minutes": 60, "max_advance_days": 60}
SETTINGS_LIMITS = {"slot_interval_minutes": (5, 120), "min_advance_minutes": (0, 43200), "max_advance_days": (1, 365)}
UTC = timezone.utc


# ---------------------------------------------------------------------------------------------- reglas de reserva

def get_settings(tenant_id):
    row = db.session.get(AgendaBookingSettings, tenant_id)
    if row is None:
        return dict(DEFAULT_SETTINGS)
    return {key: getattr(row, key) for key in DEFAULT_SETTINGS}


def save_settings(tenant_id, actor_id, payload):
    if not isinstance(payload, dict) or not payload or set(payload) - set(DEFAULT_SETTINGS):
        raise CatalogError("invalid_fields")
    values = {}
    for key, value in payload.items():
        low, high = SETTINGS_LIMITS[key]
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise CatalogError("invalid_number", field=key, min=low, max=high)
        if key == "slot_interval_minutes" and value % 5:
            raise CatalogError("invalid_number", field=key, min=low, max=high)
        values[key] = value
    before = get_settings(tenant_id)
    row = db.session.get(AgendaBookingSettings, tenant_id, with_for_update=True)
    if row is None:
        row = AgendaBookingSettings(tenant_id=tenant_id, **DEFAULT_SETTINGS)
        db.session.add(row)
    for key, value in values.items():
        setattr(row, key, value)
    row.updated_by = actor_id
    after = {key: getattr(row, key) for key in DEFAULT_SETTINGS}
    _audit(actor_id, "agenda.booking_settings.updated", tenant_id, "tenant", tenant_id,
           {"before": before, "after": after})
    db.session.commit()
    return after


# ---------------------------------------------------------------------------------------------- núcleo puro

def local_to_utc(day, minutes, tz):
    """Hora local (minutos desde medianoche) del día ``day`` → ``datetime`` UTC sin zona."""
    local = datetime.combine(day, time(minutes // 60, minutes % 60), tzinfo=tz)
    return local.astimezone(UTC).replace(tzinfo=None)


def day_start_utc(day, tz):
    return datetime.combine(day, time(0), tzinfo=tz).astimezone(UTC).replace(tzinfo=None)


def generate_starts(*, working, duration, before, step, origin, earliest, latest):
    """Inicios alineados a ``step`` desde ``origin`` tales que ``[s − before, s + duration]`` cabe en ``working``."""
    starts = []
    for w_start, w_end in working:
        first = w_start + before
        k = -(-(first - origin) // step)  # techo
        s = origin + k * step
        while s + duration <= w_end:
            if (earliest is None or s >= earliest) and (latest is None or s < latest):
                starts.append(s)
            s += step
    return sorted(set(starts))


# ---------------------------------------------------------------------------------------------- carga de contexto

@dataclass
class Offer:
    professional: AgendaProfessional
    duration: int
    price: Decimal
    deposit: Decimal
    working: dict = field(default_factory=dict)  # fecha → [(inicio, fin)] UTC
    busy: list = field(default_factory=list)  # [(desde, hasta, service_id, start_at, end_at)]


def _active_appointments(query, now, exclude_appointment_id=None):
    if exclude_appointment_id is not None:
        query = query.where(AgendaAppointment.id != exclude_appointment_id)
    return query.where(
        AgendaAppointment.status.in_(BLOCKING_STATUSES),
        or_(AgendaAppointment.status != "pending_payment", AgendaAppointment.hold_expires_at.is_(None),
            AgendaAppointment.hold_expires_at > now))


def _load_service(tenant_id, branch_id, service_id, variant_id, online_only):
    service = db.session.scalar(select(AgendaService).where(
        AgendaService.tenant_id == tenant_id, AgendaService.id == service_id))
    if service is None:
        raise CatalogError("service_not_found", 404)
    if service.status != "active":
        raise CatalogError("service_inactive", 409)
    if online_only and not service.online_booking:
        raise CatalogError("service_not_bookable_online", 409)
    offered = db.session.scalar(select(AgendaServiceBranch).where(
        AgendaServiceBranch.service_id == service.id, AgendaServiceBranch.branch_id == branch_id))
    if offered is None:
        raise CatalogError("service_not_offered_in_branch", 409)
    variant = None
    if variant_id is not None:
        variant = db.session.scalar(select(AgendaServiceVariant).where(
            AgendaServiceVariant.tenant_id == tenant_id, AgendaServiceVariant.service_id == service.id,
            AgendaServiceVariant.id == variant_id))
        if variant is None:
            raise CatalogError("variant_not_found", 404)
        if variant.status != "active":
            raise CatalogError("variant_inactive", 409)
    return service, variant


def _eligible(tenant_id, branch_id, service, professional_id, online_only):
    stmt = (select(AgendaProfessional, AgendaProfessionalService)
            .join(AgendaProfessionalBranch, and_(AgendaProfessionalBranch.professional_id == AgendaProfessional.id,
                                                 AgendaProfessionalBranch.branch_id == branch_id))
            .join(AgendaProfessionalService, and_(AgendaProfessionalService.professional_id == AgendaProfessional.id,
                                                  AgendaProfessionalService.service_id == service.id))
            .where(AgendaProfessional.tenant_id == tenant_id, AgendaProfessional.status == "active"))
    if online_only:
        stmt = stmt.where(AgendaProfessional.online_booking.is_(True))
    if professional_id is not None:
        stmt = stmt.where(AgendaProfessional.id == professional_id)
    rows = db.session.execute(stmt.order_by(AgendaProfessional.sort_order, AgendaProfessional.display_name)).all()
    if professional_id is not None and not rows:
        exists = db.session.scalar(select(AgendaProfessional.id).where(
            AgendaProfessional.tenant_id == tenant_id, AgendaProfessional.id == professional_id))
        raise CatalogError("professional_not_found", 404) if exists is None else \
            CatalogError("professional_not_eligible", 409)
    return rows


def _offer(service, variant, professional, link):
    if variant is not None:
        duration, price = variant.duration_minutes, variant.price
    else:
        duration = link.custom_duration_minutes or service.duration_minutes
        price = link.custom_price if link.custom_price is not None else service.price
    return Offer(professional, duration, Decimal(price), deposit_for(service, price))


# ---------------------------------------------------------------------------------------------- motor

def _int_param(value, field, *, required=False):
    if value is None or value == "":
        if required:
            raise CatalogError(f"{field}_required", field=field)
        return None
    if isinstance(value, bool):
        raise CatalogError("invalid_id", field=field)
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise CatalogError("invalid_id", field=field) from None
    if number <= 0:
        raise CatalogError("invalid_id", field=field)
    return number


def availability(tenant_id, *, branch_id, service_id, variant_id=None, professional_id=None, date_from=None,
                 days=1, apply_policy=True, online_only=False, now=None, exclude_appointment_id=None,
                 _context=None, _exact_start=None):
    """Espacios libres por día. ``now`` (UTC) solo se inyecta en pruebas.

    ``exclude_appointment_id`` ignora la ocupación de una cita (reprogramación). ``_context`` (dict) recibe los datos
    internos que necesita la reserva (servicio, variante, recursos) para no volver a consultarlos.
    ``_exact_start`` (UTC, AGENDA-CALENDAR-01, walk-in) evalúa solo ese inicio aunque no esté alineado al intervalo
    ni respete la anticipación mínima; las demás reglas (horario, citas, bloqueos, recursos) son las mismas.
    Los bloqueos de agenda (``agenda_calendar_blocks``) ocupan al profesional o al recurso como una cita.
    """
    branch_id = _int_param(branch_id, "branch_id", required=True)
    service_id = _int_param(service_id, "service_id", required=True)
    variant_id = _int_param(variant_id, "variant_id")
    professional_id = _int_param(professional_id, "professional_id")
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_AVAILABILITY_DAYS:
        raise CatalogError("invalid_days", max=MAX_AVAILABILITY_DAYS)
    now = (now or datetime.now(UTC)).astimezone(UTC).replace(tzinfo=None)

    branch = branch_service.get_branch(tenant_id, branch_id)
    tz = zone(branch.timezone)
    first_day = _parse_date(date_from, "from") if date_from else now.replace(tzinfo=UTC).astimezone(tz).date()
    service, variant = _load_service(tenant_id, branch.id, service_id, variant_id, online_only)
    settings = get_settings(tenant_id)
    step = timedelta(minutes=settings["slot_interval_minutes"])
    before = timedelta(minutes=service.buffer_before_minutes)
    after = timedelta(minutes=service.buffer_after_minutes)

    earliest, latest = now, None
    if _exact_start is not None:
        earliest, apply_policy = None, False
    elif apply_policy:
        earliest = now + timedelta(minutes=settings["min_advance_minutes"])
        today_local = now.replace(tzinfo=UTC).astimezone(tz).date()
        latest = day_start_utc(today_local + timedelta(days=settings["max_advance_days"] + 1), tz)

    day_list = [first_day + timedelta(days=i) for i in range(days)]
    range_start = day_start_utc(day_list[0], tz)
    range_end = day_start_utc(day_list[-1] + timedelta(days=1), tz)
    branch_days = {d["date"]: d for d in branch_service.effective_hours(
        tenant_id, branch.id, day_list[0].isoformat(), days)["days"]}

    offers = [_offer(service, variant, p, link)
              for p, link in _eligible(tenant_id, branch.id, service, professional_id, online_only)]
    margin = timedelta(minutes=max([o.duration for o in offers], default=0)
                       + service.buffer_before_minutes + service.buffer_after_minutes + 1)
    for offer in offers:
        hours = pros.effective_hours(tenant_id, offer.professional.id, branch.id, day_list[0].isoformat(), days)
        for day in hours["days"]:
            offer.working[day["date"]] = [
                (local_to_utc(date.fromisoformat(day["date"]), pros._minutes(i["opens_at"]), tz),
                 local_to_utc(date.fromisoformat(day["date"]), pros._minutes(i["closes_at"]), tz))
                for i in day["intervals"]]
    if offers:
        rows = db.session.execute(_active_appointments(select(
            AgendaAppointment.professional_id, AgendaAppointment.occupied_from, AgendaAppointment.occupied_until,
            AgendaAppointment.service_id, AgendaAppointment.start_at, AgendaAppointment.end_at).where(
            AgendaAppointment.tenant_id == tenant_id,
            AgendaAppointment.professional_id.in_([o.professional.id for o in offers]),
            AgendaAppointment.occupied_from < range_end + margin,
            AgendaAppointment.occupied_until > range_start - margin), now, exclude_appointment_id)).all()
        by_pro = {o.professional.id: o for o in offers}
        for pro_id, occ_from, occ_until, svc_id, start_at, end_at in rows:
            by_pro[pro_id].busy.append((occ_from, occ_until, svc_id, start_at, end_at))
        for pro_id, b_from, b_until in db.session.execute(select(
                AgendaCalendarBlock.professional_id, AgendaCalendarBlock.starts_at, AgendaCalendarBlock.ends_at).where(
                AgendaCalendarBlock.tenant_id == tenant_id, AgendaCalendarBlock.deleted_at.is_(None),
                AgendaCalendarBlock.professional_id.in_(list(by_pro)),
                AgendaCalendarBlock.starts_at < range_end + margin,
                AgendaCalendarBlock.ends_at > range_start - margin)).all():
            by_pro[pro_id].busy.append((b_from, b_until, None, None, None))  # bloqueo: siempre conflicto

    units, resource_busy = _resources(tenant_id, branch.id, service, range_start - margin, range_end + margin, now,
                                      exclude_appointment_id)
    if _context is not None:
        _context.update(branch=branch, service=service, variant=variant, units=units, resource_busy=resource_busy,
                        offers={o.professional.id: o for o in offers}, now=now)

    result = []
    for day in day_list:
        key = day.isoformat()
        origin = day_start_utc(day, tz)
        slots, stats = {}, {"working": False, "in_window": False, "pro_free": False}
        for offer in offers:
            working = offer.working.get(key, [])
            if working:
                stats["working"] = True
            duration = timedelta(minutes=offer.duration)
            if _exact_start is not None:
                starts = [_exact_start] if any(w_start <= _exact_start - before and _exact_start + duration <= w_end
                                               for w_start, w_end in working) else []
            else:
                starts = generate_starts(working=working, duration=duration, before=before, step=step,
                                         origin=origin, earliest=earliest, latest=latest)
            for s in starts:
                stats["in_window"] = True
                occ_from, occ_until = s - before, s + duration + after
                session, conflict = _session(offer, service, s, s + duration, occ_from, occ_until)
                if conflict:
                    continue
                stats["pro_free"] = True
                if session == 0 and not _resources_free(units, resource_busy, occ_from, occ_until):
                    continue
                slots.setdefault(s, []).append({
                    "id": offer.professional.id, "display_name": offer.professional.display_name,
                    "color": offer.professional.color, "duration_minutes": offer.duration,
                    "end_at": _iso(s + duration), "end_local": _local(s + duration, tz),
                    "price": str(offer.price), "deposit_amount": str(offer.deposit),
                    "spots_left": service.max_clients - session,
                })
        reason = None
        if not slots:
            branch_day = branch_days[key]
            if not branch_day["open"]:
                reason = branch_day["source"]
            elif not offers:
                reason = "no_eligible_professionals"
            elif not stats["working"]:
                reason = "no_professionals_working"
            elif not stats["in_window"]:
                reason = "outside_booking_window"
            elif not stats["pro_free"]:
                reason = "fully_booked"
            else:
                reason = "resources_unavailable"
        result.append({
            "date": key, "weekday": day.weekday(), "reason": reason,
            "slots": [{"start_at": _iso(s), "start_local": _local(s, tz), "professionals": p}
                      for s, p in sorted(slots.items())],
        })
    return {
        "branch_id": branch.id, "timezone": branch.timezone, "service_id": service.id,
        "variant_id": variant.id if variant else None, "professional_id": professional_id,
        "currency": service.currency, "slot_interval_minutes": settings["slot_interval_minutes"],
        "buffer_before_minutes": service.buffer_before_minutes, "buffer_after_minutes": service.buffer_after_minutes,
        "apply_policy": bool(apply_policy), "online_only": bool(online_only),
        "eligible_professionals": len(offers), "generated_at": _iso(now), "days": result,
    }


def _session(offer, service, start, end, occ_from, occ_until):
    """(lugares ocupados en una sesión grupal que empieza en ``start``, ¿hay conflicto?)."""
    taken, conflict = 0, False
    for b_from, b_until, svc_id, b_start, b_end in offer.busy:
        if not (occ_from < b_until and b_from < occ_until):
            continue
        if service.max_clients > 1 and svc_id == service.id and b_start == start and b_end == end:
            taken += 1
        else:
            conflict = True
    if taken >= service.max_clients:
        conflict = True
    return taken, conflict


def _resources(tenant_id, branch_id, service, frm, to, now, exclude_appointment_id=None):
    """Recursos activos de la sucursal por tipo requerido y su ocupación en la ventana."""
    needs = {r.resource_type: r.quantity for r in db.session.scalars(select(AgendaServiceResource).where(
        AgendaServiceResource.service_id == service.id))}
    if not needs:
        return {}, {}
    rows = db.session.scalars(select(AgendaResource).where(
        AgendaResource.tenant_id == tenant_id, AgendaResource.branch_id == branch_id,
        AgendaResource.status == "active", AgendaResource.resource_type.in_(list(needs)))).all()
    units = {kind: {"quantity": qty, "resources": [(r.id, r.capacity) for r in rows if r.resource_type == kind]}
             for kind, qty in needs.items()}
    busy = {}
    if rows:
        query = select(AgendaAppointmentResource.resource_id, AgendaAppointmentResource.occupied_from,
                       AgendaAppointmentResource.occupied_until).join(
            AgendaAppointment, AgendaAppointment.id == AgendaAppointmentResource.appointment_id).where(
            AgendaAppointmentResource.tenant_id == tenant_id,
            AgendaAppointmentResource.resource_id.in_([r.id for r in rows]),
            AgendaAppointmentResource.occupied_from < to, AgendaAppointmentResource.occupied_until > frm)
        capacity = {r.id: r.capacity for r in rows}
        rows = db.session.execute(_active_appointments(query, now, exclude_appointment_id)).all()
        for resource_id, b_from, b_until in rows:
            busy.setdefault(resource_id, []).append((b_from, b_until))
        # Un recurso bloqueado no tiene ningún lugar libre: se ocupa toda su capacidad.
        for resource_id, b_from, b_until in db.session.execute(select(
                AgendaCalendarBlock.resource_id, AgendaCalendarBlock.starts_at, AgendaCalendarBlock.ends_at).where(
                AgendaCalendarBlock.tenant_id == tenant_id, AgendaCalendarBlock.deleted_at.is_(None),
                AgendaCalendarBlock.resource_id.in_(list(capacity)),
                AgendaCalendarBlock.starts_at < to, AgendaCalendarBlock.ends_at > frm)).all():
            busy.setdefault(resource_id, []).extend([(b_from, b_until)] * capacity[resource_id])
    return units, busy


def assign_resources(units, busy, occ_from, occ_until):
    """Recursos a apartar (menor id con lugar) por cada tipo requerido, o ``None`` si falta alguno."""
    chosen = []
    for need in units.values():
        free = [resource_id for resource_id, capacity in sorted(need["resources"])
                if sum(1 for b_from, b_until in busy.get(resource_id, [])
                       if occ_from < b_until and b_from < occ_until) < capacity]
        if len(free) < need["quantity"]:
            return None
        chosen.extend(free[:need["quantity"]])
    return chosen


def _resources_free(units, busy, occ_from, occ_until):
    return assign_resources(units, busy, occ_from, occ_until) is not None


def _iso(value):
    return value.replace(microsecond=0).isoformat() + "Z"


def _local(value, tz):
    return value.replace(tzinfo=UTC).astimezone(tz).strftime("%H:%M")
