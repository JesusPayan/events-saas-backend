"""AGENDA-REPORTS-01: reportes avanzados de Agenda (asistencia, clientes, demanda, ingresos) y sus exportaciones.

SQLite en memoria con las ayudas del tablero (``day_scenario``): en DAY una atendida (10:00), una inasistencia (11:00),
una cancelada (12:00), una confirmada en línea (13:00) y una por confirmar (16:00); el día anterior, otra atendida del
mismo cliente (18:00). Ana trabaja 10–14 y 16–19 (hora de Mazatlán).
"""
from datetime import datetime, timedelta, timezone
from io import BytesIO

from openpyxl import load_workbook

from app.services import agenda_reports_service as reports
from tests.test_agenda_booking01_availability import agenda, call, client, pro, tenants, utc, world  # noqa: F401
from tests.test_agenda_booking02_appointments import AP
from tests.test_agenda_core02_branches import drop_permission
from tests.test_agenda_dash01 import book, day_scenario, get, update
from tests.test_agenda_public01 import DAY

R = "/api/v1/agenda/reports"
D = DAY.isoformat()
PREV = (DAY - timedelta(days=1)).isoformat()
TODAY = datetime.now(timezone(timedelta(hours=-7))).date().isoformat()


def report(t, kind, status=200, headers=None, **params):
    query = "&".join(f"{k}={v}" for k, v in params.items())
    r = t["client"].get(f"{R}/{kind}?{query}", headers=headers or t["ha"])
    assert r.status_code == status, r.get_json()
    return r.get_json()


def service(t, fn, now, **args):
    with t["client"].application.app_context():
        return fn(t["a"], args, now=now)


# ------------------------------------------------------------------------------------------------ Asistencia

def test_attendance_by_professional_service_and_branch(agenda):
    w, _, _ = day_scenario(agenda)
    d = report(agenda, "attendance", **{"from": D, "to": D})
    assert d["group_by"] == "professional" and d["previous_period"] == {"from": PREV, "to": PREV}
    [ana] = d["rows"]
    assert ana["id"] == w["pro"] and ana["name"] == "Ana"
    assert (ana["booked"], ana["completed"], ana["no_show"], ana["canceled"]) == (4, 1, 1, 1)
    assert ana["no_show_rate"] == 50.0 and ana["cancel_rate"] == 20.0
    assert ana["previous"] == {"no_show_rate": 0.0, "cancel_rate": 0.0}
    assert ana["no_show_change_pts"] == 50.0 and ana["cancel_change_pts"] == 20.0
    assert d["total"]["booked"] == 4 and d["total"]["no_show_rate"] == 50.0
    [svc] = report(agenda, "attendance", group_by="service", **{"from": D, "to": D})["rows"]
    assert svc["id"] == w["service"] and svc["name"].startswith("Corte") and svc["booked"] == 4
    [br] = report(agenda, "attendance", group_by="branch", **{"from": D, "to": D})["rows"]
    assert br["id"] == w["branch"] and br["name"].startswith("Suc")
    assert report(agenda, "attendance", 422, group_by="client")["error"] == "invalid_group_by"
    assert report(agenda, "attendance", 422, **{"from": D, "to": PREV})["error"] == "invalid_date_range"
    assert report(agenda, "attendance", 404, branch_id=999999)["error"] == "branch_not_found"


# ------------------------------------------------------------------------------------------------ Demanda

def test_demand_heatmap_uses_working_hours_and_local_time(agenda):
    day_scenario(agenda)
    d = report(agenda, "demand", **{"from": D, "to": D})
    wd = DAY.weekday()
    cells = {(c["weekday"], c["hour"]): c for c in d["cells"]}
    assert {h for (_, h), c in cells.items() if c["appointments"]} == {10, 11, 13, 16}  # la cancelada no cuenta
    assert cells[(wd, 10)]["appointments"] == 1 and cells[(wd, 10)]["available_minutes"] == 60
    assert cells[(wd, 10)]["booked_minutes"] == 30 and cells[(wd, 10)]["occupancy"] == 50.0
    assert cells[(wd, 12)]["appointments"] == 0 and cells[(wd, 12)]["available_minutes"] == 60
    assert (wd, 14) not in cells and (wd, 9) not in cells  # fuera del horario de Ana
    day = d["by_weekday"][wd]
    assert day["available_minutes"] == 420 and day["appointments"] == 4 and day["days_in_period"] == 1
    assert day["booked_minutes"] == 120 and day["occupancy"] == round(120 / 420 * 100, 1)
    assert d["hours"] == {"min": 10, "max": 18} and len(d["peaks"]) == 4
    assert [h["hour"] for h in d["by_hour"]] == list(range(10, 14)) + list(range(16, 19))


def test_demand_subtracts_calendar_blocks(agenda):
    w = world(agenda)
    call(agenda, "post", "/api/v1/agenda/blocks", {"branch_id": w["branch"], "professional_id": w["pro"], "starts_at": f"{utc(DAY, '10:30')}Z",
                                                    "ends_at": f"{utc(DAY, '11:15')}Z", "reason": "Junta"}, 201)
    cells = {(c["weekday"], c["hour"]): c for c in report(agenda, "demand", **{"from": D, "to": D})["cells"]}
    assert cells[(DAY.weekday(), 10)]["available_minutes"] == 30
    assert cells[(DAY.weekday(), 11)]["available_minutes"] == 45


# ------------------------------------------------------------------------------------------------ Ingresos

def test_revenue_by_professional_and_service(agenda):
    w, ids, _ = day_scenario(agenda)
    p = call(agenda, "post", f"{AP}/{ids['done']}/payments", {"amount": "200", "method": "card"}, 201)
    call(agenda, "post", f"{AP}/{ids['done']}/payments/{p['id']}/refund", {"amount": "50", "reason": "Ajuste"})
    call(agenda, "post", "/api/v1/agenda/commission-rules", {"rate_type": "percent", "rate_value": "50"}, 201)
    call(agenda, "post", "/api/v1/agenda/commissions/sync", {"date_from": PREV, "date_to": D})
    d = report(agenda, "revenue", **{"from": TODAY, "to": D})
    [ana] = d["rows"]
    assert ana["name"] == "Ana" and ana["currency"] == "MXN" and ana["completed"] == 2
    assert ana["attended_value"] == "400.00" and ana["average_ticket"] == "200.00"
    assert ana["collected_net"] == "150.00" and ana["commissions"] == "200.00" and ana["share_pct"] == 100.0
    assert d["totals"] == {"MXN": {"completed": 2, "attended_value": "400.00", "average_ticket": "200.00",
                                   "collected_net": "150.00", "commissions": "200.00"}}
    [svc] = report(agenda, "revenue", group_by="service", **{"from": TODAY, "to": D})["rows"]
    assert svc["id"] == w["service"] and svc["attended_value"] == "400.00" and svc["commissions"] == "200.00"
    assert report(agenda, "revenue", 422, group_by="branch")["error"] == "invalid_group_by"
    # Solo el periodo: el día anterior no aparece si el periodo es solo DAY.
    assert report(agenda, "revenue", **{"from": D, "to": D})["rows"][0]["completed"] == 1


# ------------------------------------------------------------------------------------------------ Clientes

def test_clients_new_recurring_retention_and_lost(agenda):
    _, ids, _ = day_scenario(agenda)
    later = utc(DAY, "10:00") + timedelta(days=100)
    one_day = service(agenda, reports.clients, later, **{"from": D, "to": D})
    assert (one_day["attended"], one_day["new"], one_day["recurring"]) == (1, 0, 1)
    two_days = service(agenda, reports.clients, later, **{"from": PREV, "to": D})
    assert (two_days["attended"], two_days["new"], two_days["visits"], two_days["visits_per_client"]) == (1, 1, 2, 2.0)
    assert [(r["days"], r["eligible"], r["returned"], r["rate"]) for r in two_days["retention"]] == \
        [(30, 1, 1, 100.0), (60, 1, 1, 100.0), (90, 1, 1, 100.0)]
    # Sin cumplirse la ventana, el cliente no entra al cálculo.
    soon = service(agenda, reports.clients, utc(DAY, "20:00"), **{"from": PREV, "to": D})
    assert all(r["eligible"] == 0 and r["rate"] is None for r in soon["retention"])
    [lost] = two_days["lost"]
    assert lost["visits"] == 2 and lost["days_since"] == 100 and lost["last_visit"] == D and lost["name"]
    assert service(agenda, reports.clients, later, inactive_days="120", **{"from": D, "to": D})["lost"] == []
    assert two_days["inactive_days"] == 60 and not two_days["lost_more"]
    # Con una cita próxima (después de «ahora») ya no se considera perdido.
    a = get(agenda, ids["online"])
    shift = timedelta(days=101)
    update(agenda, ids["online"], start_at=a.start_at + shift, end_at=a.end_at + shift,
           occupied_from=a.occupied_from + shift, occupied_until=a.occupied_until + shift,
           client_id=get(agenda, ids["done"]).client_id)
    assert service(agenda, reports.clients, later, **{"from": PREV, "to": D})["lost"] == []
    assert report(agenda, "clients", 422, inactive_days="10")["error"] == "invalid_number"
    api = report(agenda, "clients", **{"from": D, "to": D})
    assert api["lost"] == [] and api["recurring"] == 1  # hoy todavía no pasan 60 días


# ------------------------------------------------------------------------------------------------ Exportaciones

def test_exports_csv_and_excel(agenda):
    day_scenario(agenda)
    r = agenda["client"].get(f"{R}/attendance.csv?from={D}&to={D}&group_by=service", headers=agenda["ha"])
    assert r.status_code == 200 and r.mimetype == "text/csv"
    assert f"asistencia_service_{D}_{D}.csv" in r.headers["Content-Disposition"]
    lines = r.data.decode("utf-8-sig").strip().splitlines()
    assert lines[0].startswith("Nombre,Agendadas,Atendidas,No asistió,Canceladas,Inasistencia %")
    assert ",4,1,1,1,50.0,0.0,20.0,0.0" in lines[1]
    r = agenda["client"].get(f"{R}/demand.xlsx?from={D}&to={D}", headers=agenda["ha"])
    assert r.status_code == 200 and f"demanda_{D}_{D}.xlsx" in r.headers["Content-Disposition"]
    ws = load_workbook(BytesIO(r.data)).active
    rows = list(ws.iter_rows(values_only=True))
    assert ws.title == "Demanda" and rows[0][0] == "Día"
    ten = next(row for row in rows if row[1] == "10:00")
    assert ten[2] == 1 and ten[3] == 30 and ten[4] == 60 and ten[5] == 50
    r = agenda["client"].get(f"{R}/revenue.xlsx?from={TODAY}&to={D}", headers=agenda["ha"])
    assert r.status_code == 200 and load_workbook(BytesIO(r.data)).active.title == "Ingresos"
    r = agenda["client"].get(f"{R}/clients.csv", headers=agenda["ha"])
    assert r.status_code == 200 and "clientes_sin_volver_60d.csv" in r.headers["Content-Disposition"]
    assert r.data.decode("utf-8-sig").strip().splitlines() == ["Cliente,Última visita,Días sin venir,"
                                                               "Visitas atendidas,ID cliente"]


def test_permissions_and_isolation(agenda):
    w = world(agenda)
    book(agenda, w, "10:00")
    for kind in reports.REPORTS:
        assert agenda["client"].get(f"{R}/{kind}").status_code == 401
        data = report(agenda, kind, headers=agenda["hb"], **{"from": D, "to": D})
        assert data.get("rows", data.get("cells", data.get("lost"))) == []  # otra empresa no ve nada
    drop_permission(agenda, "agenda.reports.export")
    assert agenda["client"].get(f"{R}/attendance", headers=agenda["ha"]).status_code == 200
    for kind in reports.REPORTS:
        for fmt in ("csv", "xlsx"):
            assert agenda["client"].get(f"{R}/{kind}.{fmt}", headers=agenda["ha"]).status_code == 403
    drop_permission(agenda, "agenda.reports.read")
    for kind in reports.REPORTS:
        assert agenda["client"].get(f"{R}/{kind}", headers=agenda["ha"]).status_code == 403
