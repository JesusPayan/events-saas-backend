"""AGENDA-EXPORT-01: exportaciones de Agenda en Excel (mismo contenido, filtros y permiso que los CSV)."""
from io import BytesIO

from openpyxl import load_workbook

from app.extensions import db
from app.models.crm import Client
from tests.test_agenda_booking01_availability import agenda, call, client, pro, tenants, world  # noqa: F401
from tests.test_agenda_booking02_appointments import AP
from tests.test_agenda_core02_branches import drop_permission
from tests.test_agenda_dash01 import book, day_scenario, get
from tests.test_agenda_public01 import DAY

XL_APPTS = "/api/v1/agenda/reports/appointments.xlsx"
XL_PAYS = "/api/v1/agenda/reports/payments.xlsx"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
D = DAY.isoformat()


def sheet(response):
    assert response.status_code == 200 and response.mimetype == XLSX
    assert response.headers["Cache-Control"] == "no-store"
    ws = load_workbook(BytesIO(response.data)).active
    return ws, [list(r) for r in ws.iter_rows(values_only=True)]


def test_appointments_xlsx(agenda):
    _, ids, _ = day_scenario(agenda)
    with agenda["client"].application.app_context():
        c = db.session.get(Client, get(agenda, ids["done"]).client_id)
        c.first_name = "=HYPERLINK(1)"
        db.session.commit()
    call(agenda, "post", f"{AP}/{ids['done']}/payments", {"amount": "200", "method": "card"}, 201)
    r = agenda["client"].get(f"{XL_APPTS}?from={D}&to={D}", headers=agenda["ha"])
    ws, rows = sheet(r)
    assert f'citas_{D}_{D}.xlsx' in r.headers["Content-Disposition"]
    assert ws.title == "Citas"
    assert rows[0][:8] == ["Fecha", "Hora", "Sucursal", "Profesional", "Servicio", "Cliente", "Estado", "Origen"]
    assert len(rows) == 6  # encabezado + 5 citas (incluida la cancelada)
    done = next(row for row in rows if row[-1] == ids["done"])
    assert done[5].startswith("'=HYPERLINK(1)")  # nunca se interpreta como fórmula
    assert done[6] == "Atendida" and done[8] == 200 and done[9] == "MXN" and done[10] == 200
    price_cell = ws.cell(row=rows.index(done) + 1, column=9)
    assert price_cell.data_type == "n" and price_cell.number_format == "#,##0.00"
    r = agenda["client"].get(f"{XL_APPTS}?from={D}&to={D}&status=no_show", headers=agenda["ha"])
    assert len(sheet(r)[1]) == 2
    r = agenda["client"].get(f"{XL_APPTS}?status=lost", headers=agenda["ha"])
    assert r.status_code == 422 and r.json["error"] == "invalid_status"


def test_payments_xlsx(agenda):
    w = world(agenda)
    aid = book(agenda, w, "10:00")
    p = call(agenda, "post", f"{AP}/{aid}/payments", {"amount": "80", "method": "transfer", "reference": "SPEI-1"},
             201)
    call(agenda, "post", f"{AP}/{aid}/payments/{p['id']}/refund", {"amount": "30", "reason": "Ajuste"})
    ws, rows = sheet(agenda["client"].get(XL_PAYS, headers=agenda["ha"]))
    assert ws.title == "Cobros"
    assert rows[0][:8] == ["Fecha de pago", "Hora", "Tipo", "Forma de pago", "Estado", "Importe", "Reembolsado",
                           "Neto"]
    assert rows[1][3:10] == ["Transferencia", "Recibido", 80, 30, 50, "MXN", "SPEI-1"]


def test_xlsx_permission_and_isolation(agenda):
    w = world(agenda)
    book(agenda, w, "10:00")
    # Otra empresa no ve las citas de esta.
    _, rows = sheet(agenda["client"].get(f"{XL_APPTS}?from={D}&to={D}", headers=agenda["hb"]))
    assert rows == [rows[0]]
    assert agenda["client"].get(XL_APPTS).status_code == 401
    drop_permission(agenda, "agenda.reports.export")
    for url in (XL_APPTS, XL_PAYS):
        assert agenda["client"].get(url, headers=agenda["ha"]).status_code == 403
