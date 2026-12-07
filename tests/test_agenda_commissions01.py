"""AGENDA-COMMISSIONS-01: comisiones de profesionales de Agenda (SQLite)."""
from datetime import datetime, timezone

from sqlalchemy import select

from app.extensions import db
from app.models.agenda_commissions import AgendaCommission
from app.models.platform import AuditEvent
from app.services import agenda_booking_service as booking
from tests.test_agenda_booking01_availability import agenda, call, client, pro, tenants, world  # noqa: F401
from tests.test_agenda_booking02_appointments import AP, DAY, at, service_call
from tests.test_agenda_core01_suite import agenda_ready  # noqa: F401

RULES = "/api/v1/agenda/commission-rules"
COM = "/api/v1/agenda/commissions"
SET = "/api/v1/agenda/commission-settlements"
AFTER = datetime(2030, 1, 8, 12, 0, tzinfo=timezone.utc)
D = DAY.isoformat()


def book(t, w, hhmm, professional_id=None, phone="6691230000"):
    body = {"branch_id": w["branch"], "service_id": w["service"], "start_at": at(hhmm),
            "client": {"first_name": "Cli", "phone": phone}}
    if professional_id:
        body["professional_id"] = professional_id
    return call(t, "post", AP, body, 201)


def complete(t, appointment_id):
    return service_call(t, booking.change_status, appointment_id, None, "completed", now=AFTER)


def rule(t, code=201, **body):
    return call(t, "post", RULES, body, code)


def audits(t, action):
    with t["client"].application.app_context():
        return db.session.scalars(select(AuditEvent).where(AuditEvent.action == action)).all()


def test_rules_validation_and_scope(agenda):
    w = world(agenda)
    general = rule(agenda, rate_type="percent", rate_value="40")
    assert general["professional"] is None and general["service"] is None and general["rate_value"] == "40.00"
    assert rule(agenda, 409, rate_type="percent", rate_value="30")["error"] == "commission_rule_exists"
    assert rule(agenda, 422, rate_type="percent", rate_value="120", service_id=w["service"])["error"] == \
        "invalid_percent"
    assert rule(agenda, 422, rate_type="percent", rate_value="10", currency="MXN",
                service_id=w["service"])["error"] == "currency_not_allowed"
    assert rule(agenda, 422, rate_type="fixed", rate_value="50", service_id=w["service"])["error"] == \
        "invalid_currency"
    assert rule(agenda, 422, rate_type="bonus", rate_value="5", service_id=w["service"])["error"] == \
        "invalid_rate_type"
    assert rule(agenda, 404, rate_type="percent", rate_value="5", professional_id=999999)["error"] == \
        "professional_not_found"
    assert rule(agenda, 422, rate_type="percent", rate_value="5", extra=1)["error"] == "invalid_fields"
    fixed = rule(agenda, rate_type="fixed", rate_value="55.5", currency="MXN", professional_id=w["pro"],
                 service_id=w["service"])
    assert fixed["professional"]["name"] == "Ana" and fixed["service"]["id"] == w["service"]
    upd = call(agenda, "patch", f"{RULES}/{general['id']}", {"rate_value": "35", "status": "inactive"})
    assert upd["rate_value"] == "35.00" and upd["status"] == "inactive"
    # Cambiar a monto fijo exige moneda; a porcentaje la borra.
    assert call(agenda, "patch", f"{RULES}/{general['id']}", {"rate_type": "fixed"}, 422)["error"] == \
        "invalid_currency"
    assert call(agenda, "patch", f"{RULES}/{fixed['id']}", {"rate_type": "percent", "rate_value": "10"}
                )["currency"] is None
    assert len(call(agenda, "get", RULES)["items"]) == 2
    assert len(audits(agenda, "agenda.commission_rule.updated")) == 2


def test_commission_frozen_on_complete_with_most_specific_rule(agenda):
    w = world(agenda)
    beto = pro(agenda, w["branch"], w["service"], "Beto")
    rule(agenda, rate_type="percent", rate_value="40")
    rule(agenda, rate_type="fixed", rate_value="70", currency="MXN", professional_id=beto)
    a1 = book(agenda, w, "10:00", professional_id=w["pro"])
    a2 = book(agenda, w, "10:00", professional_id=beto, phone="6691230001")
    assert call(agenda, "get", COM)["items"] == []  # nada hasta completar
    complete(agenda, a1["id"])
    complete(agenda, a2["id"])
    items = {c["professional"]["name"]: c for c in call(agenda, "get", COM)["items"]}
    assert items["Ana"]["rate_type"] == "percent" and items["Ana"]["base_amount"] == "200.00"
    assert items["Ana"]["amount"] == "80.00" and items["Ana"]["service_date"] == D
    assert items["Beto"]["rate_type"] == "fixed" and items["Beto"]["amount"] == "70.00"
    # Cambiar la regla no cambia lo ya generado.
    rules = call(agenda, "get", RULES)["items"]
    general = next(r for r in rules if r["professional"] is None)
    call(agenda, "patch", f"{RULES}/{general['id']}", {"rate_value": "10"})
    assert {c["amount"] for c in call(agenda, "get", COM)["items"]} == {"80.00", "70.00"}
    totals = call(agenda, "get", COM)["totals"]
    assert [(t["professional"]["name"], t["currency"], t["count"], t["amount"]) for t in totals] == \
        [("Ana", "MXN", 1, "80.00"), ("Beto", "MXN", 1, "70.00")]


def test_fixed_rule_of_other_currency_falls_back_and_no_rule_no_commission(agenda):
    w = world(agenda)
    a = book(agenda, w, "10:00")
    complete(agenda, a["id"])
    assert call(agenda, "get", COM)["items"] == []  # sin reglas, sin comisión (y la cita se completó)
    rule(agenda, rate_type="fixed", rate_value="30", currency="USD", professional_id=w["pro"])
    rule(agenda, rate_type="percent", rate_value="25", service_id=w["service"])
    b = book(agenda, w, "11:00", phone="6691230002")
    complete(agenda, b["id"])
    [c] = call(agenda, "get", COM)["items"]
    assert c["appointment_id"] == b["id"] and c["rate_type"] == "percent" and c["amount"] == "50.00"
    # sync genera lo que falta (la primera cita) y no duplica.
    r = call(agenda, "post", f"{COM}/sync", {"date_from": D, "date_to": D})
    assert r == {"created": 1, "appointments": 2}
    assert call(agenda, "post", f"{COM}/sync", {"date_from": D, "date_to": D})["created"] == 0
    assert len(call(agenda, "get", COM)["items"]) == 2
    assert call(agenda, "post", f"{COM}/sync", {"date_from": D}, 422)["error"] == "required_field"


def test_settle_and_void(agenda):
    w = world(agenda)
    rule(agenda, rate_type="percent", rate_value="50")
    for hhmm, phone in (("10:00", "6691230003"), ("11:00", "6691230004")):
        complete(agenda, book(agenda, w, hhmm, phone=phone)["id"])
    body = {"professional_id": w["pro"], "currency": "MXN", "date_to": D, "notes": "Pago semanal"}
    assert call(agenda, "post", SET, dict(body, date_to="2030-01-06"), 409)["error"] == "nothing_to_settle"
    s = call(agenda, "post", SET, body, 201)
    assert s["total"] == "200.00" and s["items_count"] == 2 and s["status"] == "paid"
    assert call(agenda, "get", COM)["items"] == []
    assert len(call(agenda, "get", f"{COM}?status=settled")["items"]) == 2
    assert call(agenda, "post", SET, body, 409)["error"] == "nothing_to_settle"  # no paga dos veces
    detail = call(agenda, "get", f"{SET}/{s['id']}")
    assert [i["status"] for i in detail["items"]] == ["settled", "settled"]
    assert call(agenda, "post", f"{SET}/{s['id']}/void", {"reason": "x"}, 422)["error"] == "required_field"
    v = call(agenda, "post", f"{SET}/{s['id']}/void", {"reason": "Monto equivocado"})
    assert v["status"] == "voided" and v["void_reason"] == "Monto equivocado"
    assert call(agenda, "post", f"{SET}/{s['id']}/void", {"reason": "Otra vez"}, 409)["error"] == \
        "commission_settlement_voided"
    assert len(call(agenda, "get", COM)["items"]) == 2  # regresan a pendientes
    assert [x["status"] for x in call(agenda, "get", SET)["items"]] == ["voided"]
    assert len(audits(agenda, "agenda.commission_settlement.created")) == 1
    assert len(audits(agenda, "agenda.commission_settlement.voided")) == 1


def test_tenant_isolation_and_permission(agenda):
    w = world(agenda)
    r = rule(agenda, rate_type="percent", rate_value="50")
    complete(agenda, book(agenda, w, "10:00")["id"])
    s = call(agenda, "post", SET, {"professional_id": w["pro"], "currency": "MXN", "date_to": D}, 201)
    hb = agenda["hb"]
    assert call(agenda, "get", COM, headers=hb)["items"] == []
    assert call(agenda, "get", RULES, headers=hb)["items"] == []
    assert call(agenda, "get", SET, headers=hb)["items"] == []
    for method, url, body in (("patch", f"{RULES}/{r['id']}", {"status": "inactive"}),
                              ("get", f"{SET}/{s['id']}", None),
                              ("post", f"{SET}/{s['id']}/void", {"reason": "ajeno"})):
        assert getattr(agenda["client"], method)(url, json=body, headers=hb).status_code == 404
    assert agenda["client"].post(SET, json={"professional_id": w["pro"], "currency": "MXN", "date_to": D},
                                 headers=hb).status_code == 404
    assert agenda["client"].get(COM).status_code == 401
    with agenda["client"].application.app_context():
        assert db.session.scalars(select(AgendaCommission)).one().settlement_id == s["id"]
