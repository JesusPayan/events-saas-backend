"""AGENDA-REPORTS-01: reportes avanzados de EasiAcc Agenda (asistencia, clientes, demanda e ingresos).

Todo se deriva de citas, partidas congeladas, cobros y comisiones; nada se guarda. Periodo, filtros (``from``, ``to``,
``branch_id``, ``professional_id``), zona horaria y definiciones base son los del tablero
(``agenda_dashboard_service``, ver ``docs/agenda/AGENDA-DASH-01.md``); este módulo no los vuelve a calcular.
Definiciones propias en ``docs/agenda/AGENDA-REPORTS-01.md``.
"""
from collections import Counter
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment, AgendaAppointmentItem
from app.models.agenda_catalog import AgendaService
from app.models.agenda_commissions import AgendaCommission
from app.models.agenda_payments import AgendaAppointmentPayment, AgendaPaymentRefund
from app.models.crm import Client
from app.services import agenda_dashboard_service as dash
from app.services.agenda_catalog_service import CatalogError

UTC = dash.UTC
ZERO = dash.ZERO
NOT_BOOKED = dash.NOT_BOOKED
GROUPS = ("professional", "service", "branch")
REVENUE_GROUPS = ("professional", "service")
RETENTION_WINDOWS = (30, 60, 90)
INACTIVE_DEFAULT, INACTIVE_MIN, INACTIVE_MAX = 60, 30, 365
LOST_LIMIT = 200
WEEKDAYS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")


def _base(tenant_id, args, now):
    now = dash._now(now)
    scope = dash._scope(tenant_id, args, now)
    p = scope["period"]
    return now, scope, p, {
        "from": p.first.isoformat(), "to": p.last.isoformat(), "timezone": scope["tz_name"],
        "branch_id": scope["branch_id"], "professional_id": scope["professional_id"], "generated_at": dash._iso(now),
    }


def _group_by(args, allowed):
    value = args.get("group_by") or allowed[0]
    if value not in allowed:
        raise CatalogError("invalid_group_by", field="group_by", allowed=list(allowed))
    return value


def _points(cur, prev):
    """Cambio en puntos porcentuales entre dos tasas (``None`` si falta alguna)."""
    return round(cur - prev, 1) if cur is not None and prev is not None else None


def _key(group, a, items):
    if group == "professional":
        return a.professional_id
    if group == "branch":
        return a.branch_id
    item = items.get(a.id)
    return item.service_id if item else None


def _labels(tenant_id, group, keys, items):
    if group == "service":
        return {i.service_id: i.service_name for i in items.values()}
    names = dash._names(tenant_id, list(keys) if group == "professional" else [], [],
                        list(keys) if group == "branch" else [])
    return names["professionals" if group == "professional" else "branches"]


# ------------------------------------------------------------------------------------------------ Asistencia

def _attendance_counts(appointments, group, items):
    rows = {}
    for a in appointments:
        key = _key(group, a, items)
        c = rows.setdefault(key, Counter())
        if a.status not in NOT_BOOKED:
            c["booked"] += 1
        c[a.status] += 1
    return rows


def _attendance_row(c, prev):
    no_show_rate = dash._rate(c["no_show"], c["completed"] + c["no_show"])
    cancel_rate = dash._rate(c["canceled"], c["booked"] + c["canceled"])
    prev_no_show = dash._rate(prev["no_show"], prev["completed"] + prev["no_show"])
    prev_cancel = dash._rate(prev["canceled"], prev["booked"] + prev["canceled"])
    return {"booked": c["booked"], "completed": c["completed"], "no_show": c["no_show"], "canceled": c["canceled"],
            "no_show_rate": no_show_rate, "cancel_rate": cancel_rate,
            "previous": {"no_show_rate": prev_no_show, "cancel_rate": prev_cancel},
            "no_show_change_pts": _points(no_show_rate, prev_no_show),
            "cancel_change_pts": _points(cancel_rate, prev_cancel)}


def attendance(tenant_id, args, *, now=None):
    """Inasistencias y cancelaciones por profesional, servicio o sucursal, contra el periodo anterior."""
    now, scope, p, head = _base(tenant_id, args, now)
    group = _group_by(args, GROUPS)
    cur_appts = dash._appointments(tenant_id, p, scope)
    prev_appts = dash._appointments(tenant_id, p.previous(), scope)
    items = dash._items([a.id for a in cur_appts + prev_appts]) if group == "service" else {}
    cur = _attendance_counts(cur_appts, group, items)
    prev = _attendance_counts(prev_appts, group, items)
    labels = _labels(tenant_id, group, set(cur) | set(prev), items)
    rows = [dict(id=key, name=labels.get(key), **_attendance_row(c, prev.get(key, Counter())))
            for key, c in cur.items() if key is not None]
    rows.sort(key=lambda r: (-r["booked"], -r["canceled"], r["name"] or ""))
    total = _attendance_row(sum(cur.values(), Counter()), sum(prev.values(), Counter()))
    return dict(head, group_by=group, previous_period={"from": p.previous().first.isoformat(),
                                                        "to": p.previous().last.isoformat()},
                rows=rows, total=total)


# ------------------------------------------------------------------------------------------------ Clientes

def _visits_query(tenant_id, scope):
    query = select(AgendaAppointment.client_id, AgendaAppointment.start_at).where(
        AgendaAppointment.tenant_id == tenant_id, AgendaAppointment.status == "completed",
        AgendaAppointment.client_id.is_not(None))
    if scope["branch_id"]:
        query = query.where(AgendaAppointment.branch_id == scope["branch_id"])
    if scope["professional_id"]:
        query = query.where(AgendaAppointment.professional_id == scope["professional_id"])
    return query


def _inactive_days(args):
    raw = args.get("inactive_days")
    if raw in (None, ""):
        return INACTIVE_DEFAULT
    try:
        days = int(raw)
    except (TypeError, ValueError):
        raise CatalogError("invalid_number", field="inactive_days") from None
    if not INACTIVE_MIN <= days <= INACTIVE_MAX:
        raise CatalogError("invalid_number", field="inactive_days", min=INACTIVE_MIN, max=INACTIVE_MAX)
    return days


def _lost_clients(tenant_id, scope, now, inactive_days):
    """Clientes activos sin cita atendida en ``inactive_days`` días y sin cita próxima (independiente del periodo)."""
    cutoff = now - timedelta(days=inactive_days)
    visits = _visits_query(tenant_id, scope).subquery()
    last = select(visits.c.client_id, func.max(visits.c.start_at).label("last"),
                  func.count().label("visits")).group_by(visits.c.client_id).subquery()
    upcoming = select(AgendaAppointment.client_id).where(
        AgendaAppointment.tenant_id == tenant_id, AgendaAppointment.status.in_(dash.UPCOMING),
        AgendaAppointment.start_at >= now, AgendaAppointment.client_id.is_not(None))
    rows = db.session.execute(
        select(Client.id, Client.first_name, Client.last_name, last.c.last, last.c.visits)
        .join(last, last.c.client_id == Client.id)
        .where(Client.tenant_id == tenant_id, Client.status == "active", last.c.last < cutoff,
               Client.id.not_in(upcoming))
        .order_by(last.c.last.desc(), Client.id).limit(LOST_LIMIT + 1)).all()
    tz = scope["tz"]
    out = [{"client_id": cid, "name": " ".join(filter(None, [first, last_name])),
            "last_visit": when.replace(tzinfo=UTC).astimezone(tz).date().isoformat(),
            "days_since": (now - when).days, "visits": visits_count}
           for cid, first, last_name, when, visits_count in rows[:LOST_LIMIT]]
    return out, len(rows) > LOST_LIMIT


def clients(tenant_id, args, *, now=None):
    """Nuevos contra recurrentes, visitas por cliente, retención a 30/60/90 días y clientes que dejaron de venir."""
    now, scope, p, head = _base(tenant_id, args, now)
    inactive_days = _inactive_days(args)
    in_period = db.session.execute(_visits_query(tenant_id, scope).where(
        AgendaAppointment.start_at >= p.start, AgendaAppointment.start_at < p.end)).all()
    visitors = {cid for cid, _ in in_period}
    earlier = set()
    if visitors:
        earlier = set(db.session.scalars(_visits_query(tenant_id, scope).with_only_columns(
            AgendaAppointment.client_id).where(AgendaAppointment.client_id.in_(visitors),
                                               AgendaAppointment.start_at < p.start).distinct()).all())
    first_visit = {}
    for cid, when in in_period:
        if cid not in first_visit or when < first_visit[cid]:
            first_visit[cid] = when
    later = {}
    if first_visit:
        for cid, when in db.session.execute(_visits_query(tenant_id, scope).where(
                AgendaAppointment.client_id.in_(first_visit), AgendaAppointment.start_at >= p.start)).all():
            later.setdefault(cid, []).append(when)
    retention = []
    for window in RETENTION_WINDOWS:
        eligible = returned = 0
        for cid, base in first_visit.items():
            if base + timedelta(days=window) > now:
                continue  # aún no pasa la ventana completa
            eligible += 1
            if any(base < w <= base + timedelta(days=window) for w in later.get(cid, [])):
                returned += 1
        retention.append({"days": window, "eligible": eligible, "returned": returned,
                          "rate": dash._rate(returned, eligible)})
    lost, more = _lost_clients(tenant_id, scope, now, inactive_days)
    return dict(head, attended=len(visitors), new=len(visitors - earlier), recurring=len(visitors & earlier),
                visits=len(in_period),
                visits_per_client=round(len(in_period) / len(visitors), 2) if visitors else None,
                retention=retention, inactive_days=inactive_days, lost=lost, lost_more=more)


# ------------------------------------------------------------------------------------------------ Demanda

def _spread(start, end, tz, minutes):
    """Reparte los minutos de [start, end) (UTC) en celdas (día de la semana, hora) de la zona ``tz``."""
    cursor = start
    while cursor < end:
        local = cursor.replace(tzinfo=UTC).astimezone(tz)
        next_hour = (local.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)).astimezone(UTC)
        stop = min(end, next_hour.replace(tzinfo=None))
        minutes[(local.weekday(), local.hour)] += (stop - cursor).total_seconds() / 60
        cursor = stop


def _subtract(start, end, blocks):
    pieces = [(start, end)]
    for b_start, b_end in sorted(blocks):
        nxt = []
        for s, e in pieces:
            if b_end <= s or b_start >= e:
                nxt.append((s, e))
                continue
            if s < b_start:
                nxt.append((s, b_start))
            if b_end < e:
                nxt.append((b_end, e))
        pieces = nxt
    return pieces


def demand(tenant_id, args, *, now=None):
    """Mapa de calor por día de la semana y hora local: citas agendadas, minutos reservados, disponibles y ocupación."""
    now, scope, p, head = _base(tenant_id, args, now)
    tz = scope["tz"]
    appointments = [a for a in dash._appointments(tenant_id, p, scope) if a.status not in NOT_BOOKED]
    count, booked, available = Counter(), Counter(), Counter()
    for a in appointments:
        local = a.start_at.replace(tzinfo=UTC).astimezone(tz)
        count[(local.weekday(), local.hour)] += 1
        _spread(a.start_at, a.end_at, tz, booked)
    for _pid, intervals, blocks in dash._working_intervals(tenant_id, p, scope):
        for start, end in intervals:
            for s, e in _subtract(start, end, blocks):
                _spread(s, e, tz, available)
    keys = set(count) | set(booked) | set(available)
    cells = [{"weekday": wd, "hour": hour, "appointments": count[(wd, hour)],
              "booked_minutes": int(round(booked[(wd, hour)])), "available_minutes": int(round(available[(wd, hour)])),
              "occupancy": dash._rate(booked[(wd, hour)], available[(wd, hour)])}
             for wd, hour in sorted(keys)]
    weekday_days = Counter((p.first + timedelta(days=i)).weekday() for i in range(p.days))

    def total(pred):
        sel = [c for c in cells if pred(c)]
        b, av = sum(c["booked_minutes"] for c in sel), sum(c["available_minutes"] for c in sel)
        return {"appointments": sum(c["appointments"] for c in sel), "booked_minutes": b, "available_minutes": av,
                "occupancy": dash._rate(b, av)}

    by_weekday = [dict(weekday=wd, days_in_period=weekday_days.get(wd, 0), **total(lambda c, wd=wd: c["weekday"] == wd))
                  for wd in range(7)]
    hours = sorted({c["hour"] for c in cells})
    by_hour = [dict(hour=h, **total(lambda c, h=h: c["hour"] == h)) for h in hours]
    peaks = sorted((c for c in cells if c["appointments"]), key=lambda c: (-c["appointments"], c["weekday"],
                                                                            c["hour"]))[:5]
    return dict(head, cells=cells, by_weekday=by_weekday, by_hour=by_hour, peaks=peaks,
                hours={"min": hours[0], "max": hours[-1]} if hours else None)


# ------------------------------------------------------------------------------------------------ Ingresos

def _revenue_key(group, professional_id, service_id):
    return professional_id if group == "professional" else service_id


def revenue(tenant_id, args, *, now=None):
    """Por profesional o servicio y moneda: atendidas, valor atendido, ticket promedio, cobrado neto y comisiones."""
    now, scope, p, head = _base(tenant_id, args, now)
    group = _group_by(args, REVENUE_GROUPS)
    rows = {}

    def row(key, currency):
        return rows.setdefault((key, currency), {"completed": 0, "value": ZERO, "received": ZERO, "refunded": ZERO,
                                                 "commissions": ZERO})

    completed = [a for a in dash._appointments(tenant_id, p, scope) if a.status == "completed"]
    items = dash._items([a.id for a in completed])
    names = {}
    for a in completed:
        item = items.get(a.id)
        if not item:
            continue
        r = row(_revenue_key(group, a.professional_id, item.service_id), item.currency)
        r["completed"] += 1
        r["value"] += Decimal(item.price)
        names.setdefault(item.service_id, item.service_name)

    pay = dash._payment_filters(select(
        AgendaAppointmentPayment.amount, AgendaAppointmentPayment.currency, AgendaAppointment.professional_id,
        AgendaAppointment.service_id), scope).where(
        AgendaAppointmentPayment.tenant_id == tenant_id, AgendaAppointmentPayment.status.in_(dash.RECEIVED),
        AgendaAppointmentPayment.paid_at >= p.start, AgendaAppointmentPayment.paid_at < p.end)
    for amount, currency, pid, sid in db.session.execute(pay).all():
        row(_revenue_key(group, pid, sid), currency)["received"] += Decimal(amount)
    refunds = dash._payment_filters(select(
        AgendaPaymentRefund.amount, AgendaAppointmentPayment.currency, AgendaAppointment.professional_id,
        AgendaAppointment.service_id).join(AgendaAppointmentPayment,
                                           AgendaAppointmentPayment.id == AgendaPaymentRefund.payment_id), scope).where(
        AgendaPaymentRefund.tenant_id == tenant_id, AgendaAppointmentPayment.status != "cancelled",
        AgendaPaymentRefund.created_at >= p.start, AgendaPaymentRefund.created_at < p.end)
    for amount, currency, pid, sid in db.session.execute(refunds).all():
        row(_revenue_key(group, pid, sid), currency)["refunded"] += Decimal(amount)

    com = select(AgendaCommission.amount, AgendaCommission.currency, AgendaCommission.professional_id,
                 AgendaAppointmentItem.service_id).join(
        AgendaAppointmentItem, AgendaAppointmentItem.id == AgendaCommission.appointment_item_id).join(
        AgendaAppointment, AgendaAppointment.id == AgendaCommission.appointment_id).where(
        AgendaCommission.tenant_id == tenant_id, AgendaCommission.service_date >= p.first,
        AgendaCommission.service_date <= p.last)
    if scope["branch_id"]:
        com = com.where(AgendaAppointment.branch_id == scope["branch_id"])
    if scope["professional_id"]:
        com = com.where(AgendaCommission.professional_id == scope["professional_id"])
    for amount, currency, pid, sid in db.session.execute(com).all():
        row(_revenue_key(group, pid, sid), currency)["commissions"] += Decimal(amount)

    keys = {k for k, _ in rows}
    if group == "professional":
        labels = dash._names(tenant_id, list(keys), [], [])["professionals"]
    else:
        labels = dict(names)
        missing = [k for k in keys if k not in labels]
        if missing:
            labels.update(dict(db.session.execute(select(AgendaService.id, AgendaService.name).where(
                AgendaService.tenant_id == tenant_id, AgendaService.id.in_(missing))).all()))
    totals = {}
    for (_, currency), r in rows.items():
        t = totals.setdefault(currency, {"completed": 0, "value": ZERO, "received": ZERO, "refunded": ZERO,
                                         "commissions": ZERO})
        for field in t:
            t[field] += r[field]

    def present(r, currency):
        total_value = totals[currency]["value"]
        return {"currency": currency, "completed": r["completed"], "attended_value": dash._money(r["value"]),
                "average_ticket": dash._money(r["value"] / r["completed"]) if r["completed"] else None,
                "collected_net": dash._money(r["received"] - r["refunded"]),
                "commissions": dash._money(r["commissions"]),
                "share_pct": dash._rate(float(r["value"]), float(total_value)) if total_value else None}

    out = [dict(id=key, name=labels.get(key), **present(r, currency)) for (key, currency), r in rows.items()]
    out.sort(key=lambda r: (r["currency"], -Decimal(r["attended_value"]), r["name"] or ""))
    return dict(head, group_by=group, rows=out,
                totals={cur: {k: v for k, v in present(t, cur).items() if k not in ("currency", "share_pct")}
                        for cur, t in sorted(totals.items())})


# ------------------------------------------------------------------------------------------------ Exportaciones

EXPORTS = {
    "attendance": {
        "columns": [("name", "Nombre"), ("booked", "Agendadas"), ("completed", "Atendidas"),
                    ("no_show", "No asistió"), ("canceled", "Canceladas"), ("no_show_rate", "Inasistencia %"),
                    ("prev_no_show_rate", "Inasistencia % anterior"), ("cancel_rate", "Cancelación %"),
                    ("prev_cancel_rate", "Cancelación % anterior")],
        "numbers": ("no_show_rate", "prev_no_show_rate", "cancel_rate", "prev_cancel_rate"),
        "sheet": "Asistencia", "file": "asistencia",
    },
    "clients": {
        "columns": [("name", "Cliente"), ("last_visit", "Última visita"), ("days_since", "Días sin venir"),
                    ("visits", "Visitas atendidas"), ("client_id", "ID cliente")],
        "numbers": (), "sheet": "Clientes sin volver", "file": "clientes_sin_volver",
    },
    "demand": {
        "columns": [("weekday", "Día"), ("hour", "Hora"), ("appointments", "Citas agendadas"),
                    ("booked_minutes", "Minutos reservados"), ("available_minutes", "Minutos disponibles"),
                    ("occupancy", "Ocupación %")],
        "numbers": ("occupancy",), "sheet": "Demanda", "file": "demanda",
    },
    "revenue": {
        "columns": [("name", "Nombre"), ("currency", "Moneda"), ("completed", "Atendidas"),
                    ("attended_value", "Valor atendido"), ("average_ticket", "Ticket promedio"),
                    ("collected_net", "Cobrado neto"), ("commissions", "Comisiones"), ("share_pct", "% del valor")],
        "numbers": ("attended_value", "average_ticket", "collected_net", "commissions", "share_pct"),
        "sheet": "Ingresos", "file": "ingresos",
    },
}
REPORTS = {"attendance": attendance, "clients": clients, "demand": demand, "revenue": revenue}


def export(kind, tenant_id, args, *, now=None):
    """Filas, columnas y nombre de archivo (sin extensión) de la tabla principal de cada reporte."""
    data = REPORTS[kind](tenant_id, args, now=now)
    if kind == "attendance":
        rows = [dict(r, prev_no_show_rate=r["previous"]["no_show_rate"],
                     prev_cancel_rate=r["previous"]["cancel_rate"]) for r in data["rows"]]
        name = f"{EXPORTS[kind]['file']}_{data['group_by']}"
    elif kind == "clients":
        rows, name = data["lost"], f"{EXPORTS[kind]['file']}_{data['inactive_days']}d"
    elif kind == "demand":
        rows = [dict(c, weekday=WEEKDAYS[c["weekday"]], hour=f"{c['hour']:02d}:00") for c in data["cells"]]
        name = EXPORTS[kind]["file"]
    else:
        rows, name = data["rows"], f"{EXPORTS[kind]['file']}_{data['group_by']}"
    if kind != "clients":
        name = f"{name}_{data['from']}_{data['to']}"
    return rows, EXPORTS[kind], name
