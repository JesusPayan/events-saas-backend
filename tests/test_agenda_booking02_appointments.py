"""AGENDA-BOOKING-02: reserva de citas, apartados, estados, historial, reprogramación, idempotencia y permisos.

SQLite en memoria (fixtures existentes); nunca escribe en MySQL. La concurrencia real (bloqueos ``FOR UPDATE``) se
prueba contra MySQL en ``tests/integration/test_agenda_booking_concurrency.py``.
"""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment, AgendaAppointmentHistory
from app.models.crm import Client
from app.services import agenda_booking_service as booking
from app.services.branch_service import BranchError
from tests.test_agenda_booking01_availability import (  # noqa: F401  (fixtures y ayudas)
    P, R, S, agenda, call, client, pro, resource_ids, tenants, utc, world,
)
from tests.test_agenda_core02_branches import drop_permission

AP = "/api/v1/agenda/appointments"
DAY = date(2030, 1, 7)  # lunes; horario de la sucursal todos los días


def at(hhmm, day=DAY):
    return utc(day, hhmm).isoformat() + "Z"


def new_client(**extra):
    return {"client": {"first_name": "Lucía", "last_name": "Pérez", "phone": "669 111 2233", **extra}}


def body(w, hhmm, **extra):
    data = {"branch_id": w["branch"], "service_id": w["service"], "start_at": at(hhmm), **new_client()}
    data.update(extra)
    return data


def book(t, w, hhmm, code=201, headers=None, **extra):
    return call(t, "post", AP, body(w, hhmm, **extra), code, headers)


def slots(t, w, day=DAY, **params):
    q = "&".join(f"{k}={v}" for k, v in {"branch_id": w["branch"], "service_id": w["service"], "from": day.isoformat(),
                                         "apply_policy": "false", **params}.items())
    return [s["start_local"] for s in call(t, "get", f"/api/v1/agenda/availability?{q}")["days"][0]["slots"]]


def history(t, appointment_id):
    with t["client"].application.app_context():
        return [(h.event, h.from_status, h.to_status) for h in db.session.scalars(
            select(AgendaAppointmentHistory).where(AgendaAppointmentHistory.appointment_id == appointment_id)
            .order_by(AgendaAppointmentHistory.id))]


def service_call(t, fn, *args, **kw):
    with t["client"].application.app_context():
        result = fn(t["a"], *args, **kw)
        db.session.commit()
        return getattr(result, "status", result)


# ------------------------------------------------------------------------------------------------ reservar

def test_book_creates_client_freezes_price_and_blocks_slot(agenda):
    w = world(agenda, pro_service={"custom_price": "260"}, service={"deposit_type": "percent", "deposit_value": "50"})
    a = book(agenda, w, "10:00", notes="Primera vez")
    assert a["status"] == "confirmed" and a["start_local"] == "10:00" and a["end_local"] == "10:30"
    assert a["date_local"] == "2030-01-07" and a["start_at"] == "2030-01-07T17:00:00Z"
    assert a["price"] == "260.00" and a["deposit_amount"] == "130.00" and a["currency"] == "MXN"
    assert a["client"]["name"] == "Lucía Pérez" and a["professional"]["id"] == w["pro"]
    assert a["notes"] == "Primera vez" and a["history"][0]["event"] == "created"
    assert a["allowed_transitions"] == ["checked_in", "in_progress", "canceled"] and a["can_reschedule"]
    assert "10:00" not in slots(agenda, w) and "10:30" not in slots(agenda, w)  # 10 min de limpieza
    # El precio queda congelado aunque cambie el catálogo.
    call(agenda, "patch", f"{P}/{w['pro']}", {"services": [{"service_id": w["service"], "custom_price": "999"}]})
    assert call(agenda, "get", f"{AP}/{a['id']}")["price"] == "260.00"
    with agenda["client"].application.app_context():
        assert db.session.scalar(select(func.count()).select_from(Client).where(Client.tenant_id == agenda["a"])) == 1


def test_taken_slot_is_rejected_and_any_professional_is_auto_assigned(agenda):
    w = world(agenda)
    bruno = pro(agenda, w["branch"], w["service"], "Bruno")
    first = book(agenda, w, "11:00")
    second = book(agenda, w, "11:00")
    assert {first["professional"]["id"], second["professional"]["id"]} == {w["pro"], bruno}
    r = book(agenda, w, "11:00", code=409)
    assert r["error"] == "slot_unavailable"
    r = book(agenda, w, "11:15", code=409, professional_id=bruno)  # su ocupación sigue hasta 11:40
    assert r["error"] == "slot_unavailable"
    assert book(agenda, w, "11:45", professional_id=bruno)["professional"]["id"] == bruno


def test_resources_are_assigned_and_limit_bookings(agenda):
    w = world(agenda, resources=(("chair", "Silla 1", 1), ("chair", "Silla 2", 1)),
              service={"resources": [{"resource_type": "chair", "quantity": 1}]})
    pro(agenda, w["branch"], w["service"], "Bruno")
    pro(agenda, w["branch"], w["service"], "Carla")
    chairs = resource_ids(agenda, w["branch"])
    a = book(agenda, w, "12:00")
    b = book(agenda, w, "12:00")
    assert [r["id"] for r in a["resources"]] == [chairs[0]] and [r["id"] for r in b["resources"]] == [chairs[1]]
    assert book(agenda, w, "12:00", code=409)["error"] == "slot_unavailable"  # Carla libre, sin silla


def test_group_session_shares_resources_until_full(agenda):
    w = world(agenda, resources=(("room", "Sala", 1),),
              service={"max_clients": 2, "resources": [{"resource_type": "room", "quantity": 1}]})
    a = book(agenda, w, "16:00")
    b = book(agenda, w, "16:00", **new_client(phone="669 222 3344"))
    assert a["resources"] == b["resources"]
    assert book(agenda, w, "16:00", code=409)["error"] == "slot_unavailable"


def test_validation_errors(agenda):
    w = world(agenda)
    other = world(agenda | {"ha": agenda["hb"]}, tz="America/Cancun")  # otra empresa
    cases = [
        ({"start_at": "2030-01-07T10:00:00"}, "invalid_start_at"),  # sin zona
        ({"start_at": "2030-01-07T17:00:30Z"}, "invalid_start_at"),
        ({"start_at": None}, "start_at_required"),
        ({"status": "completed"}, "invalid_status"),
        ({"hold_minutes": 10}, "hold_requires_pending_payment"),
        ({"status": "pending_payment", "hold_minutes": 2}, "invalid_number"),
        ({"apply_policy": "yes"}, "invalid_boolean"),
        ({"color": "red"}, "invalid_fields"),
        ({"client": {"first_name": "Sin contacto"}}, "client_contact_required"),
        ({"client": {"first_name": "X", "email": "malo"}}, "invalid_email"),
    ]
    for extra, code in cases:
        r = agenda["client"].post(AP, json=body(w, "10:00", **extra), headers=agenda["ha"])
        assert r.status_code == 422 and r.json["error"] == code, (extra, r.json)
    both = body(w, "10:00", client_id=1)
    r = agenda["client"].post(AP, json=both, headers=agenda["ha"])
    assert r.status_code == 422 and r.json["error"] == "client_required"
    with agenda["client"].application.app_context():
        foreign = Client(tenant_id=agenda["b"], first_name="Ajeno", phone="6690000000")
        db.session.add(foreign)
        db.session.commit()
        foreign_id = foreign.id
    no_client = {k: v for k, v in body(w, "10:00").items() if k != "client"}
    r = agenda["client"].post(AP, json=no_client | {"client_id": foreign_id}, headers=agenda["ha"])
    assert r.status_code == 404 and r.json["error"] == "client_not_found"
    r = agenda["client"].post(AP, json=body(w, "10:00", branch_id=other["branch"]), headers=agenda["ha"])
    assert r.status_code == 404 and r.json["error"] == "branch_not_found"
    r = agenda["client"].post(AP, json=body(w, "10:05"), headers=agenda["ha"])  # fuera de la cuadrícula
    assert r.status_code == 409 and r.json["error"] == "slot_unavailable"
    past = {**body(w, "10:00"), "start_at": "2020-01-06T17:00:00Z"}
    r = agenda["client"].post(AP, json=past, headers=agenda["ha"])
    assert r.status_code == 409 and r.json["error"] == "slot_unavailable"


def test_existing_client_can_be_reused(agenda):
    w = world(agenda)
    a = book(agenda, w, "10:00")
    data = {k: v for k, v in body(w, "13:00").items() if k != "client"} | {"client_id": a["client"]["id"]}
    assert call(agenda, "post", AP, data, 201)["client"]["id"] == a["client"]["id"]
    found = call(agenda, "get", "/api/v1/agenda/clients?q=lu")["items"]
    assert [c["name"] for c in found] == ["Lucía Pérez"]
    assert call(agenda, "get", "/api/v1/agenda/clients?q=lu", headers=agenda["hb"])["items"] == []


# ------------------------------------------------------------------------------------------------ apartados

def test_payment_hold_blocks_until_it_expires(agenda):
    w = world(agenda)
    a = book(agenda, w, "10:00", status="pending_payment", hold_minutes=15)
    assert a["status"] == "pending_payment" and a["hold_expires_at"] and not a["hold_expired"]
    assert a["allowed_transitions"] == ["confirmed", "canceled"]
    assert "10:00" not in slots(agenda, w)
    later = datetime.now(timezone.utc) + timedelta(minutes=20)
    with agenda["client"].application.app_context():
        assert booking.expire_holds(now=later) == 1
        assert booking.expire_holds(now=later) == 0  # idempotente
    assert call(agenda, "get", f"{AP}/{a['id']}")["status"] == "expired"
    assert history(agenda, a["id"])[-1] == ("status_changed", "pending_payment", "expired")
    assert "10:00" in slots(agenda, w)


def test_expired_hold_cannot_be_confirmed_even_before_cron(agenda):
    w = world(agenda)
    a = call(agenda, "post", AP, body(w, "10:00", status="pending_payment", hold_minutes=5), 201)
    later = datetime.now(timezone.utc) + timedelta(minutes=6)
    with pytest.raises(BranchError) as exc:
        service_call(agenda, booking.change_status, a["id"], None, "confirmed", now=later)
    assert exc.value.code == "hold_expired"


def test_expire_holds_cli(agenda):
    runner = agenda["client"].application.test_cli_runner()
    result = runner.invoke(args=["agenda", "expire-holds"])
    assert result.exit_code == 0 and "Apartados vencidos: 0" in result.output


# ------------------------------------------------------------------------------------------------ estados

def test_state_machine_and_history(agenda):
    w = world(agenda)
    a = book(agenda, w, "10:00", status="pending_confirmation")
    assert call(agenda, "post", f"{AP}/{a['id']}/status", {"status": "confirmed"})["status"] == "confirmed"
    assert call(agenda, "post", f"{AP}/{a['id']}/status", {"status": "checked_in"})["status"] == "checked_in"
    r = agenda["client"].post(f"{AP}/{a['id']}/status", json={"status": "no_show"}, headers=agenda["ha"])
    assert r.status_code == 409 and r.json["error"] == "invalid_transition" and r.json["from"] == "checked_in"
    assert call(agenda, "post", f"{AP}/{a['id']}/status", {"status": "in_progress"})["status"] == "in_progress"
    r = agenda["client"].post(f"{AP}/{a['id']}/status", json={"status": "completed"}, headers=agenda["ha"])
    assert r.status_code == 409 and r.json["error"] == "too_early"  # la cita es en 2030
    after = datetime(2030, 1, 7, 17, 30, tzinfo=timezone.utc)
    done = service_call(agenda, booking.change_status, a["id"], None, "completed", now=after)
    assert done == "completed"
    assert [h[2] for h in history(agenda, a["id"])] == ["pending_confirmation", "confirmed", "checked_in",
                                                       "in_progress", "completed"]
    r = agenda["client"].post(f"{AP}/{a['id']}/status", json={"status": "confirmed"}, headers=agenda["ha"])
    assert r.status_code == 409 and r.json["error"] == "invalid_transition"


def test_no_show_only_after_start(agenda):
    w = world(agenda)
    a = book(agenda, w, "10:00")
    with pytest.raises(BranchError) as exc:
        service_call(agenda, booking.change_status, a["id"], None, "no_show",
                     now=datetime(2030, 1, 7, 16, 59, tzinfo=timezone.utc))
    assert exc.value.code == "too_early"
    late = service_call(agenda, booking.change_status, a["id"], None, "no_show",
                        now=datetime(2030, 1, 7, 17, 20, tzinfo=timezone.utc))
    assert late == "no_show"


def test_cancel_requires_reason_and_frees_the_slot(agenda):
    w = world(agenda)
    a = book(agenda, w, "10:00")
    r = agenda["client"].post(f"{AP}/{a['id']}/status", json={"status": "canceled"}, headers=agenda["ha"])
    assert r.status_code == 422 and r.json["error"] == "use_cancel_endpoint"
    for reason in (None, "", "x"):
        r = agenda["client"].post(f"{AP}/{a['id']}/cancel", json={"reason": reason}, headers=agenda["ha"])
        assert r.status_code == 422, reason
    c = call(agenda, "post", f"{AP}/{a['id']}/cancel", {"reason": "El cliente avisó"})
    assert c["status"] == "canceled" and c["cancel_reason"] == "El cliente avisó" and not c["allowed_transitions"]
    assert c["history"][-1]["reason"] == "El cliente avisó" and c["history"][-1]["changed_by"] is not None
    assert "10:00" in slots(agenda, w)
    assert book(agenda, w, "10:00")["id"] != a["id"]


# ------------------------------------------------------------------------------------------------ reprogramar

def test_reschedule_moves_occupation_and_keeps_price(agenda):
    w = world(agenda, resources=(("chair", "Silla", 1),), service={"resources": [{"resource_type": "chair",
                                                                                   "quantity": 1}]})
    a = book(agenda, w, "10:00")
    # Correrla 15 min funciona aunque se traslape con su propia ocupación.
    moved = call(agenda, "post", f"{AP}/{a['id']}/reschedule", {"start_at": at("10:15"), "reason": "Llega tarde"})
    assert moved["start_local"] == "10:15" and moved["price"] == a["price"] and moved["resources"] == a["resources"]
    last = moved["history"][-1]
    assert last["event"] == "rescheduled" and last["details"]["before"]["start_at"] == "2030-01-07T17:00:00Z"
    call(agenda, "post", f"{AP}/{a['id']}/reschedule", {"start_at": at("11:00")})
    assert "10:00" in slots(agenda, w) and "10:15" in slots(agenda, w) and "11:00" not in slots(agenda, w)
    other = book(agenda, w, "12:00")
    r = agenda["client"].post(f"{AP}/{a['id']}/reschedule", json={"start_at": at("12:00")}, headers=agenda["ha"])
    assert r.status_code == 409 and r.json["error"] == "slot_unavailable"
    call(agenda, "post", f"{AP}/{other['id']}/cancel", {"reason": "Cancelada"})
    r = agenda["client"].post(f"{AP}/{other['id']}/reschedule", json={"start_at": at("13:00")}, headers=agenda["ha"])
    assert r.status_code == 409 and r.json["error"] == "invalid_transition"


def test_reschedule_to_another_professional(agenda):
    w = world(agenda)
    bruno = pro(agenda, w["branch"], w["service"], "Bruno", link={"custom_duration_minutes": 45})
    a = book(agenda, w, "10:00", professional_id=w["pro"])
    moved = call(agenda, "post", f"{AP}/{a['id']}/reschedule", {"start_at": at("10:00"), "professional_id": bruno})
    assert moved["professional"]["id"] == bruno and moved["duration_minutes"] == 45 and moved["end_local"] == "10:45"
    assert moved["price"] == a["price"]
    assert book(agenda, w, "10:00", professional_id=w["pro"])["professional"]["id"] == w["pro"]


# ------------------------------------------------------------------------------------------------ consultar

def test_list_filters_and_isolation(agenda):
    w = world(agenda)
    bruno = pro(agenda, w["branch"], w["service"], "Bruno")
    a = book(agenda, w, "10:00", professional_id=w["pro"])
    b = book(agenda, w, "10:00", professional_id=bruno)
    call(agenda, "post", f"{AP}/{b['id']}/cancel", {"reason": "No viene"})
    book(agenda, w, "10:00", professional_id=w["pro"], code=409)
    nxt = call(agenda, "post", AP, body(w, "11:00", start_at=at("11:00", DAY + timedelta(days=1))), 201)
    q = f"{AP}?from=2030-01-07&to=2030-01-07"
    assert [x["id"] for x in call(agenda, "get", q)["items"]] == [a["id"], b["id"]]
    assert [x["id"] for x in call(agenda, "get", f"{q}&status=confirmed")["items"]] == [a["id"]]
    assert [x["id"] for x in call(agenda, "get", f"{q}&professional_id={bruno}")["items"]] == [b["id"]]
    week = call(agenda, "get", f"{AP}?from=2030-01-07&to=2030-01-13&branch_id={w['branch']}")
    assert [x["id"] for x in week["items"]] == [a["id"], b["id"], nxt["id"]] and week["timezone"] == "America/Mazatlan"
    for url, code in ((f"{AP}?from=2030-01-07&to=2030-01-01", "invalid_date_range"),
                      (f"{AP}?from=2030-01-01&to=2030-06-01", "date_range_too_long"),
                      (f"{q}&status=lost", "invalid_status"), (f"{q}&branch_id=x", "invalid_id")):
        r = agenda["client"].get(url, headers=agenda["ha"])
        assert r.status_code == 422 and r.json["error"] == code, url
    assert call(agenda, "get", q, headers=agenda["hb"])["items"] == []
    r = agenda["client"].get(f"{AP}/{a['id']}", headers=agenda["hb"])
    assert r.status_code == 404 and r.json["error"] == "appointment_not_found"
    r = agenda["client"].post(f"{AP}/{a['id']}/cancel", json={"reason": "Ajena"}, headers=agenda["hb"])
    assert r.status_code == 404


# ------------------------------------------------------------------------------------------------ idempotencia

def test_idempotency_key_replays_without_double_booking(agenda):
    w = world(agenda)
    headers = {**agenda["ha"], "Idempotency-Key": "cita-123"}
    first = book(agenda, w, "10:00", headers=headers)
    again = book(agenda, w, "10:00", headers=headers)
    assert again["id"] == first["id"]
    r = agenda["client"].post(AP, json=body(w, "11:00"), headers=headers)
    assert r.status_code == 409 and r.json["error"] == "idempotency_key_conflict"
    with agenda["client"].application.app_context():
        assert db.session.scalar(select(func.count()).select_from(AgendaAppointment)) == 1


# ------------------------------------------------------------------------------------------------ permisos

@pytest.mark.parametrize("perm,method,suffix,payload", [
    ("agenda.create", "post", "", None),
    ("agenda.update", "post", "/{id}/status", {"status": "checked_in"}),
    ("agenda.cancel", "post", "/{id}/cancel", {"reason": "Sin permiso"}),
    ("agenda.reschedule", "post", "/{id}/reschedule", {"start_at": "2030-01-07T18:00:00Z"}),
])
def test_each_action_requires_its_permission(agenda, perm, method, suffix, payload):
    w = world(agenda)
    a = book(agenda, w, "10:00")
    drop_permission(agenda, perm)
    url = AP + suffix.format(id=a["id"])
    r = getattr(agenda["client"], method)(url, json=payload or body(w, "12:00"), headers=agenda["ha"])
    assert r.status_code == 403 and r.json["error"] == "forbidden"


def test_requires_app_access_and_customers_permission(tenants, agenda):
    drop_permission(agenda, "agenda.customers.read")
    assert agenda["client"].get("/api/v1/agenda/clients", headers=agenda["ha"]).status_code == 403
    assert agenda["client"].get(AP, headers=agenda["ha"]).status_code == 200
