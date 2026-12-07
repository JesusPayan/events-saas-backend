"""AGENDA-DASH-01: tablero y reportes básicos de EasiAcc Agenda.

Definiciones (también en ``docs/agenda/AGENDA-DASH-01.md``). Todo se deriva de las citas y los cobros; nada se guarda.

- **Periodo**: fechas locales en la zona de la empresa (o de la sucursal filtrada), máximo ``MAX_DAYS``. Se compara
  contra el periodo anterior de igual duración.
- **Citas**: por fecha de inicio. «Agendadas» = todas salvo canceladas y apartados vencidos (``expired``).
- **Tasa de inasistencia** = inasistencias / (atendidas + inasistencias).
  **Tasa de cancelación** = canceladas / (agendadas + canceladas).
- **Cobrado neto** (criterio de caja, igual que Finanzas): cobros recibidos (``confirmed`` o ``refunded``) por fecha de
  pago − reembolsos por fecha de reembolso; por moneda, sin conversión. Los cobros por revisar no cuentan.
- **Valor promedio**: precio congelado de las citas atendidas / número de citas atendidas, por moneda.
- **Clientes nuevos**: con su primera cita atendida en el periodo; **recurrentes**: atendidos en el periodo con una
  cita atendida anterior.
- **Ocupación** = minutos de servicio reservados (citas agendadas, incluidas inasistencias) / minutos de trabajo de los
  profesionales activos (horario de la sucursal ∩ horario del profesional − ausencias − bloqueos de agenda), con el
  mismo cálculo que el motor de disponibilidad (``agenda_professional_service.effective_hours``).
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment, AgendaAppointmentItem, AgendaCalendarBlock
from app.models.agenda_catalog import AgendaProfessional, AgendaProfessionalBranch
from app.models.agenda_payments import AgendaAppointmentPayment, AgendaPaymentRefund
from app.models.branches import Branch
from app.models.crm import Client
from app.models.tenant import Tenant
from app.services import agenda_availability_service as engine
from app.services import agenda_professional_service as pros
from app.services.agenda_catalog_service import CatalogError
from app.services.branch_service import DEFAULT_TIMEZONE, _parse_date, zone

UTC = timezone.utc
ZERO = Decimal("0.00")
MAX_DAYS = 62
DEFAULT_DAYS = 30
EXPORT_LIMIT = 5000
NOT_BOOKED = ("canceled", "expired")
RECEIVED = ("confirmed", "refunded")
UPCOMING = ("pending_confirmation", "pending_payment", "confirmed", "checked_in", "in_progress")
SOURCES = ("panel", "portal", "walk_in")
TOP = 10


def _now(now=None):
    return (now or datetime.now(UTC)).astimezone(UTC).replace(tzinfo=None)


def _iso(value):
    return engine._iso(value)


def _pct(cur, prev):
    if prev in (None, 0):
        return None
    return round((cur - prev) / prev * 100, 1)


def _rate(part, whole):
    return round(part / whole * 100, 1) if whole else None


def _money(value):
    return f"{Decimal(value or 0).quantize(Decimal('0.01')):.2f}"


def _int(value, field):
    if value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise CatalogError("invalid_number", field=field) from None
    if number <= 0:
        raise CatalogError("invalid_number", field=field)
    return number


class Period:
    def __init__(self, first, last, tz):
        self.first, self.last, self.tz = first, last, tz
        self.start = engine.day_start_utc(first, tz)
        self.end = engine.day_start_utc(last + timedelta(days=1), tz)
        self.days = (last - first).days + 1

    def local_date(self, dt_utc):
        return dt_utc.replace(tzinfo=UTC).astimezone(self.tz).date()

    def previous(self):
        return Period(self.first - timedelta(days=self.days), self.first - timedelta(days=1), self.tz)


def _scope(tenant_id, args, now):
    """Filtros comunes: ``from``, ``to``, ``branch_id``, ``professional_id``. Zona de la sucursal o de la empresa."""
    branch_id = _int(args.get("branch_id"), "branch_id")
    professional_id = _int(args.get("professional_id"), "professional_id")
    if branch_id is not None:
        tz_name = db.session.scalar(select(Branch.timezone).where(Branch.tenant_id == tenant_id,
                                                                   Branch.id == branch_id))
        if tz_name is None:
            raise CatalogError("branch_not_found", 404)
    else:
        tz_name = db.session.scalar(select(Tenant.timezone).where(Tenant.id == tenant_id))
    if professional_id is not None and db.session.scalar(select(AgendaProfessional.id).where(
            AgendaProfessional.tenant_id == tenant_id, AgendaProfessional.id == professional_id)) is None:
        raise CatalogError("professional_not_found", 404)
    tz_name = tz_name or DEFAULT_TIMEZONE
    tz = zone(tz_name)
    today = now.replace(tzinfo=UTC).astimezone(tz).date()
    last = _parse_date(args.get("to"), "to") if args.get("to") else today
    first = _parse_date(args.get("from"), "from") if args.get("from") else last - timedelta(days=DEFAULT_DAYS - 1)
    if last < first:
        raise CatalogError("invalid_date_range")
    if (last - first).days + 1 > MAX_DAYS:
        raise CatalogError("date_range_too_long", max_days=MAX_DAYS)
    return {"branch_id": branch_id, "professional_id": professional_id, "tz": tz, "tz_name": tz_name,
            "today": today, "period": Period(first, last, tz)}


def _appointments(tenant_id, p, scope):
    query = select(AgendaAppointment).where(AgendaAppointment.tenant_id == tenant_id,
                                            AgendaAppointment.start_at >= p.start, AgendaAppointment.start_at < p.end)
    if scope["branch_id"]:
        query = query.where(AgendaAppointment.branch_id == scope["branch_id"])
    if scope["professional_id"]:
        query = query.where(AgendaAppointment.professional_id == scope["professional_id"])
    return db.session.scalars(query.order_by(AgendaAppointment.start_at, AgendaAppointment.id)).all()


def _items(appointment_ids):
    if not appointment_ids:
        return {}
    rows = db.session.scalars(select(AgendaAppointmentItem).where(
        AgendaAppointmentItem.appointment_id.in_(appointment_ids))).all()
    return {i.appointment_id: i for i in rows}


def _payment_filters(query, scope):
    query = query.join(AgendaAppointment, AgendaAppointment.id == AgendaAppointmentPayment.appointment_id)
    if scope["branch_id"]:
        query = query.where(AgendaAppointment.branch_id == scope["branch_id"])
    if scope["professional_id"]:
        query = query.where(AgendaAppointment.professional_id == scope["professional_id"])
    return query


def _collected(tenant_id, p, scope):
    """Cobrado neto por moneda y por día local (criterio de caja)."""
    totals, by_day = {}, {}
    payments = db.session.execute(_payment_filters(select(
        AgendaAppointmentPayment.amount, AgendaAppointmentPayment.currency, AgendaAppointmentPayment.paid_at), scope)
        .where(AgendaAppointmentPayment.tenant_id == tenant_id, AgendaAppointmentPayment.status.in_(RECEIVED),
               AgendaAppointmentPayment.paid_at >= p.start, AgendaAppointmentPayment.paid_at < p.end)).all()
    refunds = db.session.execute(_payment_filters(select(
        AgendaPaymentRefund.amount, AgendaAppointmentPayment.currency, AgendaPaymentRefund.created_at)
        .join(AgendaAppointmentPayment, AgendaAppointmentPayment.id == AgendaPaymentRefund.payment_id), scope)
        .where(AgendaPaymentRefund.tenant_id == tenant_id, AgendaAppointmentPayment.status != "cancelled",
               AgendaPaymentRefund.created_at >= p.start, AgendaPaymentRefund.created_at < p.end)).all()
    for rows, sign in ((payments, 1), (refunds, -1)):
        for amount, currency, when in rows:
            value = Decimal(amount) * sign
            bucket = totals.setdefault(currency, {"received": ZERO, "refunded": ZERO})
            bucket["received" if sign > 0 else "refunded"] += abs(value)
            day = by_day.setdefault(p.local_date(when), {})
            day[currency] = day.get(currency, ZERO) + value
    return totals, by_day


def _clients(tenant_id, p, completed):
    """(nuevos, recurrentes) entre los clientes atendidos en el periodo: recurrente = con una cita atendida antes."""
    visitors = {a.client_id for a in completed if a.client_id}
    if not visitors:
        return 0, 0
    earlier = set(db.session.scalars(select(AgendaAppointment.client_id).where(
        AgendaAppointment.tenant_id == tenant_id, AgendaAppointment.status == "completed",
        AgendaAppointment.client_id.in_(visitors), AgendaAppointment.start_at < p.start).distinct()).all())
    return len(visitors - earlier), len(visitors & earlier)


def _overlap(a_start, a_end, b_start, b_end):
    return max((min(a_end, b_end) - max(a_start, b_start)).total_seconds() / 60, 0)


def _working_intervals(tenant_id, p, scope):
    """Horario efectivo (motor) de cada profesional activo en UTC y sus bloqueos de agenda: {pid: ([(ini, fin)], bloqueos)}.

    Lo usan la ocupación del tablero y el mapa de demanda (AGENDA-REPORTS-01); no lo dupliques.
    """
    query = select(AgendaProfessionalBranch.professional_id, AgendaProfessionalBranch.branch_id).join(
        AgendaProfessional, AgendaProfessional.id == AgendaProfessionalBranch.professional_id).join(
        Branch, Branch.id == AgendaProfessionalBranch.branch_id).where(
        AgendaProfessional.tenant_id == tenant_id, AgendaProfessional.status == "active", Branch.status == "active")
    if scope["branch_id"]:
        query = query.where(AgendaProfessionalBranch.branch_id == scope["branch_id"])
    if scope["professional_id"]:
        query = query.where(AgendaProfessionalBranch.professional_id == scope["professional_id"])
    out = []
    for professional_id, branch_id in db.session.execute(query).all():
        hours = pros.effective_hours(tenant_id, professional_id, branch_id, p.first.isoformat(), p.days)
        tz = zone(hours["timezone"])
        intervals = []
        for day in hours["days"]:
            local = _parse_date(day["date"], "from")
            for i in day["intervals"]:
                intervals.append((engine.local_to_utc(local, pros._minutes(i["opens_at"]), tz),
                                  engine.local_to_utc(local, pros._minutes(i["closes_at"]), tz)))
        if not intervals:
            continue
        blocks = db.session.execute(select(AgendaCalendarBlock.starts_at, AgendaCalendarBlock.ends_at).where(
            AgendaCalendarBlock.tenant_id == tenant_id, AgendaCalendarBlock.deleted_at.is_(None),
            AgendaCalendarBlock.professional_id == professional_id,
            AgendaCalendarBlock.starts_at < intervals[-1][1], AgendaCalendarBlock.ends_at > intervals[0][0])).all()
        out.append((professional_id, intervals, blocks))
    return out


def _working(tenant_id, p, scope):
    """Minutos de trabajo por profesional: horario efectivo (motor) − bloqueos de agenda del profesional."""
    minutes = Counter()
    for professional_id, intervals, blocks in _working_intervals(tenant_id, p, scope):
        for start, end in intervals:
            free = (end - start).total_seconds() / 60
            free -= sum(_overlap(start, end, b_start, b_end) for b_start, b_end in blocks)
            minutes[professional_id] += max(int(free), 0)
    return minutes


def _metrics(tenant_id, p, scope, *, detail=False):
    appointments = _appointments(tenant_id, p, scope)
    status = Counter(a.status for a in appointments)
    booked = [a for a in appointments if a.status not in NOT_BOOKED]
    completed = [a for a in appointments if a.status == "completed"]
    items = _items([a.id for a in completed] if not detail else [a.id for a in appointments])
    value = {}
    for a in completed:
        item = items.get(a.id)
        if item:
            bucket = value.setdefault(item.currency, [ZERO, 0])
            bucket[0] += Decimal(item.price)
            bucket[1] += 1
    collected, by_day = _collected(tenant_id, p, scope)
    new_clients, recurring = _clients(tenant_id, p, completed)
    working = _working(tenant_id, p, scope)
    booked_minutes = Counter()
    for a in booked:
        booked_minutes[a.professional_id] += int((a.end_at - a.start_at).total_seconds() // 60)
    available = sum(working.values())
    used = sum(booked_minutes.values())
    result = {
        "appointments": len(booked), "completed": status["completed"], "no_show": status["no_show"],
        "canceled": status["canceled"], "expired": status["expired"],
        "upcoming": sum(status[s] for s in UPCOMING),
        "online": sum(1 for a in booked if a.source == "portal"),
        "no_show_rate": _rate(status["no_show"], status["completed"] + status["no_show"]),
        "cancel_rate": _rate(status["canceled"], len(booked) + status["canceled"]),
        "new_clients": new_clients, "recurring_clients": recurring,
        "collected": {cur: {"received": _money(b["received"]), "refunded": _money(b["refunded"]),
                            "net": _money(b["received"] - b["refunded"])} for cur, b in sorted(collected.items())},
        "average_value": {cur: _money(total / count) for cur, (total, count) in sorted(value.items())},
        "occupancy": _rate(used, available), "booked_minutes": used, "available_minutes": available,
    }
    if detail:
        result.update(_appointments_list=appointments, _items=items, _by_day=by_day, _working=working,
                      _booked_minutes=booked_minutes)
    return result


def _compare(cur, prev, key):
    return {"value": cur[key], "previous": prev[key],
            "change_pct": _pct(cur[key], prev[key]) if cur[key] is not None and prev[key] is not None else None}


def _today(tenant_id, scope, now):
    tz = scope["tz"]
    p = Period(scope["today"], scope["today"], tz)
    appointments = _appointments(tenant_id, p, scope)
    status = Counter(a.status for a in appointments)
    upcoming = [a for a in appointments if a.status in UPCOMING and a.end_at > now][:8]
    items = _items([a.id for a in upcoming])
    names = _names(tenant_id, [a.professional_id for a in upcoming], [a.client_id for a in upcoming], [])
    pending_query = select(func.count(AgendaAppointment.id)).where(
        AgendaAppointment.tenant_id == tenant_id, AgendaAppointment.status == "pending_confirmation",
        AgendaAppointment.start_at >= now)
    review_query = _payment_filters(select(func.count(AgendaAppointmentPayment.id)), scope).where(
        AgendaAppointmentPayment.tenant_id == tenant_id, AgendaAppointmentPayment.status == "pending")
    if scope["branch_id"]:
        pending_query = pending_query.where(AgendaAppointment.branch_id == scope["branch_id"])
    if scope["professional_id"]:
        pending_query = pending_query.where(AgendaAppointment.professional_id == scope["professional_id"])
    return {
        "date": scope["today"].isoformat(),
        "appointments": sum(1 for a in appointments if a.status not in NOT_BOOKED),
        "by_status": dict(sorted((k, v) for k, v in status.items() if k not in NOT_BOOKED)),
        "pending_confirmation": db.session.scalar(pending_query) or 0,
        "payments_to_review": db.session.scalar(review_query) or 0,
        "next": [{"id": a.id, "start_at": _iso(a.start_at), "status": a.status,
                  "service_name": items[a.id].service_name if a.id in items else None,
                  "professional": names["professionals"].get(a.professional_id),
                  "client_name": names["clients"].get(a.client_id)} for a in upcoming],
    }


def _names(tenant_id, professional_ids, client_ids, branch_ids):
    out = {"professionals": {}, "clients": {}, "branches": {}}
    if professional_ids:
        out["professionals"] = dict(db.session.execute(select(AgendaProfessional.id, AgendaProfessional.display_name)
                                    .where(AgendaProfessional.tenant_id == tenant_id,
                                           AgendaProfessional.id.in_(set(professional_ids)))).all())
    ids = {c for c in client_ids if c}
    if ids:
        out["clients"] = {cid: " ".join(filter(None, [first, last])) for cid, first, last in db.session.execute(
            select(Client.id, Client.first_name, Client.last_name).where(
                Client.tenant_id == tenant_id, Client.id.in_(ids))).all()}
    if branch_ids:
        out["branches"] = dict(db.session.execute(select(Branch.id, Branch.name).where(
            Branch.tenant_id == tenant_id, Branch.id.in_(set(branch_ids)))).all())
    return out


def dashboard(tenant_id, args, *, now=None):
    now = _now(now)
    scope = _scope(tenant_id, args, now)
    p = scope["period"]
    cur = _metrics(tenant_id, p, scope, detail=True)
    prev = _metrics(tenant_id, p.previous(), scope)
    appointments, items = cur.pop("_appointments_list"), cur.pop("_items")
    by_day, working, booked_minutes = cur.pop("_by_day"), cur.pop("_working"), cur.pop("_booked_minutes")

    per_day = Counter(p.local_date(a.start_at) for a in appointments if a.status not in NOT_BOOKED)
    done_day = Counter(p.local_date(a.start_at) for a in appointments if a.status == "completed")
    series = []
    for i in range(p.days):
        day = p.first + timedelta(days=i)
        series.append({"date": day.isoformat(), "appointments": per_day.get(day, 0), "completed": done_day.get(day, 0),
                       "collected": {cur_: _money(v) for cur_, v in sorted(by_day.get(day, {}).items())}})

    services = {}
    for a in appointments:
        item = items.get(a.id)
        if not item or a.status in NOT_BOOKED:
            continue
        row = services.setdefault((item.service_id, item.service_name, item.currency),
                                  {"appointments": 0, "completed": 0, "value": ZERO})
        row["appointments"] += 1
        if a.status == "completed":
            row["completed"] += 1
            row["value"] += Decimal(item.price)
    top_services = sorted(({"service_id": sid, "name": name, "currency": currency, "appointments": r["appointments"],
                            "completed": r["completed"], "value": _money(r["value"])}
                           for (sid, name, currency), r in services.items()),
                          key=lambda r: (-r["completed"], -r["appointments"], r["name"]))[:TOP]

    pro_ids = set(working) | {a.professional_id for a in appointments}
    names = _names(tenant_id, list(pro_ids), [], [a.branch_id for a in appointments])
    pro_stats = {}
    for a in appointments:
        row = pro_stats.setdefault(a.professional_id, Counter())
        if a.status not in NOT_BOOKED:
            row["appointments"] += 1
        row[a.status] += 1
    professionals = sorted(({
        "professional_id": pid, "name": names["professionals"].get(pid),
        "appointments": pro_stats.get(pid, Counter())["appointments"],
        "completed": pro_stats.get(pid, Counter())["completed"], "no_show": pro_stats.get(pid, Counter())["no_show"],
        "canceled": pro_stats.get(pid, Counter())["canceled"],
        "occupancy": _rate(booked_minutes.get(pid, 0), working.get(pid, 0)),
    } for pid in pro_ids), key=lambda r: (-r["appointments"], r["name"] or ""))

    sources = Counter(a.source for a in appointments if a.status not in NOT_BOOKED)
    branches = Counter(a.branch_id for a in appointments if a.status not in NOT_BOOKED)
    return {
        "from": p.first.isoformat(), "to": p.last.isoformat(), "timezone": scope["tz_name"],
        "previous": {"from": p.previous().first.isoformat(), "to": p.previous().last.isoformat()},
        "branch_id": scope["branch_id"], "professional_id": scope["professional_id"], "generated_at": _iso(now),
        "kpis": {key: _compare(cur, prev, key) for key in (
            "appointments", "completed", "no_show", "canceled", "online", "no_show_rate", "cancel_rate",
            "new_clients", "recurring_clients", "occupancy")},
        "collected": {"current": cur["collected"], "previous": prev["collected"]},
        "average_value": {"current": cur["average_value"], "previous": prev["average_value"]},
        "occupancy_minutes": {"booked": cur["booked_minutes"], "available": cur["available_minutes"]},
        "status_counts": {"upcoming": cur["upcoming"], "completed": cur["completed"], "no_show": cur["no_show"],
                          "canceled": cur["canceled"], "expired": cur["expired"]},
        "series": series,
        "top_services": top_services,
        "professionals": professionals,
        "sources": {s: sources.get(s, 0) for s in SOURCES},
        "branches": sorted(({"branch_id": bid, "name": names["branches"].get(bid), "appointments": n}
                            for bid, n in branches.items()), key=lambda r: (-r["appointments"], r["name"] or "")),
        "today": _today(tenant_id, scope, now),
    }


# --------------------------------------------------------------------------------------------------------------
# Exportaciones (CSV)
# --------------------------------------------------------------------------------------------------------------
STATUS_LABELS = {
    "pending_confirmation": "Por confirmar", "pending_payment": "Esperando anticipo", "confirmed": "Confirmada",
    "checked_in": "Llegó", "in_progress": "En atención", "completed": "Atendida", "canceled": "Cancelada",
    "no_show": "No asistió", "expired": "Apartado vencido",
}
SOURCE_LABELS = {"panel": "Panel", "portal": "En línea", "walk_in": "Sin cita"}
METHOD_LABELS = {"cash": "Efectivo", "card": "Tarjeta (terminal)", "transfer": "Transferencia", "other": "Otro",
                 "mercadopago": "Mercado Pago"}
PAYMENT_STATUS_LABELS = {"confirmed": "Recibido", "refunded": "Reembolsado", "pending": "Por revisar",
                         "cancelled": "Anulado"}

APPOINTMENT_COLUMNS = [
    ("date", "Fecha"), ("time", "Hora"), ("branch", "Sucursal"), ("professional", "Profesional"),
    ("service", "Servicio"), ("client", "Cliente"), ("status", "Estado"), ("source", "Origen"),
    ("price", "Precio"), ("currency", "Moneda"), ("paid", "Cobrado neto"), ("id", "ID cita"),
]
PAYMENT_COLUMNS = [
    ("date", "Fecha de pago"), ("time", "Hora"), ("kind", "Tipo"), ("method", "Forma de pago"),
    ("status", "Estado"), ("amount", "Importe"), ("refunded", "Reembolsado"), ("net", "Neto"),
    ("currency", "Moneda"), ("reference", "Referencia"), ("service", "Servicio"), ("client", "Cliente"),
    ("branch", "Sucursal"), ("appointment_id", "ID cita"), ("id", "ID cobro"),
]


def _local_parts(value, tz):
    local = value.replace(tzinfo=UTC).astimezone(tz)
    return local.date().isoformat(), local.strftime("%H:%M")


def appointments_export(tenant_id, args, *, now=None):
    scope = _scope(tenant_id, args, _now(now))
    status = args.get("status") or None
    if status is not None and status not in STATUS_LABELS:
        raise CatalogError("invalid_status", field="status")
    rows = _appointments(tenant_id, scope["period"], scope)
    if status:
        rows = [a for a in rows if a.status == status]
    if len(rows) > EXPORT_LIMIT:
        raise CatalogError("export_too_large", max_rows=EXPORT_LIMIT)
    items = _items([a.id for a in rows])
    names = _names(tenant_id, [a.professional_id for a in rows], [a.client_id for a in rows],
                   [a.branch_id for a in rows])
    paid = {}
    if rows:
        for appointment_id, amount, refunded in db.session.execute(select(
                AgendaAppointmentPayment.appointment_id, AgendaAppointmentPayment.amount,
                AgendaAppointmentPayment.refunded_amount).where(
                AgendaAppointmentPayment.tenant_id == tenant_id, AgendaAppointmentPayment.status.in_(RECEIVED),
                AgendaAppointmentPayment.appointment_id.in_([a.id for a in rows]))).all():
            paid[appointment_id] = paid.get(appointment_id, ZERO) + Decimal(amount) - Decimal(refunded or 0)
    out = []
    for a in rows:
        item = items.get(a.id)
        day, time = _local_parts(a.start_at, scope["tz"])
        out.append({"date": day, "time": time, "branch": names["branches"].get(a.branch_id),
                    "professional": names["professionals"].get(a.professional_id),
                    "service": item.service_name + (f" · {item.variant_name}" if item.variant_name else "") if item
                    else None, "client": names["clients"].get(a.client_id),
                    "status": STATUS_LABELS.get(a.status, a.status), "source": SOURCE_LABELS.get(a.source, a.source),
                    "price": _money(item.price) if item else None, "currency": item.currency if item else None,
                    "paid": _money(paid.get(a.id, ZERO)), "id": a.id})
    p = scope["period"]
    return out, f"citas_{p.first.isoformat()}_{p.last.isoformat()}.csv"


def payments_export(tenant_id, args, *, now=None):
    scope = _scope(tenant_id, args, _now(now))
    p = scope["period"]
    rows = db.session.execute(_payment_filters(select(AgendaAppointmentPayment, AgendaAppointment), scope).where(
        AgendaAppointmentPayment.tenant_id == tenant_id, AgendaAppointmentPayment.paid_at >= p.start,
        AgendaAppointmentPayment.paid_at < p.end).order_by(AgendaAppointmentPayment.paid_at,
                                                           AgendaAppointmentPayment.id)).all()
    if len(rows) > EXPORT_LIMIT:
        raise CatalogError("export_too_large", max_rows=EXPORT_LIMIT)
    items = _items([a.id for _, a in rows])
    names = _names(tenant_id, [], [a.client_id for _, a in rows], [a.branch_id for _, a in rows])
    out = []
    for pay, a in rows:
        day, time = _local_parts(pay.paid_at, scope["tz"])
        item = items.get(a.id)
        refunded = Decimal(pay.refunded_amount or 0)
        out.append({"date": day, "time": time, "kind": "Anticipo" if pay.kind == "deposit" else "Pago",
                    "method": METHOD_LABELS.get(pay.method, pay.method),
                    "status": PAYMENT_STATUS_LABELS.get(pay.status, pay.status), "amount": _money(pay.amount),
                    "refunded": _money(refunded),
                    "net": _money(Decimal(pay.amount) - refunded) if pay.status in RECEIVED else _money(0),
                    "currency": pay.currency, "reference": pay.reference or pay.provider_payment_id,
                    "service": item.service_name if item else None, "client": names["clients"].get(a.client_id),
                    "branch": names["branches"].get(a.branch_id), "appointment_id": a.id, "id": pay.id})
    return out, f"cobros_citas_{p.first.isoformat()}_{p.last.isoformat()}.csv"
