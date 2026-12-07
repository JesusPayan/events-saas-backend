"""AGENDA-DASH-01: tablero, exportaciones CSV e integración de los cobros de citas con Finanzas.

SQLite en memoria (fixtures existentes). Las citas se crean por la API y su estado o fecha se ajusta en la base para
armar escenarios exactos.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment
from app.models.crm import Client
from tests.test_agenda_booking01_availability import (  # noqa: F401  (fixtures y ayudas)
    agenda, call, client, pro, tenants, world,
)
from tests.test_agenda_booking02_appointments import AP
from tests.test_agenda_core02_branches import drop_permission
from tests.test_agenda_public01 import DAY, at

DASH = "/api/v1/agenda/dashboard"
CSV_APPTS = "/api/v1/agenda/reports/appointments.csv"
CSV_PAYS = "/api/v1/agenda/reports/payments.csv"
FIN = "/api/v1/finance/movements"


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def book(t, w, hhmm, day=DAY, first_name="Ana", phone="6691112233"):
    return call(t, "post", AP, {"branch_id": w["branch"], "service_id": w["service"], "start_at": at(hhmm, day),
                                "client": {"first_name": first_name, "phone": phone}}, 201)["id"]


def update(t, appointment_id, **fields):
    with t["client"].application.app_context():
        a = db.session.get(AgendaAppointment, appointment_id)
        for k, v in fields.items():
            setattr(a, k, v)
        db.session.commit()


def get(t, appointment_id):
    with t["client"].application.app_context():
        a = db.session.get(AgendaAppointment, appointment_id)
        db.session.expunge(a)
        return a


def dash(t, status=200, **params):
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return call(t, "get", f"{DASH}?{query}", status=status)


def day_scenario(t):
    """En DAY: atendida, no asistió, cancelada, confirmada (en línea) y por confirmar. Un día antes: atendida."""
    w = world(t)
    ids = {name: book(t, w, hhmm) for name, hhmm in
           (("done", "10:00"), ("noshow", "11:00"), ("cancel", "12:00"), ("online", "13:00"), ("pending", "16:00"))}
    update(t, ids["done"], status="completed")
    update(t, ids["noshow"], status="no_show")
    update(t, ids["cancel"], status="canceled")
    update(t, ids["online"], status="confirmed", source="portal")
    update(t, ids["pending"], status="pending_confirmation")
    before = book(t, w, "18:00")
    a = get(t, before)
    update(t, before, status="completed", start_at=a.start_at - timedelta(days=1),
           end_at=a.end_at - timedelta(days=1), occupied_from=a.occupied_from - timedelta(days=1),
           occupied_until=a.occupied_until - timedelta(days=1), client_id=get(t, ids["done"]).client_id)
    return w, ids, before


# ------------------------------------------------------------------------------------------------ indicadores

def test_dashboard_kpis_and_previous_period(agenda):
    w, ids, _ = day_scenario(agenda)
    d = dash(agenda, **{"from": DAY.isoformat(), "to": DAY.isoformat()})
    prev_day = (DAY - timedelta(days=1)).isoformat()
    assert d["previous"] == {"from": prev_day, "to": prev_day} and d["timezone"] == "America/Mazatlan"
    k = d["kpis"]
    assert k["appointments"] == {"value": 4, "previous": 1, "change_pct": 300.0}
    assert k["completed"]["value"] == 1 and k["completed"]["previous"] == 1 and k["completed"]["change_pct"] == 0.0
    assert k["no_show"]["value"] == 1 and k["canceled"]["value"] == 1 and k["online"]["value"] == 1
    assert k["no_show_rate"]["value"] == 50.0 and k["no_show_rate"]["previous"] == 0.0
    assert k["cancel_rate"]["value"] == 20.0
    # Ana ya había sido atendida el día anterior: recurrente, no nueva.
    assert k["new_clients"]["value"] == 0 and k["recurring_clients"]["value"] == 1
    assert k["new_clients"]["previous"] == 1
    assert d["average_value"]["current"] == {"MXN": "200.00"}
    assert d["status_counts"] == {"upcoming": 2, "completed": 1, "no_show": 1, "canceled": 1, "expired": 0}
    assert d["sources"] == {"panel": 3, "portal": 1, "walk_in": 0}
    assert d["series"] == [{"date": DAY.isoformat(), "appointments": 4, "completed": 1, "collected": {}}]
    assert d["top_services"][0]["appointments"] == 4 and d["top_services"][0]["completed"] == 1
    assert d["top_services"][0]["value"] == "200.00"
    [p] = d["professionals"]
    assert p["professional_id"] == w["pro"] and p["appointments"] == 4 and p["no_show"] == 1 and p["canceled"] == 1
    assert d["branches"][0]["branch_id"] == w["branch"] and d["branches"][0]["appointments"] == 4


def test_occupancy_uses_working_hours_minus_blocks(agenda):
    w, _, _ = day_scenario(agenda)
    d = dash(agenda, **{"from": DAY.isoformat(), "to": DAY.isoformat()})
    # Profesional 10–19 ∩ sucursal 9–14 y 16–20 = 420 min; 4 citas agendadas de 30 min = 120 min.
    assert d["occupancy_minutes"] == {"booked": 120, "available": 420}
    assert d["kpis"]["occupancy"]["value"] == round(120 / 420 * 100, 1)
    call(agenda, "post", "/api/v1/agenda/blocks", {"branch_id": w["branch"], "professional_id": w["pro"],
                                                   "starts_at": at("17:00"), "ends_at": at("18:00"),
                                                   "reason": "Comida"}, 201)
    d = dash(agenda, **{"from": DAY.isoformat(), "to": DAY.isoformat()})
    assert d["occupancy_minutes"] == {"booked": 120, "available": 360}
    assert d["professionals"][0]["occupancy"] == round(120 / 360 * 100, 1)


def test_filters_by_professional_and_branch(agenda):
    w, _, _ = day_scenario(agenda)
    other = pro(agenda, w["branch"], w["service"], "Luis")
    d = dash(agenda, **{"from": DAY.isoformat(), "to": DAY.isoformat(), "professional_id": other})
    assert d["kpis"]["appointments"]["value"] == 0 and d["occupancy_minutes"]["available"] == 420
    d = dash(agenda, **{"from": DAY.isoformat(), "to": DAY.isoformat(), "branch_id": w["branch"]})
    assert d["kpis"]["appointments"]["value"] == 4 and d["occupancy_minutes"]["available"] == 840
    assert {p["name"] for p in d["professionals"]} == {"Ana", "Luis"}


def test_collected_net_counts_refunds_by_date_and_ignores_voided(agenda):
    w = world(agenda)
    aid = book(agenda, w, "10:00")
    first = call(agenda, "post", f"{AP}/{aid}/payments", {"amount": "120", "method": "cash"}, 201)
    voided = call(agenda, "post", f"{AP}/{aid}/payments", {"amount": "30", "method": "transfer"}, 201)
    call(agenda, "post", f"{AP}/{aid}/payments/{voided['id']}/cancel", {"reason": "Error de captura"})
    call(agenda, "post", f"{AP}/{aid}/payments/{first['id']}/refund", {"amount": "20", "reason": "Ajuste"})
    today = datetime.now(timezone.utc).astimezone().date()
    d = dash(agenda, **{"from": (today - timedelta(days=1)).isoformat(), "to": (today + timedelta(days=1)).isoformat()})
    assert d["collected"]["current"] == {"MXN": {"received": "120.00", "refunded": "20.00", "net": "100.00"}}
    assert sum(float(s["collected"].get("MXN", 0)) for s in d["series"]) == 100.0


def test_today_block(agenda):
    w, ids, _ = day_scenario(agenda)
    # Una cita que empezó hace 10 minutos (o a medianoche local) y sigue en curso: siempre es «hoy».
    from zoneinfo import ZoneInfo
    now = utcnow()
    local = datetime.now(ZoneInfo("America/Mazatlan"))
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).replace(tzinfo=None)
    start = max(now - timedelta(minutes=10), midnight)
    update(agenda, ids["online"], start_at=start, end_at=now + timedelta(minutes=20), occupied_from=start,
           occupied_until=now + timedelta(minutes=30))
    d = dash(agenda)
    assert d["today"]["appointments"] >= 1
    assert d["today"]["next"][0]["id"] == ids["online"] and d["today"]["next"][0]["client_name"] == "Ana"
    assert d["today"]["next"][0]["professional"] == "Ana" and d["today"]["next"][0]["service_name"]
    assert d["today"]["pending_confirmation"] == 1
    # Rango por defecto: 30 días que terminan hoy.
    assert (datetime.fromisoformat(d["to"]) - datetime.fromisoformat(d["from"])).days == 29


def test_validation_permissions_and_isolation(agenda):
    w, _, _ = day_scenario(agenda)
    assert dash(agenda, 422, **{"from": "2026-01-01", "to": "2026-03-31"})["error"] == "date_range_too_long"
    assert dash(agenda, 422, **{"from": "2026-02-01", "to": "2026-01-01"})["error"] == "invalid_date_range"
    assert dash(agenda, 422, **{"from": "ayer"})["error"] == "invalid_date"
    assert dash(agenda, 422, branch_id="x")["error"] == "invalid_number"
    assert dash(agenda, 404, professional_id=999999)["error"] == "professional_not_found"
    # Otra empresa: no ve nada y no puede filtrar por una sucursal ajena.
    r = agenda["client"].get(f"{DASH}?branch_id={w['branch']}", headers=agenda["hb"])
    assert r.status_code == 404 and r.json["error"] == "branch_not_found"
    r = agenda["client"].get(f"{DASH}?from={DAY.isoformat()}&to={DAY.isoformat()}", headers=agenda["hb"])
    assert r.status_code == 200 and r.json["kpis"]["appointments"]["value"] == 0 and r.json["professionals"] == []
    drop_permission(agenda, "agenda.reports.export")
    assert agenda["client"].get(CSV_APPTS, headers=agenda["ha"]).status_code == 403
    assert agenda["client"].get(DASH, headers=agenda["ha"]).status_code == 200
    drop_permission(agenda, "agenda.reports.read")
    assert agenda["client"].get(DASH, headers=agenda["ha"]).status_code == 403


# ------------------------------------------------------------------------------------------------ CSV

def test_appointments_csv(agenda):
    w, ids, _ = day_scenario(agenda)
    with agenda["client"].application.app_context():
        c = db.session.get(Client, get(agenda, ids["done"]).client_id)
        c.first_name = "=HYPERLINK(1)"
        db.session.commit()
    call(agenda, "post", f"{AP}/{ids['done']}/payments", {"amount": "200", "method": "card"}, 201)
    r = agenda["client"].get(f"{CSV_APPTS}?from={DAY.isoformat()}&to={DAY.isoformat()}", headers=agenda["ha"])
    assert r.status_code == 200 and r.mimetype == "text/csv"
    assert f'citas_{DAY.isoformat()}_{DAY.isoformat()}.csv' in r.headers["Content-Disposition"]
    text = r.data.decode("utf-8-sig")
    lines = text.strip().splitlines()
    assert lines[0].startswith("Fecha,Hora,Sucursal,Profesional,Servicio,Cliente,Estado,Origen")
    assert len(lines) == 6  # encabezado + 5 citas (incluida la cancelada)
    done = next(line for line in lines if line.endswith(f",{ids['done']}"))
    assert "'=HYPERLINK(1)" in done and "Atendida" in done and ",200.00,MXN,200.00," in done
    assert "No asistió" in text and "En línea" in text and "Cancelada" in text
    r = agenda["client"].get(f"{CSV_APPTS}?from={DAY.isoformat()}&to={DAY.isoformat()}&status=no_show",
                             headers=agenda["ha"])
    assert len(r.data.decode("utf-8-sig").strip().splitlines()) == 2
    r = agenda["client"].get(f"{CSV_APPTS}?status=lost", headers=agenda["ha"])
    assert r.status_code == 422 and r.json["error"] == "invalid_status"


def test_payments_csv(agenda):
    w = world(agenda)
    aid = book(agenda, w, "10:00")
    p = call(agenda, "post", f"{AP}/{aid}/payments", {"amount": "80", "method": "transfer", "reference": "SPEI-1"},
             201)
    call(agenda, "post", f"{AP}/{aid}/payments/{p['id']}/refund", {"amount": "30", "reason": "Ajuste"})
    r = agenda["client"].get(CSV_PAYS, headers=agenda["ha"])
    assert r.status_code == 200
    lines = r.data.decode("utf-8-sig").strip().splitlines()
    assert lines[0].startswith("Fecha de pago,Hora,Tipo,Forma de pago,Estado,Importe,Reembolsado,Neto")
    assert "Transferencia,Recibido,80.00,30.00,50.00,MXN,SPEI-1" in lines[1]


# ------------------------------------------------------------------------------------------------ Finanzas

def test_finance_includes_appointment_payments_and_refunds(agenda):
    w = world(agenda)
    aid = book(agenda, w, "10:00")
    call(agenda, "patch", f"/api/v1/agenda/services/{w['service']}", {"deposit_type": "fixed", "deposit_value": "50"})
    deposit = call(agenda, "post", f"{AP}/{aid}/payments", {"amount": "50", "method": "cash", "kind": "deposit"}, 201)
    rest = call(agenda, "post", f"{AP}/{aid}/payments", {"amount": "150", "method": "card", "kind": "payment"}, 201)
    call(agenda, "post", f"{AP}/{aid}/payments/{rest['id']}/refund", {"amount": "40", "reason": "Ajuste"})
    today = datetime.now(timezone.utc).date()
    q = f"from={(today - timedelta(days=2)).isoformat()}&to={(today + timedelta(days=2)).isoformat()}"
    data = call(agenda, "get", f"{FIN}?{q}&per_page=100")
    rows = [r for r in data["items"] if r["source"].startswith("agenda_")]
    by_cat = {r["category"]: r for r in rows}
    assert set(by_cat) == {"cita_anticipo", "cita_pago", "reembolso_cita"}
    assert by_cat["cita_anticipo"]["amount"] == "50.00" and by_cat["cita_anticipo"]["direction"] == "in"
    assert by_cat["cita_anticipo"]["source_id"] == deposit["id"]
    assert by_cat["cita_pago"]["appointment"]["id"] == aid and "tarjeta" in by_cat["cita_pago"]["description"]
    assert by_cat["reembolso_cita"]["amount"] == "40.00" and by_cat["reembolso_cita"]["direction"] == "out"
    assert by_cat["reembolso_cita"]["original"]["source_id"] == rest["id"]
    assert data["totals"]["MXN"]["income"] == "200.00" and data["totals"]["MXN"]["refunds"] == "40.00"
    assert data["totals"]["MXN"]["net"] == "160.00"
    only_refunds = call(agenda, "get", f"{FIN}?{q}&type=refund")
    assert [r["category"] for r in only_refunds["items"]] == ["reembolso_cita"]
    only_cat = call(agenda, "get", f"{FIN}?{q}&category=cita_pago")
    assert [r["source_id"] for r in only_cat["items"]] == [rest["id"]]
    options = call(agenda, "get", "/api/v1/finance/options")
    assert {"cita_anticipo", "cita_pago", "reembolso_cita"} <= {c["code"] for c in options["derived_categories"]}
    r = agenda["client"].get(f"{FIN}.csv?{q}", headers=agenda["ha"])
    assert r.status_code == 200 and f"Cita {aid}" in r.data.decode("utf-8-sig")
    # Otra empresa no ve los cobros.
    r = agenda["client"].get(f"{FIN}?{q}", headers=agenda["hb"])
    assert not [x for x in r.json["items"] if x["source"].startswith("agenda_")]


def test_finance_ignores_pending_review_and_voided_payments(agenda):
    w = world(agenda)
    aid = book(agenda, w, "10:00")
    voided = call(agenda, "post", f"{AP}/{aid}/payments", {"amount": "60", "method": "cash"}, 201)
    call(agenda, "post", f"{AP}/{aid}/payments/{voided['id']}/cancel", {"reason": "Duplicado"})
    with agenda["client"].application.app_context():
        from app.models.agenda_payments import AgendaAppointmentPayment
        db.session.add(AgendaAppointmentPayment(tenant_id=agenda["a"], appointment_id=aid, kind="deposit",
                                                method="mercadopago", status="pending", amount=50, currency="MXN",
                                                paid_at=utcnow(), review_reason="amount_mismatch"))
        db.session.commit()
    today = datetime.now(timezone.utc).date()
    q = f"from={(today - timedelta(days=2)).isoformat()}&to={(today + timedelta(days=2)).isoformat()}"
    rows = call(agenda, "get", f"{FIN}?{q}")["items"]
    assert not [r for r in rows if r["source"].startswith("agenda_")]


def test_finance_notes_mention_agenda_only_when_used(agenda):
    from app.services import finance_service as fin
    with agenda["client"].application.app_context():
        assert "Agenda" not in fin.tenant_notes(agenda["a"])["income_source"]
    w = world(agenda)
    aid = book(agenda, w, "10:00")
    call(agenda, "post", f"{AP}/{aid}/payments", {"amount": "60", "method": "cash"}, 201)
    with agenda["client"].application.app_context():
        notes = fin.tenant_notes(agenda["a"])
        assert "EasiAcc Agenda" in notes["income_source"] and "citas se registran" in notes["client_refunds"]
        assert notes["available_since"] is not None
        assert "Agenda" not in fin.tenant_notes(agenda["b"])["income_source"]
        assert db.session.scalar(select(AgendaAppointment.id).where(AgendaAppointment.id == aid)) == aid
