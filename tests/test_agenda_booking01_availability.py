"""AGENDA-BOOKING-01: motor de disponibilidad (horarios, citas, apartados, recursos, variantes, sesiones grupales,
reglas de reserva y zonas horarias) y reglas de reserva por empresa.

SQLite en memoria (fixtures existentes); nunca escribe en MySQL. Las pruebas del motor usan un ``now`` fijo.
"""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment, AgendaAppointmentResource, AgendaBookingSettings
from app.models.platform import AuditEvent
from app.services import agenda_availability_service as engine
from app.services.branch_service import BranchError
from tests.test_agenda_core01_suite import agenda_ready
from tests.test_agenda_core02_branches import drop_permission
from tests.test_billing_api import tenants  # noqa: F401  (fixture)
from tests.test_identity import client  # noqa: F401  (fixture)

B = "/api/v1/agenda/branches"
S = "/api/v1/agenda/services"
P = "/api/v1/agenda/professionals"
R = "/api/v1/agenda/resources"
A = "/api/v1/agenda/availability"
SET = "/api/v1/agenda/settings/booking"

MAZ = "America/Mazatlan"
DAY = date(2026, 12, 14)  # lunes
NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)
ALL_WEEK = range(7)


@pytest.fixture
def agenda(tenants):
    with tenants["client"].application.app_context():
        agenda_ready(tenants["a"])
        agenda_ready(tenants["b"])
    return tenants


def call(t, method, url, body=None, status=200, headers=None):
    r = getattr(t["client"], method)(url, json=body, headers=headers or t["ha"])
    assert r.status_code == status, (url, r.get_json())
    return r.json


def utc(day, hhmm, tz=MAZ):
    h, m = map(int, hhmm.split(":"))
    return datetime.combine(day, time(h, m), tzinfo=ZoneInfo(tz)).astimezone(timezone.utc).replace(tzinfo=None)


def world(t, *, tz=MAZ, branch_hours=(("09:00", "14:00"), ("16:00", "20:00")), pro_hours=(("10:00", "19:00"),),
          service=None, resources=(), pro_service=None, days=ALL_WEEK):
    """Sucursal + servicio + un profesional con horario todos los días. Devuelve los ids."""
    b = call(t, "post", B, {"name": f"Suc {tz}", "timezone": tz}, 201)
    call(t, "put", f"{B}/{b['id']}/schedule", {"intervals": [
        {"weekday": d, "opens_at": o, "closes_at": c} for d in days for o, c in branch_hours]})
    for kind, name, capacity in resources:
        call(t, "post", R, {"branch_id": b["id"], "name": name, "resource_type": kind, "capacity": capacity}, 201)
    s = call(t, "post", S, {"name": f"Corte {tz}", "duration_minutes": 30, "buffer_after_minutes": 10, "price": "200",
                            "branch_ids": [b["id"]], **(service or {})}, 201)
    p = pro(t, b["id"], s["id"], "Ana", pro_hours, pro_service, days)
    return {"branch": b["id"], "service": s["id"], "pro": p, "variants": [v["id"] for v in s.get("variants", [])]}


def pro(t, branch_id, service_id, name, hours=(("10:00", "19:00"),), link=None, days=ALL_WEEK):
    p = call(t, "post", P, {"display_name": name, "branch_ids": [branch_id],
                            "services": [{"service_id": service_id, **(link or {})}]}, 201)
    call(t, "put", f"{P}/{p['id']}/schedule", {"intervals": [
        {"branch_id": branch_id, "weekday": d, "opens_at": o, "closes_at": c} for d in days for o, c in hours]})
    return p["id"]


def run(t, w, day=DAY, now=NOW, **kw):
    with t["client"].application.app_context():
        kw.setdefault("branch_id", w["branch"])
        kw.setdefault("service_id", w["service"])
        return engine.availability(t["a"], date_from=day.isoformat(), now=now, **kw)


def starts(result, index=0):
    return [s["start_local"] for s in result["days"][index]["slots"]]


def book(t, w, start, end, *, status="confirmed", pro_id=None, service_id=None, before=0, after=10, tz=MAZ,
         day=DAY, hold=None, resource_ids=(), branch_id=None):
    with t["client"].application.app_context():
        s, e = utc(day, start, tz), utc(day, end, tz)
        appt = AgendaAppointment(tenant_id=t["a"], branch_id=branch_id or w["branch"],
                                 professional_id=pro_id or w["pro"], service_id=service_id or w["service"],
                                 status=status, start_at=s, end_at=e, occupied_from=s - timedelta(minutes=before),
                                 occupied_until=e + timedelta(minutes=after), hold_expires_at=hold)
        db.session.add(appt)
        db.session.flush()
        for rid in resource_ids:
            db.session.add(AgendaAppointmentResource(appointment_id=appt.id, resource_id=rid, tenant_id=t["a"],
                                                     occupied_from=appt.occupied_from,
                                                     occupied_until=appt.occupied_until))
        db.session.commit()
        return appt.id


def resource_ids(t, branch_id):
    return [r["id"] for r in call(t, "get", f"{R}?branch_id={branch_id}")["items"]]


# ------------------------------------------------------------------------------------------------ núcleo puro

def test_generate_starts_aligns_to_grid_and_respects_buffers():
    origin = datetime(2026, 12, 14, 7)
    working = [(origin + timedelta(hours=3, minutes=5), origin + timedelta(hours=4))]
    got = engine.generate_starts(working=working, duration=timedelta(minutes=30), before=timedelta(minutes=10),
                                 step=timedelta(minutes=15), origin=origin, earliest=None, latest=None)
    # Primer inicio alineado tal que inicio − 10 ≥ 3:05 → 3:15; último con fin ≤ 4:00 → 3:30.
    assert got == [origin + timedelta(hours=3, minutes=15), origin + timedelta(hours=3, minutes=30)]
    assert engine.generate_starts(working=working, duration=timedelta(minutes=30), before=timedelta(0),
                                  step=timedelta(minutes=15), origin=origin, earliest=None,
                                  latest=origin + timedelta(hours=3, minutes=20)) == [origin + timedelta(hours=3, minutes=15)]


# ------------------------------------------------------------------------------------------------ horarios

def test_slots_are_branch_and_professional_intersection_in_local_time(agenda):
    w = world(agenda)
    result = run(agenda, w)
    day = result["days"][0]
    assert result["timezone"] == MAZ and result["slot_interval_minutes"] == 15
    # Profesional 10–19 ∩ sucursal 9–14 / 16–20 → 10:00–13:30 y 16:00–18:30 (la limpieza puede pasar del cierre).
    assert starts(result)[0] == "10:00" and starts(result)[-1] == "18:30"
    assert "13:30" in starts(result) and "13:45" not in starts(result) and "15:00" not in starts(result)
    assert len(day["slots"]) == 15 + 11 and day["reason"] is None
    first = day["slots"][0]
    assert first["start_at"] == "2026-12-14T17:00:00Z"  # Mazatlán UTC−7
    assert first["professionals"][0]["end_local"] == "10:30" and first["professionals"][0]["price"] == "200.00"
    # 18:30 local ya es 15 de diciembre en UTC, pero se agrupa por la fecha local.
    assert day["slots"][-1]["start_at"] == "2026-12-15T01:30:00Z"


def test_buffer_before_shifts_first_start_and_interval_setting_changes_grid(agenda):
    w = world(agenda, service={"buffer_before_minutes": 15})
    assert starts(run(agenda, w))[0] == "10:15"
    call(agenda, "put", SET, {"slot_interval_minutes": 30})
    got = starts(run(agenda, w))
    assert got[0] == "10:30" and all(s.endswith((":00", ":30")) for s in got)


def test_time_off_and_closed_days_explain_empty_days(agenda):
    w = world(agenda)
    call(agenda, "post", f"{B}/{w['branch']}/exceptions", {"kind": "closed", "starts_on": "2026-12-15",
                                                          "ends_on": "2026-12-15", "reason": "Inventario"}, 201)
    call(agenda, "post", f"{P}/{w['pro']}/time-off", {"kind": "vacation", "starts_on": "2026-12-16"}, 201)
    call(agenda, "post", f"{P}/{w['pro']}/time-off", {"kind": "personal", "starts_on": "2026-12-17",
                                                     "starts_time": "11:00", "ends_time": "12:00"}, 201)
    result = run(agenda, w, days=4)
    assert [d["reason"] for d in result["days"]] == [None, "exception_closed", "no_professionals_working", None]
    partial = starts(result, 3)
    assert "10:30" in partial and "10:45" not in partial and "11:30" not in partial and "12:00" in partial


# ------------------------------------------------------------------------------------------------ ocupación

def test_appointments_block_with_their_occupied_range(agenda):
    w = world(agenda)
    book(agenda, w, "11:00", "11:30")  # ocupa 11:00–11:40
    got = starts(run(agenda, w))
    assert "10:15" in got and "11:45" in got
    for blocked in ("10:30", "10:45", "11:00", "11:15", "11:30"):
        assert blocked not in got, blocked


def test_only_blocking_statuses_and_live_holds_occupy(agenda):
    w = world(agenda)
    book(agenda, w, "10:00", "10:30", status="canceled")
    book(agenda, w, "12:00", "12:30", status="pending_payment", hold=datetime(2026, 12, 9, 23, 59))  # vencido
    book(agenda, w, "16:00", "16:30", status="pending_payment", hold=datetime(2026, 12, 10, 0, 15))  # vigente
    book(agenda, w, "17:00", "17:30", status="no_show")
    got = starts(run(agenda, w))
    assert "10:00" in got and "12:00" in got and "17:00" in got
    assert "16:00" not in got
    # Al vencer el apartado el horario vuelve a ofrecerse (aunque el cron aún no lo marque como vencido).
    assert "16:00" in starts(run(agenda, w, now=datetime(2026, 12, 10, 0, 30, tzinfo=timezone.utc)))


def test_professional_busy_in_another_branch_is_unavailable(agenda):
    w = world(agenda)
    other = call(agenda, "post", B, {"name": "Norte", "timezone": MAZ}, 201)
    book(agenda, w, "12:00", "13:00", branch_id=other["id"], after=0)
    got = starts(run(agenda, w))
    assert "12:00" not in got and "12:30" not in got and "13:00" in got


# ------------------------------------------------------------------------------------------------ recursos

def test_resources_limit_concurrent_appointments_across_professionals(agenda):
    w = world(agenda, resources=(("chair", "Silla 1", 1),), service={"resources": [{"resource_type": "chair",
                                                                                     "quantity": 1}]})
    bruno = pro(agenda, w["branch"], w["service"], "Bruno")
    chair = resource_ids(agenda, w["branch"])[0]
    book(agenda, w, "12:00", "12:30", pro_id=bruno, resource_ids=[chair])
    result = run(agenda, w)
    noon = [s for s in result["days"][0]["slots"] if s["start_local"] == "12:00"]
    assert noon == []  # Ana está libre, pero la única silla no.
    # Una segunda silla libera el horario; un recurso desactivado no cuenta.
    second = call(agenda, "post", R, {"branch_id": w["branch"], "name": "Silla 2", "resource_type": "chair"}, 201)
    assert "12:00" in starts(run(agenda, w))
    call(agenda, "patch", f"{R}/{second['id']}", {"status": "inactive"})
    assert "12:00" not in starts(run(agenda, w))


def test_resource_capacity_and_quantity(agenda):
    w = world(agenda, resources=(("room", "Sala", 2),), service={"resources": [{"resource_type": "room",
                                                                                "quantity": 1}]})
    bruno = pro(agenda, w["branch"], w["service"], "Bruno")
    carla = pro(agenda, w["branch"], w["service"], "Carla")
    room = resource_ids(agenda, w["branch"])[0]
    book(agenda, w, "12:00", "12:30", pro_id=bruno, resource_ids=[room])
    assert "12:00" in starts(run(agenda, w, professional_id=w["pro"]))  # capacidad 2: queda un lugar
    book(agenda, w, "12:00", "12:30", pro_id=carla, resource_ids=[room])
    assert "12:00" not in starts(run(agenda, w, professional_id=w["pro"]))


def test_missing_resources_make_the_day_unavailable(agenda):
    w = world(agenda, service={"resources": [{"resource_type": "station", "quantity": 2}]},
              resources=(("station", "Estación 1", 1),))
    day = run(agenda, w)["days"][0]
    assert day["slots"] == [] and day["reason"] == "resources_unavailable"


# ------------------------------------------------------------------------------------------------ duración y precio

def test_variant_and_professional_custom_duration_and_price(agenda):
    w = world(agenda, service={"variants": [{"name": "Largo", "duration_minutes": 60, "price": "320"}],
                               "deposit_type": "percent", "deposit_value": "50"},
              pro_service={"custom_duration_minutes": 45, "custom_price": "260"})
    base = run(agenda, w)["days"][0]
    first = base["slots"][0]["professionals"][0]
    assert first["duration_minutes"] == 45 and first["price"] == "260.00" and first["deposit_amount"] == "130.00"
    assert base["slots"][0]["start_local"] == "10:00" and "13:15" in starts(run(agenda, w))
    assert "13:30" not in starts(run(agenda, w))
    variant = run(agenda, w, variant_id=w["variants"][0])
    entry = variant["days"][0]["slots"][0]["professionals"][0]
    # La variante manda sobre la duración y el precio especiales del profesional.
    assert entry["duration_minutes"] == 60 and entry["price"] == "320.00" and entry["deposit_amount"] == "160.00"
    assert starts(variant)[-1] == "18:00" and "13:00" in starts(variant) and "13:15" not in starts(variant)


def test_group_sessions_offer_remaining_spots(agenda):
    w = world(agenda, service={"max_clients": 3})
    book(agenda, w, "10:00", "10:30")
    result = run(agenda, w)
    ten = result["days"][0]["slots"][0]
    assert ten["start_local"] == "10:00" and ten["professionals"][0]["spots_left"] == 2
    assert "10:15" not in starts(result)  # otro inicio choca con la sesión abierta
    book(agenda, w, "10:00", "10:30")
    book(agenda, w, "10:00", "10:30")
    assert "10:00" not in starts(run(agenda, w))


# ------------------------------------------------------------------------------------------------ reglas de reserva

def test_min_advance_max_days_and_staff_override(agenda):
    w = world(agenda)
    now = datetime(2026, 12, 14, 17, 5, tzinfo=timezone.utc)  # 10:05 local
    assert starts(run(agenda, w, now=now))[0] == "11:15"  # +60 min → 11:05 → siguiente casilla
    staff = starts(run(agenda, w, now=now, apply_policy=False))
    assert staff[0] == "10:15"  # sin reglas, pero nunca horas pasadas
    call(agenda, "put", SET, {"max_advance_days": 2, "min_advance_minutes": 0})
    result = run(agenda, w, now=now, days=4)
    assert [bool(d["slots"]) for d in result["days"]] == [True, True, True, False]
    assert result["days"][3]["reason"] == "outside_booking_window"
    assert run(agenda, w, now=now, days=4, apply_policy=False)["days"][3]["slots"]


def test_past_days_have_no_slots(agenda):
    w = world(agenda)
    day = run(agenda, w, now=datetime(2026, 12, 20, tzinfo=timezone.utc), apply_policy=False)["days"][0]
    assert day["slots"] == [] and day["reason"] == "outside_booking_window"


# ------------------------------------------------------------------------------------------------ zonas horarias

def test_daylight_saving_spring_forward_in_tijuana(agenda):
    tz = "America/Tijuana"
    w = world(agenda, tz=tz, branch_hours=(("01:00", "04:00"),), pro_hours=(("01:00", "04:00"),),
              service={"duration_minutes": 60, "buffer_after_minutes": 0})
    call(agenda, "put", SET, {"slot_interval_minutes": 60})
    result = run(agenda, w, day=date(2026, 3, 8), now=datetime(2026, 3, 1, tzinfo=timezone.utc))
    slots = result["days"][0]["slots"]
    # 01:00 PST (UTC−8) → 09:00Z; a las 02:00 se adelanta a 03:00 PDT (UTC−7). El turno dura 2 horas reales.
    assert [(s["start_at"], s["start_local"]) for s in slots] == [("2026-03-08T09:00:00Z", "01:00"),
                                                                ("2026-03-08T10:00:00Z", "03:00")]


def test_daylight_saving_fall_back_in_tijuana(agenda):
    tz = "America/Tijuana"
    w = world(agenda, tz=tz, branch_hours=(("01:00", "04:00"),), pro_hours=(("01:00", "04:00"),),
              service={"duration_minutes": 60, "buffer_after_minutes": 0})
    call(agenda, "put", SET, {"slot_interval_minutes": 60})
    slots = run(agenda, w, day=date(2026, 11, 1), now=datetime(2026, 10, 1, tzinfo=timezone.utc))["days"][0]["slots"]
    # 01:00 PDT → 08:00Z; la 01:00 se repite (PST). El turno dura 4 horas reales.
    assert [s["start_at"][11:16] for s in slots] == ["08:00", "09:00", "10:00", "11:00"]
    assert [s["start_local"] for s in slots] == ["01:00", "01:00", "02:00", "03:00"]


@pytest.mark.parametrize("tz,expected", [("America/Mexico_City", "16:00"), ("America/Cancun", "15:00"),
                                         ("America/Mazatlan", "17:00")])
def test_mexican_zones_without_daylight_saving(agenda, tz, expected):
    w = world(agenda, tz=tz)
    assert run(agenda, w)["days"][0]["slots"][0]["start_at"][11:16] == expected


# ------------------------------------------------------------------------------------------------ elegibilidad

def test_eligibility_and_configuration_errors(agenda):
    w = world(agenda)
    other = call(agenda, "post", S, {"name": "Tinte", "duration_minutes": 60, "price": "500"}, 201)
    with pytest.raises(BranchError) as exc:
        run(agenda, w, service_id=other["id"])
    assert exc.value.code == "service_not_offered_in_branch"
    call(agenda, "patch", f"{S}/{other['id']}", {"branch_ids": [w["branch"]]})
    day = run(agenda, w, service_id=other["id"])["days"][0]
    assert day["slots"] == [] and day["reason"] == "no_eligible_professionals"
    with pytest.raises(BranchError) as exc:
        run(agenda, w, service_id=other["id"], professional_id=w["pro"])
    assert exc.value.code == "professional_not_eligible"
    with pytest.raises(BranchError) as exc:
        run(agenda, w, professional_id=999999)
    assert exc.value.code == "professional_not_found"
    call(agenda, "patch", f"{S}/{other['id']}", {"status": "inactive"})
    with pytest.raises(BranchError) as exc:
        run(agenda, w, service_id=other["id"])
    assert exc.value.code == "service_inactive"


def test_online_only_filters_service_and_professionals(agenda):
    w = world(agenda)
    bruno = pro(agenda, w["branch"], w["service"], "Bruno")
    call(agenda, "patch", f"{P}/{bruno}", {"online_booking": False})
    first = run(agenda, w)["days"][0]["slots"][0]["professionals"]
    assert {p["display_name"] for p in first} == {"Ana", "Bruno"}
    online = run(agenda, w, online_only=True)["days"][0]["slots"][0]["professionals"]
    assert [p["display_name"] for p in online] == ["Ana"]
    call(agenda, "patch", f"{S}/{w['service']}", {"online_booking": False})
    with pytest.raises(BranchError) as exc:
        run(agenda, w, online_only=True)
    assert exc.value.code == "service_not_bookable_online"


def test_inactive_professional_and_branch(agenda):
    w = world(agenda)
    call(agenda, "patch", f"{P}/{w['pro']}", {"status": "inactive"})
    assert run(agenda, w)["days"][0]["reason"] == "no_eligible_professionals"
    call(agenda, "patch", f"{P}/{w['pro']}", {"status": "active"})
    call(agenda, "patch", f"{B}/{w['branch']}", {"status": "inactive"})
    assert run(agenda, w)["days"][0]["reason"] == "branch_inactive"


# ------------------------------------------------------------------------------------------------ API

def test_api_requires_access_permissions_and_validates(agenda):
    c, w = agenda["client"], world(agenda)
    q = f"{A}?branch_id={w['branch']}&service_id={w['service']}"
    r = call(agenda, "get", f"{q}&from=2030-01-07&days=3")
    assert len(r["days"]) == 3 and r["apply_policy"] is True and r["eligible_professionals"] == 1
    for url, code in ((f"{A}?service_id={w['service']}", "branch_id_required"),
                      (f"{A}?branch_id={w['branch']}", "service_id_required"),
                      (f"{q}&days=15", "invalid_days"), (f"{q}&days=x", "invalid_days"),
                      (f"{q}&apply_policy=maybe", "invalid_boolean"), (f"{q}&from=2030-02-30", "invalid_date"),
                      (f"{q}&professional_id=abc", "invalid_id")):
        r = c.get(url, headers=agenda["ha"])
        assert r.status_code == 422 and r.json["error"] == code, (url, r.json)
    # Otra empresa no ve la sucursal ni el servicio.
    r = c.get(q, headers=agenda["hb"])
    assert r.status_code == 404 and r.json["error"] == "branch_not_found"
    drop_permission(agenda, "agenda.read")
    assert c.get(q, headers=agenda["ha"]).status_code == 403


def test_api_requires_app_access(tenants):
    r = tenants["client"].get(f"{A}?branch_id=1&service_id=1", headers=tenants["ha"])
    assert r.status_code == 403 and r.json["error"] == "app_access_denied"


def test_booking_settings_defaults_validation_and_audit(agenda):
    c = agenda["client"]
    assert call(agenda, "get", SET) == engine.DEFAULT_SETTINGS
    for body in ({"slot_interval_minutes": 7}, {"slot_interval_minutes": 0}, {"min_advance_minutes": -1},
                 {"max_advance_days": 366}, {"max_advance_days": True}, {"color": 1}, {}, None):
        r = c.put(SET, json=body, headers=agenda["ha"])
        assert r.status_code == 422, body
    saved = call(agenda, "put", SET, {"slot_interval_minutes": 30, "max_advance_days": 90})
    assert saved == {"slot_interval_minutes": 30, "min_advance_minutes": 60, "max_advance_days": 90}
    assert call(agenda, "get", SET) == saved
    assert call(agenda, "get", SET, headers=agenda["hb"]) == engine.DEFAULT_SETTINGS  # por empresa
    with c.application.app_context():
        event = db.session.scalar(select(AuditEvent).where(AuditEvent.action == "agenda.booking_settings.updated"))
        assert event is not None and db.session.get(AgendaBookingSettings, agenda["a"]).updated_by is not None
    drop_permission(agenda, "agenda.settings.manage")
    assert c.put(SET, json={"max_advance_days": 10}, headers=agenda["ha"]).status_code == 403
    assert c.get(SET, headers=agenda["ha"]).status_code == 200
