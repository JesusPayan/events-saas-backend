"""AGENDA-CORE-02: sucursales, horario semanal, excepciones, horario efectivo y recursos de EasiAcc Agenda.

SQLite en memoria (fixtures existentes); nunca escribe en MySQL.
"""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models.billing import BillingPlanEntitlement
from app.models.branches import Branch, BranchSchedule
from app.models.identity import Permission, Role, RolePermission
from app.models.platform import AuditEvent
from tests.test_agenda_core01_suite import agenda_ready, set_flag
from tests.test_billing_api import tenants  # noqa: F401  (fixture)
from tests.test_identity import client  # noqa: F401  (fixture)

B = "/api/v1/agenda/branches"
R = "/api/v1/agenda/resources"


@pytest.fixture
def agenda(tenants):
    """Ambas empresas con Agenda habilitada (bandera + suscripción de prueba)."""
    with tenants["client"].application.app_context():
        agenda_ready(tenants["a"])
        agenda_ready(tenants["b"])
    return tenants


def make_branch(t, headers=None, **fields):
    payload = {"name": "Centro", **fields}
    r = t["client"].post(B, json=payload, headers=headers or t["ha"])
    assert r.status_code == 201, r.get_json()
    return r.json


def audits(t, action):
    with t["client"].application.app_context():
        return db.session.scalars(select(AuditEvent).where(AuditEvent.action == action)).all()


def drop_permission(t, code):
    with t["client"].application.app_context():
        role = db.session.scalar(select(Role).where(Role.tenant_id == t["a"], Role.name == "owner"))
        perm = db.session.scalar(select(Permission).where(Permission.code == code))
        db.session.delete(db.session.get(RolePermission, (role.id, perm.id)))
        db.session.commit()


def local_today(tz="America/Mazatlan"):
    return datetime.now(timezone.utc).astimezone(ZoneInfo(tz)).date()


# ------------------------------------------------------------------------------------------------ acceso

def test_requires_agenda_access(tenants):
    c = tenants["client"]
    r = c.get(B, headers=tenants["ha"])
    assert r.status_code == 403 and r.json["error"] == "app_access_denied" and r.json["reason"] == "app_unavailable"
    with c.application.app_context():
        set_flag(True)
    r = c.post(B, json={"name": "X"}, headers=tenants["ha"])
    assert r.status_code == 403 and r.json["reason"] == "not_subscribed"
    assert c.get(R, headers=tenants["ha"]).status_code == 403


def test_requires_authentication(client):
    assert client.get(B, headers={"X-Tenant-ID": "1"}).status_code == 401


def test_manage_permissions(agenda):
    branch = make_branch(agenda)
    drop_permission(agenda, "agenda.branches.manage")
    drop_permission(agenda, "agenda.resources.manage")
    c, h = agenda["client"], agenda["ha"]
    assert c.get(B, headers=h).status_code == 200
    for method, url, body in (
        ("post", B, {"name": "Otra"}),
        ("patch", f"{B}/{branch['id']}", {"name": "Otra"}),
        ("put", f"{B}/{branch['id']}/schedule", {"intervals": []}),
        ("post", f"{B}/{branch['id']}/exceptions", {"starts_on": "2099-01-01", "kind": "closed"}),
        ("post", R, {"branch_id": branch["id"], "name": "Cabina"}),
    ):
        r = getattr(c, method)(url, json=body, headers=h)
        assert r.status_code == 403 and r.json["error"] == "forbidden", (method, url)


# ------------------------------------------------------------------------------------------------ sucursales

def test_create_branch_defaults_and_audit(agenda):
    data = make_branch(agenda, name="  Sucursal   Centro Histórico ", phone="669 123 4567", email="Centro@Demo.MX",
                       city="Mazatlán", latitude=23.2494, longitude="-106.4111")
    assert data["name"] == "Sucursal Centro Histórico"
    assert data["slug"] == "sucursal-centro-historico"
    assert data["timezone"] == "America/Mazatlan"  # zona de la empresa
    assert data["status"] == "active" and data["country"] == "MX"
    assert data["email"] == "centro@demo.mx"
    assert data["latitude"] == pytest.approx(23.2494) and data["longitude"] == pytest.approx(-106.4111)
    assert data["schedule"] == []
    events = audits(agenda, "agenda.branch.created")
    assert len(events) == 1 and events[0].tenant_id == agenda["a"]


def test_slug_is_unique_per_tenant_and_name_unique(agenda):
    first = make_branch(agenda, name="Norte")
    r = agenda["client"].post(B, json={"name": "norte"}, headers=agenda["ha"])
    assert r.status_code == 409 and r.json["error"] == "branch_name_taken"
    second = make_branch(agenda, name="Norte!")
    assert first["slug"] == "norte" and second["slug"] == "norte-2"
    # Otra empresa puede usar el mismo nombre y slug.
    other = make_branch(agenda, headers=agenda["hb"], name="Norte")
    assert other["slug"] == "norte"
    r = agenda["client"].patch(f"{B}/{second['id']}", json={"slug": "norte"}, headers=agenda["ha"])
    assert r.status_code == 409 and r.json["error"] == "slug_taken"


@pytest.mark.parametrize("payload,error", [
    ({}, "required_field"),
    ({"name": ""}, "required_field"),
    ({"name": "A" * 121}, "field_too_long"),
    ({"name": "X", "timezone": "Mars/Base"}, "invalid_timezone"),
    ({"name": "X", "email": "no-es-correo"}, "invalid_email"),
    ({"name": "X", "phone": "abc"}, "invalid_phone"),
    ({"name": "X", "latitude": 91, "longitude": 0}, "invalid_coordinates"),
    ({"name": "X", "latitude": 20}, "invalid_coordinates"),
    ({"name": "X", "latitude": "NaN", "longitude": 1}, "invalid_coordinates"),
    ({"name": "X", "slug": "Con Espacios"}, "invalid_slug"),
    ({"name": "X", "status": "deleted"}, "invalid_status"),
    ({"name": "X", "country": "Mexico"}, "invalid_country"),
    ({"name": "X", "tenant_id": 2}, "invalid_fields"),
])
def test_branch_validation(agenda, payload, error):
    r = agenda["client"].post(B, json=payload, headers=agenda["ha"])
    assert r.status_code == 422, r.get_json()
    assert r.json["error"] == error


def test_tenant_isolation(agenda):
    branch = make_branch(agenda)
    c, hb = agenda["client"], agenda["hb"]
    assert c.get(f"{B}/{branch['id']}", headers=hb).status_code == 404
    assert c.patch(f"{B}/{branch['id']}", json={"name": "Robada"}, headers=hb).status_code == 404
    assert c.put(f"{B}/{branch['id']}/schedule", json={"intervals": []}, headers=hb).status_code == 404
    assert c.get(f"{B}/{branch['id']}/hours", headers=hb).status_code == 404
    r = c.post(R, json={"branch_id": branch["id"], "name": "Cabina"}, headers=hb)
    assert r.status_code == 404 and r.json["error"] == "branch_not_found"
    assert c.get(B, headers=hb).json["items"] == []


def test_deactivate_and_reactivate_branch(agenda):
    branch = make_branch(agenda)
    c, h = agenda["client"], agenda["ha"]
    r = c.patch(f"{B}/{branch['id']}", json={"status": "inactive"}, headers=h)
    assert r.status_code == 200 and r.json["status"] == "inactive"
    assert c.get(B, headers=h).json["items"] == []
    assert [b["id"] for b in c.get(f"{B}?include_inactive=true", headers=h).json["items"]] == [branch["id"]]
    assert len(audits(agenda, "agenda.branch.deactivated")) == 1
    r = c.post(R, json={"branch_id": branch["id"], "name": "Silla"}, headers=h)
    assert r.status_code == 409 and r.json["error"] == "branch_inactive"
    assert c.patch(f"{B}/{branch['id']}", json={"status": "active"}, headers=h).json["status"] == "active"
    assert len(audits(agenda, "agenda.branch.activated")) == 1


def test_branch_limit_from_agenda_plan(agenda):
    c = agenda["client"]
    c.application.config["BILLING_ENFORCE_ENTITLEMENTS"] = True
    try:
        # Plan de Agenda sin el derecho agenda.branches: no se pueden crear sucursales.
        r = c.post(B, json={"name": "Uno"}, headers=agenda["ha"])
        assert r.status_code == 403 and r.json["error"] == "billing_entitlement_denied"
        assert r.json["reason"] == "feature_disabled"
        with c.application.app_context():
            from app.services.billing.entitlements_service import effective_plan
            plan_id, _, _ = effective_plan(agenda["a"], product="agenda")
            db.session.add(BillingPlanEntitlement(plan_id=plan_id, feature_code="agenda.branches", limit_value=1))
            db.session.commit()
        first = make_branch(agenda, name="Uno")
        r = c.post(B, json={"name": "Dos"}, headers=agenda["ha"])
        assert r.status_code == 403 and r.json["reason"] == "limit_reached" and r.json["used"] == 1
        # Desactivar libera el cupo; reactivar con el cupo lleno se rechaza.
        c.patch(f"{B}/{first['id']}", json={"status": "inactive"}, headers=agenda["ha"])
        make_branch(agenda, name="Dos")
        r = c.patch(f"{B}/{first['id']}", json={"status": "active"}, headers=agenda["ha"])
        assert r.status_code == 403 and r.json["reason"] == "limit_reached"
    finally:
        c.application.config["BILLING_ENFORCE_ENTITLEMENTS"] = False


# ------------------------------------------------------------------------------------------------ horario

WEEK = [
    {"weekday": 0, "opens_at": "09:00", "closes_at": "14:00"},
    {"weekday": 0, "opens_at": "16:00", "closes_at": "20:00"},
    {"weekday": 5, "opens_at": "10:00", "closes_at": "15:00"},
]


def test_schedule_replace_and_audit(agenda):
    branch = make_branch(agenda)
    c, h = agenda["client"], agenda["ha"]
    url = f"{B}/{branch['id']}/schedule"
    r = c.put(url, json={"intervals": list(reversed(WEEK))}, headers=h)
    assert r.status_code == 200 and r.json["intervals"] == WEEK
    assert c.get(f"{B}/{branch['id']}", headers=h).json["schedule"] == WEEK
    # Mismo horario: no genera auditoría nueva.
    c.put(url, json={"intervals": WEEK}, headers=h)
    assert len(audits(agenda, "agenda.branch.schedule_updated")) == 1
    r = c.put(url, json={"intervals": []}, headers=h)
    assert r.json["intervals"] == []
    with c.application.app_context():
        assert db.session.scalars(select(BranchSchedule)).all() == []


@pytest.mark.parametrize("intervals,error", [
    ([{"weekday": 7, "opens_at": "09:00", "closes_at": "10:00"}], "invalid_weekday"),
    ([{"weekday": True, "opens_at": "09:00", "closes_at": "10:00"}], "invalid_weekday"),
    ([{"weekday": 1, "opens_at": "9:00", "closes_at": "10:00"}], "invalid_time"),
    ([{"weekday": 1, "opens_at": "24:00", "closes_at": "23:00"}], "invalid_time"),
    ([{"weekday": 1, "opens_at": "22:00", "closes_at": "02:00"}], "invalid_interval"),
    ([{"weekday": 1, "opens_at": "10:00", "closes_at": "10:00"}], "invalid_interval"),
    ([{"weekday": 1, "opens_at": "09:00", "closes_at": "13:00"},
      {"weekday": 1, "opens_at": "12:00", "closes_at": "18:00"}], "overlapping_intervals"),
    ([{"weekday": 1, "opens_at": f"{h:02d}:00", "closes_at": f"{h:02d}:30"} for h in range(7)], "too_many_intervals"),
    ([{"weekday": 1, "opens_at": "09:00"}], "invalid_interval"),
])
def test_schedule_validation(agenda, intervals, error):
    branch = make_branch(agenda)
    r = agenda["client"].put(f"{B}/{branch['id']}/schedule", json={"intervals": intervals}, headers=agenda["ha"])
    assert r.status_code == 422 and r.json["error"] == error


def test_adjacent_intervals_allowed(agenda):
    branch = make_branch(agenda)
    intervals = [{"weekday": 2, "opens_at": "09:00", "closes_at": "12:00"},
                 {"weekday": 2, "opens_at": "12:00", "closes_at": "18:00"}]
    r = agenda["client"].put(f"{B}/{branch['id']}/schedule", json={"intervals": intervals}, headers=agenda["ha"])
    assert r.status_code == 200


# ------------------------------------------------------------------------------------------------ excepciones

def test_exceptions_lifecycle(agenda):
    branch = make_branch(agenda)
    c, h = agenda["client"], agenda["ha"]
    url = f"{B}/{branch['id']}/exceptions"
    start = local_today() + timedelta(days=10)
    r = c.post(url, json={"starts_on": start.isoformat(), "ends_on": (start + timedelta(days=2)).isoformat(),
                          "kind": "closed", "reason": "Vacaciones"}, headers=h)
    assert r.status_code == 201, r.get_json()
    closed = r.json
    r = c.post(url, json={"starts_on": (start + timedelta(days=2)).isoformat(), "kind": "special_hours",
                          "opens_at": "10:00", "closes_at": "13:00"}, headers=h)
    assert r.status_code == 409 and r.json["error"] == "exception_overlap"
    special_day = start + timedelta(days=5)
    r = c.post(url, json={"starts_on": special_day.isoformat(), "kind": "special_hours",
                          "opens_at": "10:00", "closes_at": "13:00"}, headers=h)
    assert r.status_code == 201 and r.json["ends_on"] == special_day.isoformat()
    listed = c.get(f"{url}?from={special_day.isoformat()}", headers=h).json["items"]
    assert [e["kind"] for e in listed] == ["special_hours"]
    assert c.delete(f"{url}/{closed['id']}", headers=h).status_code == 204
    assert c.delete(f"{url}/{closed['id']}", headers=h).status_code == 404
    assert len(audits(agenda, "agenda.branch.exception_created")) == 2
    assert len(audits(agenda, "agenda.branch.exception_deleted")) == 1
    # Otra empresa no puede borrarla.
    assert c.delete(f"{url}/{r.json['id']}", headers=agenda["hb"]).status_code == 404


@pytest.mark.parametrize("payload,error", [
    ({"kind": "closed"}, "invalid_date"),
    ({"starts_on": "2099-13-01", "kind": "closed"}, "invalid_date"),
    ({"starts_on": "2099-01-05", "ends_on": "2099-01-01", "kind": "closed"}, "invalid_date_range"),
    ({"starts_on": "2099-01-01", "ends_on": "2100-06-01", "kind": "closed"}, "date_range_too_long"),
    ({"starts_on": "2099-01-01", "kind": "vacation"}, "invalid_kind"),
    ({"starts_on": "2099-01-01", "kind": "special_hours"}, "invalid_time"),
    ({"starts_on": "2099-01-01", "kind": "special_hours", "opens_at": "13:00", "closes_at": "10:00"},
     "invalid_interval"),
    ({"starts_on": "2099-01-01", "kind": "closed", "opens_at": "10:00"}, "hours_not_allowed"),
    ({"starts_on": "2000-01-01", "kind": "closed"}, "exception_in_past"),
    ({"starts_on": "2099-01-01", "kind": "closed", "reason": "x" * 201}, "field_too_long"),
])
def test_exception_validation(agenda, payload, error):
    branch = make_branch(agenda)
    r = agenda["client"].post(f"{B}/{branch['id']}/exceptions", json=payload, headers=agenda["ha"])
    assert r.status_code == 422 and r.json["error"] == error


# ------------------------------------------------------------------------------------------------ horario efectivo

def test_effective_hours_applies_exceptions(agenda):
    branch = make_branch(agenda)
    c, h = agenda["client"], agenda["ha"]
    week = [{"weekday": d, "opens_at": "09:00", "closes_at": "18:00"} for d in range(6)]  # lunes a sábado
    c.put(f"{B}/{branch['id']}/schedule", json={"intervals": week}, headers=h)
    monday = local_today() + timedelta(days=7 - local_today().weekday() + 7)  # lunes dentro de 8–14 días
    c.post(f"{B}/{branch['id']}/exceptions", json={"starts_on": monday.isoformat(), "kind": "closed",
                                                   "reason": "Festivo"}, headers=h)
    tuesday = monday + timedelta(days=1)
    c.post(f"{B}/{branch['id']}/exceptions", json={"starts_on": tuesday.isoformat(), "kind": "special_hours",
                                                   "opens_at": "10:00", "closes_at": "14:00"}, headers=h)
    r = c.get(f"{B}/{branch['id']}/hours?from={monday.isoformat()}&days=7", headers=h)
    assert r.status_code == 200 and r.json["timezone"] == "America/Mazatlan"
    days = r.json["days"]
    assert [d["source"] for d in days] == ["exception_closed", "exception_special_hours", "weekly", "weekly",
                                           "weekly", "weekly", "weekly_closed"]
    assert days[0]["open"] is False and days[0]["reason"] == "Festivo"
    assert days[1]["intervals"] == [{"opens_at": "10:00", "closes_at": "14:00"}]
    assert days[2]["intervals"] == [{"opens_at": "09:00", "closes_at": "18:00"}]
    assert days[6]["open"] is False
    # Sucursal inactiva: ningún día abre.
    c.patch(f"{B}/{branch['id']}", json={"status": "inactive"}, headers=h)
    days = c.get(f"{B}/{branch['id']}/hours?from={monday.isoformat()}&days=3", headers=h).json["days"]
    assert {d["source"] for d in days} == {"branch_inactive"}


def test_effective_hours_defaults_to_local_today_and_validates(agenda):
    branch = make_branch(agenda, timezone="Asia/Tokyo")
    c, h = agenda["client"], agenda["ha"]
    r = c.get(f"{B}/{branch['id']}/hours", headers=h)
    assert r.status_code == 200 and len(r.json["days"]) == 14
    assert r.json["days"][0]["date"] == local_today("Asia/Tokyo").isoformat()
    for query, error in (("days=0", "invalid_days"), ("days=63", "invalid_days"), ("days=x", "invalid_days"),
                         ("from=ayer", "invalid_date")):
        r = c.get(f"{B}/{branch['id']}/hours?{query}", headers=h)
        assert r.status_code == 422 and r.json["error"] == error, query


def test_branch_schedule_rejects_db_level_invalid_ranges(agenda):
    """La restricción de la base respalda la validación del servicio."""
    from sqlalchemy.exc import IntegrityError
    from datetime import time
    branch = make_branch(agenda)
    with agenda["client"].application.app_context():
        db.session.add(BranchSchedule(tenant_id=agenda["a"], branch_id=branch["id"], weekday=1,
                                      opens_at=time(10), closes_at=time(9)))
        with pytest.raises(IntegrityError):
            db.session.flush()
        db.session.rollback()


# ------------------------------------------------------------------------------------------------ recursos

def test_resources_lifecycle(agenda):
    branch = make_branch(agenda)
    other = make_branch(agenda, name="Norte")
    c, h = agenda["client"], agenda["ha"]
    r = c.post(R, json={"branch_id": branch["id"], "name": "Cabina 1", "resource_type": "room", "capacity": 2},
               headers=h)
    assert r.status_code == 201, r.get_json()
    cabin = r.json
    assert cabin["capacity"] == 2 and cabin["status"] == "active"
    # Mismo nombre en otra sucursal: permitido; en la misma: no.
    assert c.post(R, json={"branch_id": other["id"], "name": "Cabina 1"}, headers=h).status_code == 201
    r = c.post(R, json={"branch_id": branch["id"], "name": "cabina 1"}, headers=h)
    assert r.status_code == 409 and r.json["error"] == "resource_name_taken"
    listed = c.get(f"{R}?branch_id={branch['id']}", headers=h).json
    assert [x["id"] for x in listed["items"]] == [cabin["id"]] and "room" in listed["types"]
    r = c.patch(f"{R}/{cabin['id']}", json={"branch_id": other["id"]}, headers=h)
    assert r.status_code == 422 and r.json["error"] == "branch_change_not_allowed"
    r = c.patch(f"{R}/{cabin['id']}", json={"status": "inactive", "notes": "En mantenimiento"}, headers=h)
    assert r.status_code == 200 and r.json["status"] == "inactive"
    assert cabin["id"] not in [x["id"] for x in c.get(R, headers=h).json["items"]]
    # No se reactiva si la sucursal está inactiva.
    c.patch(f"{B}/{branch['id']}", json={"status": "inactive"}, headers=h)
    r = c.patch(f"{R}/{cabin['id']}", json={"status": "active"}, headers=h)
    assert r.status_code == 409 and r.json["error"] == "branch_inactive"
    assert len(audits(agenda, "agenda.resource.created")) == 2
    assert len(audits(agenda, "agenda.resource.updated")) == 1
    # Aislamiento.
    assert c.get(f"{R}/{cabin['id']}", headers=agenda["hb"]).status_code == 404
    assert c.patch(f"{R}/{cabin['id']}", json={"name": "X"}, headers=agenda["hb"]).status_code == 404


@pytest.mark.parametrize("payload,error", [
    ({"branch_id": None}, "required_field"),  # sin branch_id
    ({"branch_id": "1"}, "required_field"),
    ({"name": ""}, "required_field"),
    ({"name": "C" * 121}, "field_too_long"),
    ({"resource_type": "spaceship"}, "invalid_resource_type"),
    ({"capacity": 0}, "invalid_capacity"),
    ({"capacity": 101}, "invalid_capacity"),
    ({"capacity": True}, "invalid_capacity"),
    ({"tenant_id": 9}, "invalid_fields"),
])
def test_resource_validation(agenda, payload, error):
    branch = make_branch(agenda)
    body = {"branch_id": branch["id"], "name": "Cabina", **payload}
    if "branch_id" in payload and payload["branch_id"] is None:
        body.pop("branch_id")
    r = agenda["client"].post(R, json=body, headers=agenda["ha"])
    assert r.status_code == 422, r.get_json()
    assert r.json["error"] == error


def test_resource_list_rejects_bad_branch_filter(agenda):
    r = agenda["client"].get(f"{R}?branch_id=abc", headers=agenda["ha"])
    assert r.status_code == 422 and r.json["error"] == "invalid_branch_id"
    assert agenda["client"].get(f"{R}?branch_id=999999", headers=agenda["ha"]).status_code == 404


def test_branch_rows_never_deleted_by_api(agenda):
    branch = make_branch(agenda)
    c = agenda["client"]
    assert c.delete(f"{B}/{branch['id']}", headers=agenda["ha"]).status_code == 405
    with c.application.app_context():
        assert db.session.get(Branch, branch["id"]) is not None
