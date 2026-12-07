"""AGENDA-CALENDAR-01: vista de calendario de una sucursal y bloqueos de agenda.

- ``calendar_view`` junta en una sola respuesta lo que pinta el calendario (día, semana, mes, por profesional o por
  recurso): citas del rango con sus recursos, bloqueos y —en rangos de hasta 14 días— el horario efectivo de la
  sucursal y de cada profesional (hora local). No calcula disponibilidad: para eso está el motor.
- Un **bloqueo** ocupa la agenda de un profesional o un recurso (comida, junta, mantenimiento). El motor de
  disponibilidad lo trata como una cita, así que bloquea reservas, reprogramaciones y walk-ins. Crear un bloqueo
  bloquea la fila del profesional o del recurso (mismo orden que las reservas) y se rechaza si se empalma con citas
  que ocupan agenda (``409 block_overlaps_appointments``). Retirar un bloqueo no lo borra (``deleted_at``).
- Las funciones de escritura no hacen commit; la ruta confirma.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment, AgendaAppointmentResource, AgendaCalendarBlock
from app.models.agenda_catalog import AgendaProfessional, AgendaProfessionalBranch
from app.models.branches import AgendaResource
from app.services import agenda_availability_service as engine
from app.services import agenda_booking_service as booking
from app.services import agenda_professional_service as pros
from app.services import branch_service
from app.services.agenda_catalog_service import CatalogError
from app.services.branch_service import _parse_date, _text, zone

UTC = timezone.utc
MAX_CALENDAR_DAYS = 42  # mes completo en cuadrícula de 6 semanas
HOURS_MAX_DAYS = 14  # el horario efectivo solo se envía en vistas de día y semana
MAX_BLOCK_DAYS = 31
HIDDEN_STATUSES = ("canceled", "expired")
BLOCK_FIELDS = {"branch_id", "professional_id", "resource_id", "starts_at", "ends_at", "reason"}


def _now(now=None):
    return booking._now(now)


# ---------------------------------------------------------------------------------------------- vista

def calendar_view(tenant_id, *, branch_id, date_from=None, date_to=None, include_canceled=False, now=None):
    now = _now(now)
    branch = branch_service.get_branch(tenant_id, engine._int_param(branch_id, "branch_id", required=True))
    tz = zone(branch.timezone)
    first = _parse_date(date_from, "from") if date_from else now.replace(tzinfo=UTC).astimezone(tz).date()
    last = _parse_date(date_to, "to") if date_to else first
    if last < first:
        raise CatalogError("invalid_date_range")
    days = (last - first).days + 1
    if days > MAX_CALENDAR_DAYS:
        raise CatalogError("date_range_too_long", max_days=MAX_CALENDAR_DAYS)
    range_start = engine.day_start_utc(first, tz)
    range_end = engine.day_start_utc(last + timedelta(days=1), tz)

    professionals = db.session.scalars(select(AgendaProfessional).join(
        AgendaProfessionalBranch, AgendaProfessionalBranch.professional_id == AgendaProfessional.id).where(
        AgendaProfessional.tenant_id == tenant_id, AgendaProfessionalBranch.branch_id == branch.id)
        .order_by(AgendaProfessional.display_name, AgendaProfessional.id)).all()
    resources = db.session.scalars(select(AgendaResource).where(
        AgendaResource.tenant_id == tenant_id, AgendaResource.branch_id == branch.id)
        .order_by(AgendaResource.resource_type, AgendaResource.name, AgendaResource.id)).all()

    query = select(AgendaAppointment).where(
        AgendaAppointment.tenant_id == tenant_id, AgendaAppointment.branch_id == branch.id,
        AgendaAppointment.start_at < range_end, AgendaAppointment.end_at > range_start)
    if not include_canceled:
        query = query.where(AgendaAppointment.status.not_in(HIDDEN_STATUSES))
    appointments = db.session.scalars(query.order_by(AgendaAppointment.start_at, AgendaAppointment.id)).all()
    resource_ids = {}
    if appointments:
        for appointment_id, resource_id in db.session.execute(select(
                AgendaAppointmentResource.appointment_id, AgendaAppointmentResource.resource_id).where(
                AgendaAppointmentResource.appointment_id.in_([a.id for a in appointments]))):
            resource_ids.setdefault(appointment_id, []).append(resource_id)
    branches = {}
    items = []
    preloaded = booking.prefetch(appointments)
    for a in appointments:
        data = booking.serialize_appointment(a, branches=branches, now=now, preloaded=preloaded)
        data["resource_ids"] = sorted(resource_ids.get(a.id, []))
        data["can_move"] = a.status in booking.RESCHEDULABLE and not data["hold_expired"]
        items.append(data)

    blocks = _blocks_in(tenant_id, branch.id, range_start, range_end)

    hours = None
    if days <= HOURS_MAX_DAYS:
        branch_hours = branch_service.effective_hours(tenant_id, branch.id, first.isoformat(), days)
        hours = {"branch": {d["date"]: d["intervals"] for d in branch_hours["days"]}, "professionals": {}}
        for p in professionals:
            if p.status != "active":
                continue
            pro_hours = pros.effective_hours(tenant_id, p.id, branch.id, first.isoformat(), days)
            hours["professionals"][str(p.id)] = {d["date"]: d["intervals"] for d in pro_hours["days"]}

    settings = engine.get_settings(tenant_id)
    return {
        "branch_id": branch.id, "timezone": branch.timezone, "from": first.isoformat(), "to": last.isoformat(),
        "slot_interval_minutes": settings["slot_interval_minutes"], "generated_at": engine._iso(now),
        "professionals": [{"id": p.id, "display_name": p.display_name, "color": p.color, "status": p.status}
                          for p in professionals],
        "resources": [{"id": r.id, "name": r.name, "resource_type": r.resource_type, "capacity": r.capacity,
                       "status": r.status} for r in resources],
        "appointments": items,
        "blocks": [serialize_block(b, tz) for b in blocks],
        "hours": hours,
    }


def _blocks_in(tenant_id, branch_id, frm, to):
    return db.session.scalars(select(AgendaCalendarBlock).where(
        AgendaCalendarBlock.tenant_id == tenant_id, AgendaCalendarBlock.branch_id == branch_id,
        AgendaCalendarBlock.deleted_at.is_(None), AgendaCalendarBlock.starts_at < to, AgendaCalendarBlock.ends_at > frm)
        .order_by(AgendaCalendarBlock.starts_at, AgendaCalendarBlock.id)).all()


def serialize_block(b, tz):
    return {
        "id": b.id, "branch_id": b.branch_id, "professional_id": b.professional_id, "resource_id": b.resource_id,
        "starts_at": engine._iso(b.starts_at), "ends_at": engine._iso(b.ends_at),
        "start_local": engine._local(b.starts_at, tz), "end_local": engine._local(b.ends_at, tz),
        "date_local": b.starts_at.replace(tzinfo=UTC).astimezone(tz).date().isoformat(),
        "reason": b.reason, "created_by": b.created_by, "created_at": engine._iso(b.created_at),
    }


# ---------------------------------------------------------------------------------------------- bloqueos

def _parse_instant(value, field):
    if not isinstance(value, str) or not value:
        raise CatalogError("required_field", field=field)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise CatalogError("invalid_datetime", field=field) from None
    if parsed.tzinfo is None:
        raise CatalogError("invalid_datetime", field=field)
    if parsed.second or parsed.microsecond:
        raise CatalogError("invalid_datetime", field=field)
    return parsed.astimezone(UTC).replace(tzinfo=None)


def create_block(tenant_id, actor_id, payload, *, now=None):
    """Crea un bloqueo. Llamar después de ``booking.begin_read_committed()``."""
    if not isinstance(payload, dict) or set(payload) - BLOCK_FIELDS:
        raise CatalogError("invalid_fields")
    branch = branch_service.get_branch(tenant_id, engine._int_param(payload.get("branch_id"), "branch_id",
                                                                    required=True))
    professional_id = engine._int_param(payload.get("professional_id"), "professional_id")
    resource_id = engine._int_param(payload.get("resource_id"), "resource_id")
    if (professional_id is None) == (resource_id is None):
        raise CatalogError("block_target_required", field="professional_id")
    starts_at = _parse_instant(payload.get("starts_at"), "starts_at")
    ends_at = _parse_instant(payload.get("ends_at"), "ends_at")
    if ends_at <= starts_at:
        raise CatalogError("invalid_date_range", field="ends_at")
    if ends_at - starts_at > timedelta(days=MAX_BLOCK_DAYS):
        raise CatalogError("block_too_long", max_days=MAX_BLOCK_DAYS)
    reason = _text(payload.get("reason"), "reason", 200)
    now = _now(now)

    # Mismo orden de bloqueo que las reservas: profesional o recurso (fila) y después se revisan las citas.
    if professional_id is not None:
        pro = db.session.scalar(select(AgendaProfessional).where(
            AgendaProfessional.tenant_id == tenant_id, AgendaProfessional.id == professional_id).with_for_update())
        if pro is None:
            raise CatalogError("professional_not_found", 404)
        assigned = db.session.scalar(select(AgendaProfessionalBranch.professional_id).where(
            AgendaProfessionalBranch.professional_id == pro.id, AgendaProfessionalBranch.branch_id == branch.id))
        if assigned is None:
            raise CatalogError("branch_not_assigned", branch_id=branch.id)
        overlap = select(AgendaAppointment.id).where(
            AgendaAppointment.tenant_id == tenant_id, AgendaAppointment.professional_id == pro.id,
            AgendaAppointment.occupied_from < ends_at, AgendaAppointment.occupied_until > starts_at)
    else:
        resource = db.session.scalar(select(AgendaResource).where(
            AgendaResource.tenant_id == tenant_id, AgendaResource.id == resource_id).with_for_update())
        if resource is None or resource.branch_id != branch.id:
            raise CatalogError("resource_not_found", 404)
        overlap = select(AgendaAppointment.id).join(
            AgendaAppointmentResource, AgendaAppointmentResource.appointment_id == AgendaAppointment.id).where(
            AgendaAppointmentResource.tenant_id == tenant_id, AgendaAppointmentResource.resource_id == resource.id,
            AgendaAppointmentResource.occupied_from < ends_at, AgendaAppointmentResource.occupied_until > starts_at)
    conflicts = db.session.scalars(engine._active_appointments(overlap, now).order_by(AgendaAppointment.id)).all()
    if conflicts:
        raise CatalogError("block_overlaps_appointments", 409, appointment_ids=list(conflicts)[:20])

    block = AgendaCalendarBlock(tenant_id=tenant_id, branch_id=branch.id, professional_id=professional_id,
                                resource_id=resource_id, starts_at=starts_at, ends_at=ends_at, reason=reason,
                                created_by=actor_id)
    db.session.add(block)
    db.session.flush()
    branch_service._audit(actor_id, "agenda.block.created", tenant_id, "agenda_calendar_block", block.id, {
        "branch_id": branch.id, "professional_id": professional_id, "resource_id": resource_id,
        "starts_at": engine._iso(starts_at), "ends_at": engine._iso(ends_at), "reason": reason})
    return block, zone(branch.timezone)


def delete_block(tenant_id, actor_id, block_id, *, now=None):
    block = db.session.scalar(select(AgendaCalendarBlock).where(
        AgendaCalendarBlock.tenant_id == tenant_id, AgendaCalendarBlock.id == block_id,
        AgendaCalendarBlock.deleted_at.is_(None)).with_for_update())
    if block is None:
        raise CatalogError("block_not_found", 404)
    block.deleted_at, block.deleted_by = _now(now), actor_id
    branch_service._audit(actor_id, "agenda.block.deleted", tenant_id, "agenda_calendar_block", block.id, {
        "professional_id": block.professional_id, "resource_id": block.resource_id,
        "starts_at": engine._iso(block.starts_at), "ends_at": engine._iso(block.ends_at)})
    return block


def list_blocks(tenant_id, *, branch_id, date_from=None, date_to=None, now=None):
    now = _now(now)
    branch = branch_service.get_branch(tenant_id, engine._int_param(branch_id, "branch_id", required=True))
    tz = zone(branch.timezone)
    first = _parse_date(date_from, "from") if date_from else now.replace(tzinfo=UTC).astimezone(tz).date()
    last = _parse_date(date_to, "to") if date_to else first + timedelta(days=6)
    if last < first:
        raise CatalogError("invalid_date_range")
    if (last - first).days + 1 > booking.MAX_LIST_DAYS:
        raise CatalogError("date_range_too_long", max_days=booking.MAX_LIST_DAYS)
    rows = _blocks_in(tenant_id, branch.id, engine.day_start_utc(first, tz),
                      engine.day_start_utc(last + timedelta(days=1), tz))
    return {"from": first.isoformat(), "to": last.isoformat(), "timezone": branch.timezone,
            "items": [serialize_block(b, tz) for b in rows]}

