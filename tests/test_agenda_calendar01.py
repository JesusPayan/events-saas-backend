"""AGENDA-CALENDAR-01: vista de calendario, bloqueos de agenda (profesional y recurso) y walk-ins.

SQLite en memoria. La carrera bloqueo ↔ reserva contra MySQL está en
``tests/integration/test_agenda_booking_concurrency.py``.
"""
from datetime import date, timedelta, timezone

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models.platform import AuditEvent
from app.services import agenda_booking_service as booking
from tests.test_agenda_booking01_availability import (  # noqa: F401  (fixtures y ayudas)
    P, agenda, call, client, pro, resource_ids, tenants, utc, world,
)
from tests.test_agenda_booking02_appointments import AP, DAY, at, book, history, slots
from tests.test_agenda_core02_branches import drop_permission

CAL = "/api/v1/agenda/calendar"
BL = "/api/v1/agenda/blocks"
WI = "/api/v1/agenda/appointments/walk-in"


def block(t, w, start, end, code=201, day=DAY, **extra):
    data = {"branch_id": w["branch"], "starts_at": at(start, day), "ends_at": at(end, day), **extra}
    if "resource_id" not in extra and "professional_id" not in extra:
        data["professional_id"] = w["pro"]
    return call(t, "post", BL, data, code)


def cal(t, w, frm=DAY, to=None, code=200, **params):
    q = f"{CAL}?branch_id={w['branch']}&from={frm.isoformat()}" + (f"&to={to.isoformat()}" if to else "")
    q += "".join(f"&{k}={v}" for k, v in params.items())
    return call(t, "get", q, None, code)


@pytest.fixture
def frozen(monkeypatch):
    """«Ahora» fijo para los walk-ins: lunes 7 de enero de 2030, 10:07 en Mazatlán."""
    fixed = utc(DAY, "10:07") + timedelta(seconds=42)
    monkeypatch.setattr(booking, "_now", lambda now=None: (now.astimezone(timezone.utc).replace(tzinfo=None)
                                                            if now else fixed))
    return fixed


# ------------------------------------------------------------------------------------------------ vista

def test_calendar_view_returns_people_resources_appointments_and_hours(agenda):
    w = world(agenda, resources=(("chair", "Silla 1", 1),),
              service={"resources": [{"resource_type": "chair", "quantity": 1}]})
    chair = resource_ids(agenda, w["branch"])[0]
    a = book(agenda, w, "10:00")
    canceled = book(agenda, w, "12:00")
    call(agenda, "post", f"{AP}/{canceled['id']}/cancel", {"reason": "Cliente avisó"})
    b = block(agenda, w, "15:00", "15:30", reason="Comida")

    view = cal(agenda, w, DAY, DAY + timedelta(days=6))
    assert view["timezone"] == "America/Mazatlan" and view["slot_interval_minutes"] == 15
    assert [p["id"] for p in view["professionals"]] == [w["pro"]]
    assert [r["id"] for r in view["resources"]] == [chair]
    assert [x["id"] for x in view["appointments"]] == [a["id"]]  # la cancelada no se pinta
    assert view["appointments"][0]["resource_ids"] == [chair] and view["appointments"][0]["can_move"] is True
    assert [x["id"] for x in view["blocks"]] == [b["id"]] and view["blocks"][0]["start_local"] == "15:00"
    assert view["hours"]["branch"][DAY.isoformat()][0] == {"opens_at": "09:00", "closes_at": "14:00"}
    assert view["hours"]["professionals"][str(w["pro"])][DAY.isoformat()]

    with_canceled = cal(agenda, w, DAY, DAY, include_canceled="true")
    assert {x["id"] for x in with_canceled["appointments"]} == {a["id"], canceled["id"]}
    month = cal(agenda, w, date(2030, 1, 1), date(2030, 2, 11))  # 42 días: sin horario efectivo
    assert month["hours"] is None and len(month["appointments"]) == 1


def test_calendar_view_validation_and_isolation(agenda):
    w = world(agenda)
    assert cal(agenda, w, DAY, DAY + timedelta(days=42), 422)["error"] == "date_range_too_long"
    assert cal(agenda, w, DAY, DAY - timedelta(days=1), 422)["error"] == "invalid_date_range"
    assert cal(agenda, w, DAY, None, 422, include_canceled="maybe")["error"] == "invalid_boolean"
    r = agenda["client"].get(f"{CAL}?branch_id={w['branch']}", headers=agenda["hb"])
    assert r.status_code == 404  # la sucursal es de otra empresa


# ------------------------------------------------------------------------------------------------ bloqueos

def test_professional_block_removes_slots_and_rejects_bookings_until_removed(agenda):
    w = world(agenda)
    assert "12:00" in slots(agenda, w)
    b = block(agenda, w, "12:00", "13:00", reason="Junta")
    assert b["professional_id"] == w["pro"] and b["reason"] == "Junta"
    free = slots(agenda, w)
    assert "12:00" not in free and "11:30" not in free  # 11:30 + 30 min + 10 de limpieza toca el bloqueo
    assert "13:00" in free
    assert book(agenda, w, "12:00", code=409)["error"] == "slot_unavailable"
    call(agenda, "delete", f"{BL}/{b['id']}", None, 204)
    assert "12:00" in slots(agenda, w)
    assert call(agenda, "delete", f"{BL}/{b['id']}", None, 404)["error"] == "block_not_found"
    with agenda["client"].application.app_context():
        actions = [e.action for e in db.session.scalars(select(AuditEvent).where(
            AuditEvent.target_type == "agenda_calendar_block").order_by(AuditEvent.id))]
    assert actions == ["agenda.block.created", "agenda.block.deleted"]


def test_resource_block_takes_the_whole_resource(agenda):
    w = world(agenda, resources=(("room", "Sala", 3),),
              service={"resources": [{"resource_type": "room", "quantity": 1}]})
    room = resource_ids(agenda, w["branch"])[0]
    block(agenda, w, "11:00", "12:00", resource_id=room)
    free = slots(agenda, w)
    assert "11:00" not in free and "12:00" in free  # capacidad 3, pero el bloqueo la ocupa completa
    assert book(agenda, w, "11:00", code=409)["error"] == "slot_unavailable"


def test_block_cannot_overlap_active_appointments(agenda):
    w = world(agenda)
    a = book(agenda, w, "10:00")
    r = block(agenda, w, "10:30", "11:00", 409)  # la limpieza de la cita llega a 10:40
    assert r["error"] == "block_overlaps_appointments" and r["appointment_ids"] == [a["id"]]
    call(agenda, "post", f"{AP}/{a['id']}/cancel", {"reason": "Ya no viene"})
    block(agenda, w, "10:30", "11:00")


def test_block_validation(agenda):
    w = world(agenda)
    other_branch = call(agenda, "post", "/api/v1/agenda/branches", {"name": "Norte"}, 201)["id"]
    base = {"branch_id": w["branch"], "starts_at": at("12:00"), "ends_at": at("13:00")}
    cases = [
        ({**base}, 422, "block_target_required"),
        ({**base, "professional_id": w["pro"], "resource_id": 1}, 422, "block_target_required"),
        ({**base, "professional_id": w["pro"], "starts_at": "2030-01-07T12:00:00"}, 422, "invalid_datetime"),
        ({**base, "professional_id": w["pro"], "starts_at": "2030-01-07T12:00:30Z"}, 422, "invalid_datetime"),
        ({**base, "professional_id": w["pro"], "ends_at": at("12:00")}, 422, "invalid_date_range"),
        ({**base, "professional_id": w["pro"], "ends_at": at("12:00", DAY + timedelta(days=32))}, 422,
         "block_too_long"),
        ({**base, "branch_id": other_branch, "professional_id": w["pro"]}, 422, "branch_not_assigned"),
        ({**base, "professional_id": 999999}, 404, "professional_not_found"),
        ({**base, "resource_id": 999999}, 404, "resource_not_found"),
        ({**base, "professional_id": w["pro"], "color": "red"}, 422, "invalid_fields"),
    ]
    for payload, status, error in cases:
        assert call(agenda, "post", BL, payload, status)["error"] == error, payload
    listed = call(agenda, "get", f"{BL}?branch_id={w['branch']}&from={DAY.isoformat()}")
    assert listed["items"] == []


def test_reschedule_respects_blocks(agenda):
    w = world(agenda)
    a = book(agenda, w, "10:00")
    block(agenda, w, "15:00", "16:00")
    r = call(agenda, "post", f"{AP}/{a['id']}/reschedule", {"start_at": at("15:00")}, 409)
    assert r["error"] == "slot_unavailable"
    moved = call(agenda, "post", f"{AP}/{a['id']}/reschedule", {"start_at": at("16:00")})
    assert moved["start_local"] == "16:00"


# ------------------------------------------------------------------------------------------------ walk-ins

def test_walk_in_starts_now_without_client_and_blocks_the_slot(agenda, frozen):
    w = world(agenda)
    a = call(agenda, "post", WI, {"branch_id": w["branch"], "service_id": w["service"]}, 201)
    assert a["start_local"] == "10:07" and a["end_local"] == "10:37"  # al minuto, fuera de la cuadrícula
    assert a["status"] == "checked_in" and a["source"] == "walk_in" and a["client"] is None
    assert a["allowed_transitions"] == ["in_progress", "completed", "canceled"]
    assert history(agenda, a["id"]) == [("created", None, "checked_in")]
    assert book(agenda, w, "10:15", code=409)["error"] == "slot_unavailable"
    # El profesional ya está ocupado: un segundo walk-in no cabe.
    assert call(agenda, "post", WI, {"branch_id": w["branch"], "service_id": w["service"]}, 409)["error"] == \
        "slot_unavailable"


def test_walk_in_with_client_status_and_other_professional(agenda, frozen):
    w = world(agenda)
    bruno = pro(agenda, w["branch"], w["service"], "Bruno")
    call(agenda, "post", WI, {"branch_id": w["branch"], "service_id": w["service"], "professional_id": w["pro"]}, 201)
    a = call(agenda, "post", WI, {"branch_id": w["branch"], "service_id": w["service"], "status": "in_progress",
                                  "client": {"first_name": "Mario", "phone": "6691234567"}, "notes": "Sin cita"}, 201)
    assert a["professional"]["id"] == bruno and a["status"] == "in_progress" and a["client"]["name"] == "Mario"
    assert a["notes"] == "Sin cita"
    errors = [
        ({"status": "confirmed"}, 422, "invalid_status"),
        ({"start_at": at("12:00")}, 422, "invalid_fields"),
        ({"client_id": 999999}, 404, "client_not_found"),
    ]
    for extra, status, error in errors:
        payload = {"branch_id": w["branch"], "service_id": w["service"], **extra}
        assert call(agenda, "post", WI, payload, status)["error"] == error


def test_walk_in_outside_working_hours(agenda, frozen):
    late = world(agenda, pro_hours=(("12:00", "19:00"),))
    assert call(agenda, "post", WI, {"branch_id": late["branch"], "service_id": late["service"]}, 409)["error"] == \
        "slot_unavailable"


def test_walk_in_during_a_block(agenda, frozen):
    w = world(agenda)
    block(agenda, w, "10:00", "10:30")
    assert call(agenda, "post", WI, {"branch_id": w["branch"], "service_id": w["service"]}, 409)["error"] == \
        "slot_unavailable"


def test_walk_in_idempotency(agenda, frozen):
    w = world(agenda)
    headers = {**agenda["ha"], "Idempotency-Key": "walk-in-1"}
    payload = {"branch_id": w["branch"], "service_id": w["service"]}
    first = call(agenda, "post", WI, payload, 201, headers)
    again = call(agenda, "post", WI, payload, 201, headers)
    assert first["id"] == again["id"]


# ------------------------------------------------------------------------------------------------ permisos

@pytest.mark.parametrize("perm,method,url", [
    ("agenda.update", "post", BL),
    ("agenda.create", "post", WI),
    ("agenda.read", "get", CAL),
])
def test_calendar_permissions(agenda, perm, method, url):
    w = world(agenda)
    drop_permission(agenda, perm)
    payload = {"branch_id": w["branch"], "professional_id": w["pro"], "starts_at": at("12:00"),
               "ends_at": at("13:00")} if url == BL else {"branch_id": w["branch"], "service_id": w["service"]}
    r = getattr(agenda["client"], method)(url if method == "post" else f"{url}?branch_id={w['branch']}",
                                          json=payload if method == "post" else None, headers=agenda["ha"])
    assert r.status_code == 403 and r.json["error"] == "forbidden"


def test_delete_block_requires_update_permission(agenda):
    w = world(agenda)
    b = block(agenda, w, "12:00", "13:00")
    drop_permission(agenda, "agenda.update")
    r = agenda["client"].delete(f"{BL}/{b['id']}", headers=agenda["ha"])
    assert r.status_code == 403
    r = agenda["client"].delete(f"{BL}/{b['id']}", headers=agenda["hb"])
    assert r.status_code in (403, 404)
