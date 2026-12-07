"""AGENDA-QA-01: barrido de seguridad de **todas** las rutas privadas de Agenda (SQLite).

Recorre el mapa de rutas de Flask (no una lista escrita a mano), así una ruta nueva entra sola al barrido:
1. Sin sesión → 401.
2. Empresa sin acceso a Agenda (sin suscripción) → 403, también en lecturas.
3. Otra empresa con Agenda que usa los ids de la primera → nunca 2xx; las lecturas por id → 404; y los datos de la
   primera empresa no cambian. Los listados con filtros por id ajenos no devuelven sus datos.
"""
import json
import re

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment
from tests.test_agenda_booking01_availability import agenda, call, client, tenants, world  # noqa: F401
from tests.test_agenda_booking02_appointments import AP, at
from tests.test_agenda_core01_suite import agenda_ready  # noqa: F401
from tests.test_identity import register, token

PREFIX = "/api/v1/agenda"
PARAM = re.compile(r"<(?:int:|string:)?(\w+)>")
SECRET_NAME = "Zacarías Únicoqa"


def private_routes(app):
    out = []
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith(PREFIX + "/") and rule.rule != PREFIX:
            continue
        for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
            out.append((method, rule.rule))
    return sorted(out)


def fill(rule, ids, default=999999):
    def sub(m):
        name = m.group(1)
        if name == "fmt":
            return "png"
        return str(ids.get(name, default))
    return PARAM.sub(sub, rule)


def send(c, method, url, headers):
    kwargs = {"headers": headers}
    if method in ("POST", "PUT", "PATCH"):
        kwargs["json"] = {}
    return getattr(c, method.lower())(url, **kwargs)


def test_route_inventory_is_large_enough(client):
    routes = private_routes(client.application)
    # Si este número baja, alguien quitó rutas o las movió fuera de /agenda: revisa el barrido.
    assert len(routes) >= 70, len(routes)


def test_every_agenda_route_requires_a_session(client):
    for method, rule in private_routes(client.application):
        r = send(client, method, fill(rule, {}), {})
        assert r.status_code == 401, (method, rule, r.status_code)


def test_every_agenda_route_requires_app_access(agenda):
    c = agenda["client"]
    r = register(c, "qa-noagenda@example.test", "qa-noagenda")
    assert r.status_code == 201
    headers = {"Authorization": "Bearer " + token(c, "qa-noagenda@example.test"), "X-Tenant-ID": str(r.json["tenant_id"])}
    for method, rule in private_routes(c.application):
        resp = send(c, method, fill(rule, {}), headers)
        assert resp.status_code == 403, (method, rule, resp.status_code, resp.get_json(silent=True))
    # Y sin X-Tenant-ID tampoco se entra.
    resp = c.get(f"{PREFIX}/branches", headers={"Authorization": headers["Authorization"]})
    assert resp.status_code in (400, 403)


def _world_of_a(t):
    """Datos de la empresa A en cada tipo de recurso con id en la URL."""
    w = world(t)
    ids = {"branch_id": w["branch"], "service_id": w["service"], "professional_id": w["pro"]}
    ids["exception_id"] = call(t, "post", f"{PREFIX}/branches/{w['branch']}/exceptions",
                               {"kind": "closed", "starts_on": "2030-02-01", "ends_on": "2030-02-01",
                                "reason": "Inventario"}, 201)["id"]
    ids["time_off_id"] = call(t, "post", f"{PREFIX}/professionals/{w['pro']}/time-off",
                              {"kind": "vacation", "starts_on": "2030-02-02"}, 201)["id"]
    ids["resource_id"] = call(t, "post", f"{PREFIX}/resources",
                              {"branch_id": w["branch"], "name": "Sillón", "resource_type": "chair",
                               "capacity": 1}, 201)["id"]
    ids["category_id"] = call(t, "post", f"{PREFIX}/service-categories", {"name": "Cortes"}, 201)["id"]
    ids["block_id"] = call(t, "post", f"{PREFIX}/blocks",
                           {"branch_id": w["branch"], "professional_id": w["pro"], "starts_at": at("15:00"),
                            "ends_at": at("15:30"), "reason": "Comida"}, 201)["id"]
    appt = call(t, "post", AP, {"branch_id": w["branch"], "service_id": w["service"], "start_at": at("10:00"),
                                "client": {"first_name": SECRET_NAME, "phone": "6690000001"}}, 201)
    ids["appointment_id"] = appt["id"]
    ids["client_id"] = appt["client"]["id"] if isinstance(appt.get("client"), dict) else appt.get("client_id")
    ids["payment_id"] = call(t, "post", f"{AP}/{appt['id']}/payments", {"amount": "50", "method": "cash"}, 201)["id"]
    series = call(t, "post", f"{AP}/recurring",
                  {"branch_id": w["branch"], "service_id": w["service"], "start_at": at("12:00"),
                   "client": {"first_name": SECRET_NAME, "phone": "6690000001"},
                   "recurrence": {"frequency": "weekly", "count": 2}}, 201)
    ids["series_id"] = series.get("series", {}).get("id") or series.get("id")
    return w, ids


def _snapshot(t):
    with t["client"].application.app_context():
        from app.models.agenda_payments import AgendaAppointmentPayment
        rows = db.session.scalars(select(AgendaAppointment).where(AgendaAppointment.tenant_id == t["a"])
                                  .order_by(AgendaAppointment.id)).all()
        pays = db.session.scalars(select(AgendaAppointmentPayment).order_by(AgendaAppointmentPayment.id)).all()
        return json.dumps([[a.id, a.status, str(a.start_at), a.professional_id, a.notes] for a in rows]
                          + [[p.id, p.status, str(p.amount)] for p in pays])


def test_other_tenant_can_never_touch_foreign_ids(agenda):
    c = agenda["client"]
    _, ids = _world_of_a(agenda)
    assert all(ids.values()), ids
    before = _snapshot(agenda)
    hb = agenda["hb"]
    checked = 0
    for method, rule in private_routes(c.application):
        if not PARAM.search(rule) or rule.endswith("/qr.<fmt>"):
            continue
        names = PARAM.findall(rule)
        if not all(n in ids for n in names):
            continue  # p. ej. payment-links/<link_id> y policy-versions/<version_id>: sin datos de A de ese tipo
        resp = send(c, method, fill(rule, ids), hb)
        checked += 1
        assert resp.status_code < 200 or resp.status_code >= 300, (method, rule, resp.status_code)
        if method == "GET" and resp.status_code == 422:
            # Valida parámetros antes de buscar: se repite con parámetros válidos y debe ser 404.
            query = f"?from=2030-01-07&to=2030-01-13&date=2030-01-07&branch_id={ids['branch_id']}"
            resp = c.get(fill(rule, ids) + query, headers=hb)
        if method == "GET":
            assert resp.status_code == 404, (method, rule, resp.status_code)
        body = resp.get_data(as_text=True)
        assert SECRET_NAME not in body, (method, rule)
    assert checked >= 36, checked  # todas las rutas con ids de los tipos creados arriba
    assert _snapshot(agenda) == before


@pytest.mark.parametrize("path", [
    "/appointments?branch_id={branch_id}&from=2030-01-01&to=2030-02-28",
    "/appointments?professional_id={professional_id}&from=2030-01-01&to=2030-02-28",
    "/calendar?branch_id={branch_id}&date=2030-01-07&view=week",
    "/availability?branch_id={branch_id}&service_id={service_id}&from=2030-01-07",
    "/dashboard?branch_id={branch_id}&from=2030-01-01&to=2030-01-31",
    "/reports/appointments.csv?branch_id={branch_id}&from=2030-01-01&to=2030-01-31",
    "/payments?branch_id={branch_id}&from=2030-01-01&to=2030-01-31",
    "/clients?q=Zacar",
    "/resources?branch_id={branch_id}",
    "/blocks?branch_id={branch_id}&from=2030-01-01&to=2030-01-31",
])
def test_filters_with_foreign_ids_never_leak(agenda, path):
    _, ids = _world_of_a(agenda)
    resp = agenda["client"].get(PREFIX + path.format(**ids), headers=agenda["hb"])
    assert resp.status_code in (200, 404, 422), (path, resp.status_code)
    assert SECRET_NAME not in resp.get_data(as_text=True)
    if resp.status_code == 200 and resp.is_json:
        data = resp.get_json()
        for key in ("items", "appointments"):
            if isinstance(data.get(key), list):
                assert data[key] == [], (path, data[key][:1])
