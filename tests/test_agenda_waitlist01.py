"""AGENDA-WAITLIST-01: lista de espera de Agenda (SQLite)."""
from datetime import datetime, timedelta

from sqlalchemy import select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment, AgendaWaitlistEntry
from app.models.platform import AuditEvent
from app.services import agenda_waitlist_service as waitlist
from tests.test_agenda_booking01_availability import agenda, call, client, pro, tenants, world  # noqa: F401
from tests.test_agenda_booking02_appointments import AP, DAY, at
from tests.test_agenda_core01_suite import agenda_ready  # noqa: F401

WL = "/api/v1/agenda/waitlist"
D = DAY.isoformat()  # 2030-01-07, lunes


def entry(t, w, code=201, **extra):
    data = {"branch_id": w["branch"], "service_id": w["service"], "date_from": D, "date_to": D,
            "client": {"first_name": "Marta", "last_name": "Espera", "phone": "6691112233"}}
    data.update(extra)
    if "client_id" in extra:
        data.pop("client", None)
    return call(t, "post", WL, data, code)


def book_other(t, w, hhmm, phone="6699990000"):
    return call(t, "post", AP, {"branch_id": w["branch"], "service_id": w["service"], "start_at": at(hhmm),
                                "client": {"first_name": "Otro", "phone": phone}}, 201)


def audits(t, action):
    with t["client"].application.app_context():
        return db.session.scalars(select(AuditEvent).where(AuditEvent.action == action)).all()


def test_create_list_get_and_audit(agenda):
    w = world(agenda)
    e = entry(agenda, w, time_from="10:00", time_to="12:00", weekdays=[0, 2], notes="Prefiere mañana")
    assert e["status"] == "waiting" and e["client"]["name"] == "Marta Espera" and e["professional"] is None
    assert e["weekdays"] == [0, 2] and e["time_from"] == "10:00" and e["service"]["id"] == w["service"]
    listed = call(agenda, "get", WL)["items"]
    assert [i["id"] for i in listed] == [e["id"]]
    assert call(agenda, "get", f"{WL}?q=Espera")["items"][0]["id"] == e["id"]
    assert call(agenda, "get", f"{WL}?q=nadie")["items"] == []
    assert call(agenda, "get", f"{WL}/{e['id']}")["id"] == e["id"]
    [event] = audits(agenda, "agenda.waitlist.created")
    assert event.details["client_id"] == e["client"]["id"] and "phone" not in str(event.details)
    # Todos los días = sin restricción.
    assert entry(agenda, w, weekdays=list(range(7)), client={"first_name": "Ana", "phone": "6690001111"},
                 )["weekdays"] is None


def test_validation(agenda):
    w = world(agenda)
    base = {"client": {"first_name": "Val", "phone": "6690002222"}}
    assert entry(agenda, w, 422, date_to="2029-12-31", **base)["error"] == "invalid_range"
    assert entry(agenda, w, 422, date_from="2020-01-01", date_to="2020-01-02", **base)["error"] == "date_in_past"
    assert entry(agenda, w, 422, date_to=(DAY + timedelta(days=90)).isoformat(), **base)["error"] == "range_too_long"
    assert entry(agenda, w, 422, time_from="12:00", time_to="11:00", **base)["error"] == "invalid_time_range"
    assert entry(agenda, w, 422, time_from="9:00", **base)["error"] == "invalid_time"
    assert entry(agenda, w, 422, weekdays=[7], **base)["error"] == "invalid_weekdays"
    assert entry(agenda, w, 422, weekdays=[], **base)["error"] == "invalid_weekdays"
    assert entry(agenda, w, 422, extra=1, **base)["error"] == "invalid_fields"
    assert entry(agenda, w, 404, service_id=999999, **base)["error"] == "service_not_found"
    assert entry(agenda, w, 404, professional_id=999999, **base)["error"] == "professional_not_found"
    first = entry(agenda, w, **base)
    dup = entry(agenda, w, 409, client_id=first["client"]["id"])
    assert dup == {"error": "waitlist_duplicate", "entry_id": first["id"]}


def test_matches_respect_window_weekdays_and_occupancy(agenda):
    w = world(agenda)
    e = entry(agenda, w, time_from="10:00", time_to="11:00", date_to=(DAY + timedelta(days=2)).isoformat(),
              weekdays=[0, 2])  # lunes 7 y miércoles 9
    book_other(agenda, w, "10:00")
    m = call(agenda, "get", f"{WL}/{e['id']}/matches")
    assert m["timezone"] == "America/Mazatlan" and m["from"] == D
    assert [d["date"] for d in m["days"]] == [D, (DAY + timedelta(days=2)).isoformat()]
    monday = [s["start_local"] for s in m["days"][0]["slots"]]
    assert monday and "10:00" not in monday and all("10:00" <= s < "11:00" for s in monday)


def test_book_from_waitlist(agenda):
    w = world(agenda)
    e = entry(agenda, w, time_from="10:00", time_to="12:00")
    assert call(agenda, "post", f"{WL}/{e['id']}/book", {"start_at": at("15:00")}, 409)["error"] == \
        "outside_waitlist_window"
    book_other(agenda, w, "10:00")
    assert call(agenda, "post", f"{WL}/{e['id']}/book", {"start_at": at("10:00")}, 409)["error"] == "slot_unavailable"
    assert call(agenda, "get", f"{WL}/{e['id']}")["status"] == "waiting"  # la falla no cierra la entrada
    key = {"Idempotency-Key": "wl-book-1", **agenda["ha"]}
    r = call(agenda, "post", f"{WL}/{e['id']}/book", {"start_at": at("11:00")}, 201, headers=key)
    again = call(agenda, "post", f"{WL}/{e['id']}/book", {"start_at": at("11:00")}, 201, headers=key)
    assert again["appointment"]["id"] == r["appointment"]["id"]
    assert r["entry"]["status"] == "booked" and r["entry"]["appointment_id"] == r["appointment"]["id"]
    assert r["appointment"]["client"]["id"] == e["client"]["id"] and r["appointment"]["start_local"] == "11:00"
    closed = call(agenda, "post", f"{WL}/{e['id']}/book", {"start_at": at("11:40")}, 409)
    assert closed == {"error": "waitlist_entry_closed", "entry_status": "booked"}
    assert call(agenda, "post", f"{WL}/{e['id']}/cancel", {"reason": "Ya no"}, 409)["error"] == "waitlist_entry_closed"
    assert call(agenda, "get", WL)["items"] == []
    assert [i["id"] for i in call(agenda, "get", f"{WL}?status=booked")["items"]] == [e["id"]]
    assert len(audits(agenda, "agenda.waitlist.booked")) == 1


def test_book_respects_entry_professional(agenda):
    w = world(agenda)
    other = pro(agenda, w["branch"], w["service"], "Beto")
    e = entry(agenda, w, professional_id=w["pro"])
    assert call(agenda, "post", f"{WL}/{e['id']}/book", {"start_at": at("10:00"), "professional_id": other},
                409)["error"] == "professional_mismatch"
    r = call(agenda, "post", f"{WL}/{e['id']}/book", {"start_at": at("10:00")}, 201)
    assert r["appointment"]["professional"]["id"] == w["pro"]


def test_candidates_after_cancel(agenda):
    w = world(agenda)
    appt = book_other(agenda, w, "10:00")
    fits = entry(agenda, w, time_from="09:00", time_to="12:00")
    entry(agenda, w, time_from="16:00", client={"first_name": "Tarde", "phone": "6690003333"})
    entry(agenda, w, weekdays=[1], client={"first_name": "Martes", "phone": "6690004444"})
    entry(agenda, w, client_id=appt["client"]["id"])  # el mismo cliente de la cita no es candidato
    c = call(agenda, "get", f"{AP}/{appt['id']}/waitlist-candidates")
    assert c["slot_free"] is False and [i["id"] for i in c["items"]] == [fits["id"]]
    call(agenda, "post", f"{AP}/{appt['id']}/cancel", {"reason": "Cliente avisó"})
    c = call(agenda, "get", f"{AP}/{appt['id']}/waitlist-candidates")
    assert c["slot_free"] is True and [i["id"] for i in c["items"]] == [fits["id"]]
    r = call(agenda, "post", f"{WL}/{fits['id']}/book", {"start_at": at("10:00")}, 201)
    assert r["appointment"]["start_local"] == "10:00"


def test_update_contacted_cancel(agenda):
    w = world(agenda)
    e = entry(agenda, w)
    u = call(agenda, "patch", f"{WL}/{e['id']}", {"time_from": "16:00", "notes": "Solo tardes"})
    assert u["time_from"] == "16:00" and u["notes"] == "Solo tardes"
    assert call(agenda, "patch", f"{WL}/{e['id']}", {"client_id": 1}, 422)["error"] == "invalid_fields"
    assert call(agenda, "post", f"{WL}/{e['id']}/contacted", {})["contacted_at"]
    assert call(agenda, "post", f"{WL}/{e['id']}/cancel", {"reason": "x"}, 422)["error"] == "required_field"
    c = call(agenda, "post", f"{WL}/{e['id']}/cancel", {"reason": "Consiguió otra fecha"})
    assert c["status"] == "canceled" and c["close_reason"] == "Consiguió otra fecha"
    assert call(agenda, "patch", f"{WL}/{e['id']}", {"notes": "y"}, 409)["error"] == "waitlist_entry_closed"
    assert {a.action for a in audits(agenda, "agenda.waitlist.contacted") + audits(agenda, "agenda.waitlist.canceled")} \
        == {"agenda.waitlist.contacted", "agenda.waitlist.canceled"}


def test_expire_marks_past_entries_and_cli(agenda):
    w = world(agenda)
    e = entry(agenda, w)
    later = datetime(2030, 1, 9, 12, 0)
    with agenda["client"].application.app_context():
        assert waitlist.list_entries(agenda["a"], status="expired", now=later)["items"][0]["id"] == e["id"]
        assert waitlist.list_entries(agenda["a"], now=later)["items"] == []
        assert waitlist.expire(now=later) == 1 and waitlist.expire(now=later) == 0
        assert db.session.get(AgendaWaitlistEntry, e["id"]).status == "expired"
    runner = agenda["client"].application.test_cli_runner()
    result = runner.invoke(args=["agenda", "expire-holds"])
    assert result.exit_code == 0 and "lista de espera vencida: 0" in result.output


def test_tenant_isolation(agenda):
    w = world(agenda)
    e = entry(agenda, w)
    hb = agenda["hb"]
    for method, url, body in (("get", f"{WL}/{e['id']}", None), ("get", f"{WL}/{e['id']}/matches", None),
                              ("patch", f"{WL}/{e['id']}", {"notes": "x"}),
                              ("post", f"{WL}/{e['id']}/contacted", {}),
                              ("post", f"{WL}/{e['id']}/cancel", {"reason": "ajeno"}),
                              ("post", f"{WL}/{e['id']}/book", {"start_at": at("10:00")})):
        r = getattr(agenda["client"], method)(url, json=body, headers=hb)
        assert r.status_code == 404, (method, url, r.status_code)
    assert call(agenda, "get", WL, headers=hb)["items"] == []
    # B no puede apuntar a la sucursal ni al cliente de A.
    r = agenda["client"].post(WL, json={"branch_id": w["branch"], "service_id": w["service"], "date_from": D,
                                        "date_to": D, "client_id": e["client"]["id"]}, headers=hb)
    assert r.status_code == 404
    with agenda["client"].application.app_context():
        assert db.session.get(AgendaWaitlistEntry, e["id"]).status == "waiting"
        assert db.session.scalars(select(AgendaAppointment)).all() == []


def test_requires_agenda_and_session(agenda):
    assert agenda["client"].get(WL).status_code == 401
