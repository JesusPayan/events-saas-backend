"""AGENDA-CALENDAR-02: citas recurrentes (series).

- Una serie genera de 2 a 26 citas **normales** (cada una con el mismo bloqueo, recálculo, precio congelado e historial
  que una reserva suelta) a la misma **hora local** de la sucursal: semanal, cada 2 semanas o mensual (mismo día del
  mes; si el mes no lo tiene, el último día). Así una cita de las 10:00 sigue a las 10:00 tras un cambio de horario.
- ``skip_unavailable=false`` (por defecto): si alguna fecha no está libre no se crea nada (``409 series_unavailable``
  con las fechas). ``true``: se crean las que caben y se informan las omitidas.
- Estados iniciales: ``confirmed`` o ``pending_confirmation`` (los apartados con vencimiento no aplican a una serie).
- Cancelar una serie cancela sus citas **futuras** que todavía se pueden cancelar, con motivo e historial; las pasadas
  y las ya atendidas no cambian.
- Las funciones de escritura no hacen commit (la ruta confirma junto con la clave de idempotencia).
"""
import calendar
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select

from app.extensions import db
from app.models.agenda_booking import SERIES_FREQUENCIES, AgendaAppointment, AgendaAppointmentSeries
from app.models.branches import Branch
from app.services import agenda_availability_service as engine
from app.services import agenda_booking_service as booking
from app.services.agenda_catalog_service import CatalogError
from app.services.branch_service import zone

UTC = timezone.utc
SERIES_STATUSES = ("confirmed", "pending_confirmation")
MIN_OCCURRENCES, MAX_OCCURRENCES = 2, 26
MAX_SPAN_DAYS = 366
CANCELABLE = ("pending_confirmation", "pending_payment", "confirmed")
SERIES_FIELDS = booking.CREATE_FIELDS - {"hold_minutes"} | {"recurrence", "skip_unavailable"}


def _branch(tenant_id, branch_id):
    branch_id = engine._int_param(branch_id, "branch_id", required=True)
    branch = db.session.scalar(select(Branch).where(Branch.tenant_id == tenant_id, Branch.id == branch_id))
    if branch is None:
        raise CatalogError("branch_not_found", 404)
    return branch


def _add_months(day, months):
    month0 = day.month - 1 + months
    year, month = day.year + month0 // 12, month0 % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def occurrence_dates(first, frequency, count):
    if frequency == "weekly":
        return [first + timedelta(weeks=i) for i in range(count)]
    if frequency == "biweekly":
        return [first + timedelta(weeks=2 * i) for i in range(count)]
    return [_add_months(first, i) for i in range(count)]


def _parse_recurrence(payload):
    rule = payload.get("recurrence")
    if not isinstance(rule, dict) or set(rule) - {"frequency", "count"}:
        raise CatalogError("invalid_field", field="recurrence")
    frequency, count = rule.get("frequency"), rule.get("count")
    if frequency not in SERIES_FREQUENCIES:
        raise CatalogError("invalid_frequency", field="recurrence.frequency", allowed=list(SERIES_FREQUENCIES))
    if isinstance(count, bool) or not isinstance(count, int) or not MIN_OCCURRENCES <= count <= MAX_OCCURRENCES:
        raise CatalogError("invalid_number", field="recurrence.count", min=MIN_OCCURRENCES, max=MAX_OCCURRENCES)
    return frequency, count


def _plan(tenant_id, payload):
    """Fechas y horas (UTC) de la serie a partir del primer ``start_at`` y la regla, en la zona de la sucursal."""
    if not isinstance(payload, dict) or set(payload) - SERIES_FIELDS:
        raise CatalogError("invalid_fields")
    frequency, count = _parse_recurrence(payload)
    start = booking.parse_start(payload.get("start_at"))
    branch = _branch(tenant_id, payload.get("branch_id"))
    tz = zone(branch.timezone)
    local = start.replace(tzinfo=UTC).astimezone(tz)
    dates = occurrence_dates(local.date(), frequency, count)
    if (dates[-1] - dates[0]).days > MAX_SPAN_DAYS:
        raise CatalogError("series_too_long", max_days=MAX_SPAN_DAYS)
    starts = []
    for d in dates:
        wall = datetime.combine(d, time(local.hour, local.minute), tzinfo=tz)
        starts.append(wall.astimezone(UTC).replace(tzinfo=None))
    return branch, tz, frequency, count, local, starts


def _occurrence(start, tz, *, available, professional=None, reason=None):
    local = start.replace(tzinfo=UTC).astimezone(tz)
    data = {"start_at": engine._iso(start), "date_local": local.date().isoformat(), "start_local": local.strftime("%H:%M"),
            "available": available}
    if professional is not None:
        data["professional"] = professional
    if reason:
        data["reason"] = reason
    return data


def preview(tenant_id, payload, *, now=None):
    """Qué fechas de la serie están libres hoy (sin bloquear nada; reservar vuelve a validar con bloqueo)."""
    now = booking._now(now)
    branch, tz, frequency, count, local, starts = _plan(tenant_id, payload)
    apply_policy = booking._bool(payload.get("apply_policy"), "apply_policy", False)
    out = []
    for start in starts:
        day = start.replace(tzinfo=UTC).astimezone(tz).date().isoformat()
        result = engine.availability(
            tenant_id, branch_id=branch.id, service_id=payload.get("service_id"), variant_id=payload.get("variant_id"),
            professional_id=payload.get("professional_id"), date_from=day, days=1, apply_policy=apply_policy,
            now=now.replace(tzinfo=UTC))
        slot = booking._find_slot(result, start)
        if slot:
            first = slot["professionals"][0]
            out.append(_occurrence(start, tz, available=True,
                                   professional={"id": first["id"], "display_name": first["display_name"]}))
        else:
            out.append(_occurrence(start, tz, available=False, reason=result["days"][0].get("reason") or "taken"))
    return {"branch_id": branch.id, "timezone": branch.timezone, "frequency": frequency, "count": count,
            "occurrences": out, "available_count": sum(1 for o in out if o["available"])}


def create_series(tenant_id, actor_id, payload, *, now=None):
    now = booking._now(now)
    branch, tz, frequency, count, local, starts = _plan(tenant_id, payload)
    status = payload.get("status", "confirmed")
    if status not in SERIES_STATUSES:
        raise CatalogError("invalid_status", field="status", allowed=list(SERIES_STATUSES))
    if payload.get("hold_minutes") is not None:
        raise CatalogError("hold_requires_pending_payment", field="hold_minutes")
    skip = booking._bool(payload.get("skip_unavailable"), "skip_unavailable", False)
    opts = booking._parse_create(payload)
    client = booking._client(tenant_id, payload)
    if client.id is None:
        db.session.add(client)
        db.session.flush()
    series = AgendaAppointmentSeries(
        tenant_id=tenant_id, branch_id=branch.id, client_id=client.id, frequency=frequency, occurrences=count,
        first_date=local.date(), local_time=local.strftime("%H:%M"), created_by=actor_id)
    db.session.add(series)
    db.session.flush()
    created, skipped = [], []
    for start in starts:
        # Cada cita en su propio punto de guardado: una fecha ocupada no deshace las anteriores (si se permite omitir).
        nested = db.session.begin_nested()
        try:
            appointment = booking._book(tenant_id, actor_id, payload, client=client, start=start, now=now,
                                        series_id=series.id, **opts)
            nested.commit()
            created.append(appointment)
        except CatalogError as exc:
            nested.rollback()
            if exc.code != "slot_unavailable":
                raise
            skipped.append(_occurrence(start, tz, available=False, reason="taken"))
    if skipped and not skip:
        raise CatalogError("series_unavailable", 409, unavailable=skipped)
    if not created:
        raise CatalogError("series_unavailable", 409, unavailable=skipped)
    return series, created, skipped


def get_series(tenant_id, series_id):
    series = db.session.scalar(select(AgendaAppointmentSeries).where(
        AgendaAppointmentSeries.tenant_id == tenant_id, AgendaAppointmentSeries.id == series_id))
    if series is None:
        raise CatalogError("series_not_found", 404)
    return series


def series_appointments(tenant_id, series_id, *, lock=False):
    query = select(AgendaAppointment).where(AgendaAppointment.tenant_id == tenant_id,
                                            AgendaAppointment.series_id == series_id) \
        .order_by(AgendaAppointment.start_at, AgendaAppointment.id)
    return db.session.scalars(query.with_for_update() if lock else query).all()


def serialize_series(series, appointments, *, skipped=None, now=None):
    branches = {}
    preloaded = booking.prefetch(list(appointments))  # AGENDA-QA-01
    data = {"id": series.id, "branch_id": series.branch_id, "client_id": series.client_id,
            "frequency": series.frequency, "occurrences": series.occurrences,
            "first_date": series.first_date.isoformat(), "local_time": series.local_time,
            "created_by": series.created_by, "created_at": engine._iso(series.created_at),
            "appointments": [booking.serialize_appointment(a, branches=branches, now=now, preloaded=preloaded)
                             for a in appointments]}
    if skipped is not None:
        data["skipped"] = skipped
    return data


def cancel_series(tenant_id, series_id, actor_id, reason, *, now=None):
    """Cancela las citas futuras de la serie que aún se pueden cancelar. Devuelve (serie, citas, canceladas)."""
    now = booking._now(now)
    series = get_series(tenant_id, series_id)
    reason = booking._text(reason, "reason", 300, required=True)
    if len(reason) < 3:
        raise CatalogError("required_field", field="reason")
    appointments = series_appointments(tenant_id, series.id, lock=True)
    canceled = []
    for a in appointments:
        if a.start_at > now and a.status in CANCELABLE:
            previous = a.status
            a.status, a.cancel_reason = "canceled", reason
            booking._history(a, "status_changed", "canceled", actor_id, from_status=previous, reason=reason,
                             details={"series_id": series.id})
            canceled.append(a.id)
    if not canceled:
        raise CatalogError("nothing_to_cancel", 409)
    db.session.flush()
    return series, appointments, canceled
