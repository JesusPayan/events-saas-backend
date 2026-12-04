"""AGENDA-CATALOG-01: servicios (categorías, variantes, sucursales, recursos, anticipo) y profesionales (servicios,
sucursales, horario, ausencias y horario efectivo) de EasiAcc Agenda.

SQLite en memoria (fixtures existentes); nunca escribe en MySQL.
"""
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models.billing import BillingPlanEntitlement
from app.models.identity import Membership, Role, User
from app.models.platform import AuditEvent
from app.services.agenda_professional_service import intersect, subtract
from tests.test_agenda_core01_suite import agenda_ready, set_flag
from tests.test_agenda_core02_branches import drop_permission, local_today
from tests.test_billing_api import tenants  # noqa: F401  (fixture)
from tests.test_identity import client  # noqa: F401  (fixture)

B = "/api/v1/agenda/branches"
C = "/api/v1/agenda/service-categories"
S = "/api/v1/agenda/services"
P = "/api/v1/agenda/professionals"


@pytest.fixture
def agenda(tenants):
    with tenants["client"].application.app_context():
        agenda_ready(tenants["a"])
        agenda_ready(tenants["b"])
    return tenants


def post(t, url, body, headers=None, status=201):
    r = t["client"].post(url, json=body, headers=headers or t["ha"])
    assert r.status_code == status, r.get_json()
    return r.json


def branch(t, name="Centro", headers=None):
    return post(t, B, {"name": name}, headers)


def service(t, **fields):
    return post(t, S, {"name": "Corte", "duration_minutes": 30, "price": "200", **fields})


def audits(t, action):
    with t["client"].application.app_context():
        return db.session.scalars(select(AuditEvent).where(AuditEvent.action == action)).all()


def add_member(t, email, status="active"):
    with t["client"].application.app_context():
        user = User(email=email, password_hash="x")
        db.session.add(user)
        db.session.flush()
        role = db.session.scalar(select(Role).where(Role.tenant_id == t["a"], Role.name == "owner"))
        db.session.add(Membership(tenant_id=t["a"], user_id=user.id, role_id=role.id, status=status))
        db.session.commit()
        return user.id


# ------------------------------------------------------------------------------------------------ acceso

def test_requires_agenda_access_and_permissions(tenants):
    c = tenants["client"]
    for url in (C, S, P):
        r = c.get(url, headers=tenants["ha"])
        assert r.status_code == 403 and r.json["error"] == "app_access_denied", url
    with c.application.app_context():
        agenda_ready(tenants["a"])
    drop_permission(tenants, "agenda.services.manage")
    drop_permission(tenants, "agenda.professionals.manage")
    assert c.get(S, headers=tenants["ha"]).status_code == 200
    for url, body in ((S, {"name": "X"}), (C, {"name": "X"}), (P, {"display_name": "X"})):
        r = c.post(url, json=body, headers=tenants["ha"])
        assert r.status_code == 403 and r.json["error"] == "forbidden", url
    assert c.get(f"{P}/linkable-members", headers=tenants["ha"]).status_code == 403


def test_flag_off_blocks_even_with_subscription(agenda):
    with agenda["client"].application.app_context():
        set_flag(False)
    r = agenda["client"].get(S, headers=agenda["ha"])
    assert r.status_code == 403 and r.json["reason"] == "app_unavailable"


# ------------------------------------------------------------------------------------------------ categorías

def test_categories_lifecycle(agenda):
    c, h = agenda["client"], agenda["ha"]
    cat = post(agenda, C, {"name": "Cabello", "sort_order": 1})
    r = c.post(C, json={"name": "cabello"}, headers=h)
    assert r.status_code == 409 and r.json["error"] == "category_name_taken"
    svc = service(agenda, category_id=cat["id"])
    assert c.get(C, headers=h).json["items"][0]["service_count"] == 1
    r = c.delete(f"{C}/{cat['id']}", headers=h)
    assert r.status_code == 409 and r.json["error"] == "category_in_use"
    c.patch(f"{S}/{svc['id']}", json={"category_id": None}, headers=h)
    assert c.patch(f"{C}/{cat['id']}", json={"name": "Barba"}, headers=h).json["name"] == "Barba"
    assert c.delete(f"{C}/{cat['id']}", headers=h).status_code == 204
    assert len(audits(agenda, "agenda.category.deleted")) == 1
    # Otra empresa no ve ni usa categorías ajenas.
    cat2 = post(agenda, C, {"name": "Uñas"})
    r = c.post(S, json={"name": "Manicure", "duration_minutes": 30, "price": "100", "category_id": cat2["id"]},
               headers=agenda["hb"])
    assert r.status_code == 404 and r.json["error"] == "category_not_found"


# ------------------------------------------------------------------------------------------------ servicios

def test_create_service_full(agenda):
    b1, b2 = branch(agenda), branch(agenda, "Norte")
    data = service(agenda, name="  Corte  clásico ", description="Con lavado", duration_minutes=45,
                   buffer_before_minutes=5, buffer_after_minutes=10, price=250.5, currency="MXN",
                   deposit_type="percent", deposit_value="20", max_clients=1, online_booking=False,
                   branch_ids=[b2["id"], b1["id"], b1["id"]],
                   resources=[{"resource_type": "chair"}],
                   variants=[{"name": "Cabello largo", "duration_minutes": 60, "price": "320.00"}])
    assert data["name"] == "Corte clásico" and data["price"] == "250.50"
    assert data["deposit_amount"] == "50.10"  # 20 % de 250.50
    assert data["branch_ids"] == sorted([b1["id"], b2["id"]])
    assert data["resources"] == [{"resource_type": "chair", "quantity": 1}]
    assert data["variants"][0]["deposit_amount"] == "64.00" and data["variants"][0]["status"] == "active"
    assert data["online_booking"] is False
    assert len(audits(agenda, "agenda.service.created")) == 1
    listed = agenda["client"].get(f"{S}?branch_id={b2['id']}", headers=agenda["ha"]).json["items"]
    assert [s["id"] for s in listed] == [data["id"]] and "variants" not in listed[0]


@pytest.mark.parametrize("fields,error", [
    ({"name": ""}, "required_field"),
    ({"duration_minutes": 0}, "invalid_duration"),
    ({"duration_minutes": 47}, "invalid_duration"),
    ({"duration_minutes": "30"}, "invalid_duration"),
    ({"buffer_after_minutes": 300}, "invalid_buffer"),
    ({"price": "-1"}, "invalid_amount"),
    ({"price": "10.005"}, "invalid_amount"),
    ({"price": "abc"}, "invalid_amount"),
    ({"price": True}, "invalid_amount"),
    ({"price": "1000000"}, "invalid_amount"),
    ({"currency": "EUR"}, "invalid_currency"),
    ({"deposit_type": "half"}, "invalid_deposit"),
    ({"deposit_type": "percent", "deposit_value": "0"}, "invalid_deposit"),
    ({"deposit_type": "percent", "deposit_value": "150"}, "invalid_deposit"),
    ({"deposit_type": "fixed", "deposit_value": "500"}, "deposit_exceeds_price"),
    ({"deposit_type": "fixed", "deposit_value": "150",
      "variants": [{"name": "Niño", "duration_minutes": 20, "price": "100"}]}, "deposit_exceeds_price"),
    ({"max_clients": 0}, "invalid_number"),
    ({"online_booking": "si"}, "invalid_field"),
    ({"resources": [{"resource_type": "spaceship"}]}, "invalid_resource_type"),
    ({"resources": [{"resource_type": "room"}, {"resource_type": "room"}]}, "duplicate_resource_type"),
    ({"resources": [{"resource_type": "room", "quantity": 9}]}, "invalid_number"),
    ({"variants": [{"name": "A", "duration_minutes": 30, "price": "1"},
                   {"name": "a", "duration_minutes": 30, "price": "1"}]}, "duplicate_variant_name"),
    ({"variants": [{"name": "A", "duration_minutes": 3, "price": "1"}]}, "invalid_duration"),
    ({"variants": [{"name": f"V{i}", "duration_minutes": 30, "price": "1"} for i in range(21)]}, "too_many_variants"),
    ({"branch_ids": ["1"]}, "invalid_field"),
    ({"tenant_id": 1}, "invalid_fields"),
])
def test_service_validation(agenda, fields, error):
    body = {"name": "Corte", "duration_minutes": 30, "price": "200", **fields}
    r = agenda["client"].post(S, json=body, headers=agenda["ha"])
    assert r.status_code == 422, r.get_json()
    assert r.json["error"] == error


def test_service_unique_name_and_foreign_branch(agenda):
    service(agenda)
    r = agenda["client"].post(S, json={"name": "corte", "duration_minutes": 30, "price": "1"}, headers=agenda["ha"])
    assert r.status_code == 409 and r.json["error"] == "service_name_taken"
    other = branch(agenda, headers=agenda["hb"])
    r = agenda["client"].post(S, json={"name": "X", "duration_minutes": 30, "price": "1", "branch_ids": [other["id"]]},
                              headers=agenda["ha"])
    assert r.status_code == 404 and r.json["error"] == "branch_not_found"


def test_service_update_replaces_lists_and_variants(agenda):
    c, h = agenda["client"], agenda["ha"]
    b1, b2 = branch(agenda), branch(agenda, "Norte")
    svc = service(agenda, branch_ids=[b1["id"]], resources=[{"resource_type": "chair"}],
                  variants=[{"name": "Corto", "duration_minutes": 30, "price": "200"},
                            {"name": "Largo", "duration_minutes": 60, "price": "300"}])
    keep = next(v for v in svc["variants"] if v["name"] == "Largo")
    r = c.patch(f"{S}/{svc['id']}", json={
        "branch_ids": [b2["id"]], "resources": [{"resource_type": "room", "quantity": 2}],
        "variants": [{"id": keep["id"], "name": "Largo", "duration_minutes": 75, "price": "350"},
                     {"name": "Corto", "duration_minutes": 25, "price": "180"}]}, headers=h)
    assert r.status_code == 200, r.get_json()
    data = r.json
    assert data["branch_ids"] == [b2["id"]]
    assert data["resources"] == [{"resource_type": "room", "quantity": 2}]
    names = {v["name"]: v for v in data["variants"]}
    assert names["Largo"]["id"] == keep["id"] and names["Largo"]["duration_minutes"] == 75
    assert names["Corto"]["duration_minutes"] == 25
    r = c.patch(f"{S}/{svc['id']}", json={"variants": [{"id": 999999, "name": "X", "duration_minutes": 30,
                                                         "price": "1"}]}, headers=h)
    assert r.status_code == 404 and r.json["error"] == "variant_not_found"
    # Desactivar no borra; ya no aparece en la lista por defecto.
    assert c.patch(f"{S}/{svc['id']}", json={"status": "inactive"}, headers=h).json["status"] == "inactive"
    assert c.get(S, headers=h).json["items"] == []
    assert len(c.get(f"{S}?include_inactive=true", headers=h).json["items"]) == 1
    assert len(audits(agenda, "agenda.service.deactivated")) == 1
    # Aislamiento.
    assert c.get(f"{S}/{svc['id']}", headers=agenda["hb"]).status_code == 404
    assert c.patch(f"{S}/{svc['id']}", json={"name": "Robado"}, headers=agenda["hb"]).status_code == 404


def test_fixed_deposit_capped_by_cheapest_active_option(agenda):
    svc = service(agenda, deposit_type="fixed", deposit_value="100",
                  variants=[{"name": "Niño", "duration_minutes": 20, "price": "120"}])
    assert svc["deposit_amount"] == "100.00"
    r = agenda["client"].patch(f"{S}/{svc['id']}", json={"variants": [
        {"id": svc["variants"][0]["id"], "name": "Niño", "duration_minutes": 20, "price": "80"}]},
        headers=agenda["ha"])
    assert r.status_code == 422 and r.json["error"] == "deposit_exceeds_price"
    # Una variante inactiva no limita el anticipo.
    r = agenda["client"].patch(f"{S}/{svc['id']}", json={"variants": [
        {"id": svc["variants"][0]["id"], "name": "Niño", "duration_minutes": 20, "price": "80",
         "status": "inactive"}]}, headers=agenda["ha"])
    assert r.status_code == 200


# ------------------------------------------------------------------------------------------------ profesionales

def test_professional_lifecycle(agenda):
    c, h = agenda["client"], agenda["ha"]
    b1 = branch(agenda)
    svc = service(agenda)
    uid = add_member(agenda, "barbero@demo.test")
    assert {"user_id": uid, "email": "barbero@demo.test"} in c.get(f"{P}/linkable-members", headers=h).json["items"]
    pro = post(agenda, P, {"display_name": "Luis", "user_id": uid, "color": "#ff0000", "branch_ids": [b1["id"]],
                           "services": [{"service_id": svc["id"], "custom_price": "250",
                                         "custom_duration_minutes": 40}]})
    assert pro["color"] == "#FF0000" and pro["branch_ids"] == [b1["id"]]
    assert pro["services"] == [{"service_id": svc["id"], "custom_price": "250.00", "custom_duration_minutes": 40}]
    assert uid not in [m["user_id"] for m in c.get(f"{P}/linkable-members", headers=h).json["items"]]
    assert c.get(f"{S}/{svc['id']}", headers=h).json["professional_ids"] == [pro["id"]]
    assert [p["id"] for p in c.get(f"{P}?service_id={svc['id']}", headers=h).json["items"]] == [pro["id"]]
    r = c.post(P, json={"display_name": "Otro", "user_id": uid}, headers=h)
    assert r.status_code == 409 and r.json["error"] == "user_already_linked"
    r = c.post(P, json={"display_name": "luis"}, headers=h)
    assert r.status_code == 409 and r.json["error"] == "professional_name_taken"
    r = c.patch(f"{P}/{pro['id']}", json={"services": []}, headers=h)
    assert r.json["services"] == []
    assert c.patch(f"{P}/{pro['id']}", json={"status": "inactive"}, headers=h).json["status"] == "inactive"
    assert c.get(P, headers=h).json["items"] == []
    assert len(audits(agenda, "agenda.professional.created")) == 1
    assert len(audits(agenda, "agenda.professional.deactivated")) == 1
    assert c.get(f"{P}/{pro['id']}", headers=agenda["hb"]).status_code == 404


@pytest.mark.parametrize("fields,error,status", [
    ({"display_name": ""}, "required_field", 422),
    ({"color": "red"}, "invalid_color", 422),
    ({"email": "nope"}, "invalid_email", 422),
    ({"user_id": 999999}, "user_not_member", 422),
    ({"services": [{"service_id": 999999}]}, "service_not_found", 404),
    ({"services": [{"service_id": 1, "custom_duration_minutes": 7}]}, "invalid_duration", 422),
    ({"branch_ids": [999999]}, "branch_not_found", 404),
    ({"online_booking": 1}, "invalid_field", 422),
])
def test_professional_validation(agenda, fields, error, status):
    service(agenda)
    r = agenda["client"].post(P, json={"display_name": "Ana", **fields}, headers=agenda["ha"])
    assert r.status_code == status, r.get_json()
    assert r.json["error"] == error


def test_inactive_member_cannot_be_linked(agenda):
    uid = add_member(agenda, "baja@demo.test", status="inactive")
    r = agenda["client"].post(P, json={"display_name": "Ana", "user_id": uid}, headers=agenda["ha"])
    assert r.status_code == 422 and r.json["error"] == "user_not_member"


def test_professional_limit_from_agenda_plan(agenda):
    c = agenda["client"]
    c.application.config["BILLING_ENFORCE_ENTITLEMENTS"] = True
    try:
        r = c.post(P, json={"display_name": "Uno"}, headers=agenda["ha"])
        assert r.status_code == 403 and r.json["reason"] == "feature_disabled"
        with c.application.app_context():
            from app.services.billing.entitlements_service import effective_plan
            plan_id, _, _ = effective_plan(agenda["a"], product="agenda")
            db.session.add(BillingPlanEntitlement(plan_id=plan_id, feature_code="agenda.professionals",
                                                  limit_value=1))
            db.session.commit()
        first = post(agenda, P, {"display_name": "Uno"})
        r = c.post(P, json={"display_name": "Dos"}, headers=agenda["ha"])
        assert r.status_code == 403 and r.json["reason"] == "limit_reached"
        c.patch(f"{P}/{first['id']}", json={"status": "inactive"}, headers=agenda["ha"])
        post(agenda, P, {"display_name": "Dos"})
        r = c.patch(f"{P}/{first['id']}", json={"status": "active"}, headers=agenda["ha"])
        assert r.status_code == 403 and r.json["reason"] == "limit_reached"
    finally:
        c.application.config["BILLING_ENFORCE_ENTITLEMENTS"] = False


# ------------------------------------------------------------------------------------------------ horario

def pro_with_branches(agenda, n=2):
    branches = [branch(agenda, f"Sucursal {i}") for i in range(n)]
    pro = post(agenda, P, {"display_name": "Luis", "branch_ids": [b["id"] for b in branches]})
    return pro, branches


def test_professional_schedule_rules(agenda):
    c, h = agenda["client"], agenda["ha"]
    pro, (b1, b2) = pro_with_branches(agenda)
    url = f"{P}/{pro['id']}/schedule"
    week = [{"branch_id": b1["id"], "weekday": 0, "opens_at": "09:00", "closes_at": "13:00"},
            {"branch_id": b2["id"], "weekday": 0, "opens_at": "15:00", "closes_at": "19:00"}]
    r = c.put(url, json={"intervals": week}, headers=h)
    assert r.status_code == 200 and len(r.json["intervals"]) == 2
    # No puede estar en dos sucursales a la vez.
    clash = week + [{"branch_id": b2["id"], "weekday": 0, "opens_at": "12:00", "closes_at": "14:00"}]
    r = c.put(url, json={"intervals": clash}, headers=h)
    assert r.status_code == 422 and r.json["error"] == "overlapping_intervals"
    b3 = branch(agenda, "No asignada")
    r = c.put(url, json={"intervals": [{"branch_id": b3["id"], "weekday": 1, "opens_at": "09:00",
                                        "closes_at": "10:00"}]}, headers=h)
    assert r.status_code == 422 and r.json["error"] == "branch_not_assigned"
    # No se quita una sucursal con horario.
    r = c.patch(f"{P}/{pro['id']}", json={"branch_ids": [b1["id"]]}, headers=h)
    assert r.status_code == 409 and r.json["error"] == "branch_has_schedule"
    assert len(audits(agenda, "agenda.professional.schedule_updated")) == 1


def test_time_off_lifecycle_and_validation(agenda):
    c, h = agenda["client"], agenda["ha"]
    pro, _ = pro_with_branches(agenda, 1)
    url = f"{P}/{pro['id']}/time-off"
    start = local_today() + timedelta(days=3)
    full = post(agenda, url, {"kind": "vacation", "starts_on": start.isoformat(),
                              "ends_on": (start + timedelta(days=4)).isoformat(), "reason": "Vacaciones"})
    assert full["all_day"] is True
    partial = post(agenda, url, {"kind": "personal", "starts_on": start.isoformat(), "starts_time": "10:00",
                                 "ends_time": "12:00"})
    assert partial["all_day"] is False and partial["ends_on"] == start.isoformat()
    assert len(c.get(url, headers=h).json["items"]) == 2
    for body, error in (({"starts_on": "x"}, "invalid_date"),
                        ({"starts_on": "2099-01-02", "ends_on": "2099-01-01"}, "invalid_date_range"),
                        ({"starts_on": "2099-01-01", "kind": "party"}, "invalid_kind"),
                        ({"starts_on": "2099-01-01", "starts_time": "12:00", "ends_time": "10:00"}, "invalid_interval"),
                        ({"starts_on": "2099-01-01", "starts_time": "12:00"}, "invalid_time")):
        r = c.post(url, json=body, headers=h)
        assert r.status_code == 422 and r.json["error"] == error, body
    assert c.delete(f"{url}/{partial['id']}", headers=h).status_code == 204
    assert c.delete(f"{url}/{partial['id']}", headers=agenda["hb"]).status_code == 404
    assert len(audits(agenda, "agenda.professional.time_off_deleted")) == 1


# ------------------------------------------------------------------------------------------------ horario efectivo

def test_interval_math():
    assert intersect([(540, 840), (960, 1200)], [(600, 1000)]) == [(600, 840), (960, 1000)]
    assert intersect([(0, 60)], [(60, 120)]) == []
    assert subtract([(540, 1080)], [(600, 660), (630, 720)]) == [(540, 600), (720, 1080)]
    assert subtract([(540, 600)], [(500, 700)]) == []


def test_effective_hours_combines_branch_schedule_and_time_off(agenda):
    c, h = agenda["client"], agenda["ha"]
    pro, (b1,) = pro_with_branches(agenda, 1)
    c.put(f"{B}/{b1['id']}/schedule", json={"intervals": [
        {"weekday": d, "opens_at": "09:00", "closes_at": "19:00"} for d in range(6)]}, headers=h)
    c.put(f"{P}/{pro['id']}/schedule", json={"intervals": [
        {"branch_id": b1["id"], "weekday": d, "opens_at": "08:00", "closes_at": "14:00"} for d in range(5)] + [
        {"branch_id": b1["id"], "weekday": d, "opens_at": "16:00", "closes_at": "21:00"} for d in range(5)]},
        headers=h)
    monday = local_today() + timedelta(days=14 - local_today().weekday())
    post(agenda, f"{P}/{pro['id']}/time-off", {"starts_on": (monday + timedelta(days=1)).isoformat(),
                                               "kind": "sick"})
    post(agenda, f"{P}/{pro['id']}/time-off", {"starts_on": (monday + timedelta(days=2)).isoformat(),
                                               "starts_time": "10:00", "ends_time": "11:00"})
    post(agenda, f"{B}/{b1['id']}/exceptions", {"starts_on": (monday + timedelta(days=3)).isoformat(),
                                                "kind": "closed"})
    r = c.get(f"{P}/{pro['id']}/hours?branch_id={b1['id']}&from={monday.isoformat()}&days=7", headers=h)
    assert r.status_code == 200, r.get_json()
    days = r.json["days"]
    assert days[0]["intervals"] == [{"opens_at": "09:00", "closes_at": "14:00"},
                                    {"opens_at": "16:00", "closes_at": "19:00"}]
    assert days[0]["reason"] == "available"
    assert days[1]["reason"] == "time_off" and days[1]["intervals"] == []
    assert days[2]["reason"] == "partial_time_off"
    assert days[2]["intervals"][:2] == [{"opens_at": "09:00", "closes_at": "10:00"},
                                        {"opens_at": "11:00", "closes_at": "14:00"}]
    assert days[3]["reason"] == "exception_closed"
    assert days[5]["reason"] == "not_scheduled"  # sábado: abre la sucursal, el profesional no trabaja
    assert days[6]["reason"] == "weekly_closed"
    # Errores.
    r = c.get(f"{P}/{pro['id']}/hours", headers=h)
    assert r.status_code == 422 and r.json["error"] == "branch_id_required"
    other = branch(agenda, "Ajena")
    r = c.get(f"{P}/{pro['id']}/hours?branch_id={other['id']}", headers=h)
    assert r.status_code == 422 and r.json["error"] == "branch_not_assigned"
    c.patch(f"{P}/{pro['id']}", json={"status": "inactive"}, headers=h)
    days = c.get(f"{P}/{pro['id']}/hours?branch_id={b1['id']}&from={monday.isoformat()}&days=2", headers=h).json["days"]
    assert {d["reason"] for d in days} == {"professional_inactive"}


def test_professional_never_deleted_by_api(agenda):
    pro = post(agenda, P, {"display_name": "Ana"})
    assert agenda["client"].delete(f"{P}/{pro['id']}", headers=agenda["ha"]).status_code == 405
    assert date.today()  # sanidad del entorno
