"""AGENDA-CALENDAR-02: búsqueda de citas, citas recurrentes, perfil de cliente (CRM) y exportación iCalendar.

SQLite en memoria (fixtures existentes); nunca escribe en MySQL.
"""
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment
from app.models.platform import AuditEvent
from app.services import agenda_booking_service as booking
from app.services import agenda_ics_service as ics
from app.services import agenda_series_service as series_service
from tests.test_agenda_booking01_availability import (  # noqa: F401  (fixtures y ayudas)
    agenda, call, client, tenants, utc, world,
)
from tests.test_agenda_booking02_appointments import AP, DAY, at, body, book, history
from tests.test_agenda_core02_branches import drop_permission

REC = f"{AP}/recurring"
SER = "/api/v1/agenda/series"
CL = "/api/v1/agenda/clients"


def recurring(t, w, hhmm="10:00", code=201, frequency="weekly", count=4, day=DAY, headers=None, **extra):
    data = {**body(w, hhmm), "start_at": at(hhmm, day), "recurrence": {"frequency": frequency, "count": count},
            **extra}
    return call(t, "post", REC, data, code, headers)


def listing(t, **params):
    q = "&".join(f"{k}={v}" for k, v in {"from": DAY.isoformat(), "to": (DAY + timedelta(days=61)).isoformat(),
                                         **params}.items())
    return call(t, "get", f"{AP}?{q}")["items"]


def raw(t, url, status=200):
    r = t["client"].get(url, headers=t["ha"])
    assert r.status_code == status, r.get_json(silent=True)
    return r


# ------------------------------------------------------------------------------------------------ búsqueda

def test_list_search_by_client_service_notes_and_service_filter(agenda):
    w = world(agenda)
    lucia = book(agenda, w, "10:00")
    pedro = book(agenda, w, "11:00", client={"first_name": "Pedro", "last_name": "Gómez", "email": "pedro@x.mx"},
                 notes="Trae su propia navaja")
    assert [a["id"] for a in listing(agenda, q="lucía pérez")] == [lucia["id"]]  # nombre completo
    assert [a["id"] for a in listing(agenda, q="111 2233")] == [lucia["id"]]  # teléfono
    assert [a["id"] for a in listing(agenda, q="pedro@x")] == [pedro["id"]]  # correo
    assert [a["id"] for a in listing(agenda, q="navaja")] == [pedro["id"]]  # notas
    assert {a["id"] for a in listing(agenda, q="Corte")} == {lucia["id"], pedro["id"]}  # servicio
    assert listing(agenda, q="100%") == []  # comodines escapados
    assert {a["id"] for a in listing(agenda, service_id=w["service"])} == {lucia["id"], pedro["id"]}
    assert listing(agenda, service_id=999999) == []


# ------------------------------------------------------------------------------------------------ series

def test_weekly_series_books_every_occurrence_with_one_client(agenda):
    w = world(agenda)
    s = recurring(agenda, w, count=4, notes="Corte cada semana")
    assert s["frequency"] == "weekly" and s["occurrences"] == 4 and s["local_time"] == "10:00" and s["skipped"] == []
    dates = [a["date_local"] for a in s["appointments"]]
    assert dates == ["2030-01-07", "2030-01-14", "2030-01-21", "2030-01-28"]
    assert {a["start_local"] for a in s["appointments"]} == {"10:00"}
    assert len({a["client"]["id"] for a in s["appointments"]}) == 1 and s["client_id"]
    assert {a["series_id"] for a in s["appointments"]} == {s["id"]}
    assert history(agenda, s["appointments"][0]["id"]) == [("created", None, "confirmed")]
    again = call(agenda, "get", f"{SER}/{s['id']}")
    assert [a["id"] for a in again["appointments"]] == [a["id"] for a in s["appointments"]]
    assert book(agenda, w, "10:00", code=409)["error"] == "slot_unavailable"  # la primera ya ocupa


def test_biweekly_and_monthly_dates(agenda):
    w = world(agenda)
    assert [a["date_local"] for a in recurring(agenda, w, "10:00", frequency="biweekly", count=3)["appointments"]] \
        == ["2030-01-07", "2030-01-21", "2030-02-04"]
    # Mensual desde el 31: meses sin día 31 usan el último día.
    monthly = recurring(agenda, w, "12:00", frequency="monthly", count=4, day=date(2030, 1, 31))
    assert [a["date_local"] for a in monthly["appointments"]] == ["2030-01-31", "2030-02-28", "2030-03-31",
                                                                  "2030-04-30"]


def test_series_keeps_local_time_across_daylight_saving(agenda):
    w = world(agenda, tz="America/Tijuana")  # horario de verano desde el 10 de marzo de 2030
    first = date(2030, 3, 4)
    data = {"branch_id": w["branch"], "service_id": w["service"], "client": {"first_name": "Ana", "phone": "6641112233"},
            "start_at": utc(first, "10:00", "America/Tijuana").isoformat() + "Z",
            "recurrence": {"frequency": "weekly", "count": 2}}
    s = call(agenda, "post", REC, data, 201)
    assert [a["start_local"] for a in s["appointments"]] == ["10:00", "10:00"]
    assert [a["start_at"] for a in s["appointments"]] == ["2030-03-04T18:00:00Z", "2030-03-11T17:00:00Z"]


def test_series_preview_and_all_or_nothing(agenda):
    w = world(agenda)
    taken = book(agenda, w, "10:00", start_at=at("10:00", DAY + timedelta(weeks=2)))
    data = {**body(w, "10:00"), "recurrence": {"frequency": "weekly", "count": 4}}
    preview = call(agenda, "post", f"{REC}/preview", data)
    assert [o["available"] for o in preview["occurrences"]] == [True, True, False, True]
    assert preview["available_count"] == 3 and preview["occurrences"][0]["professional"]["id"] == w["pro"]
    r = call(agenda, "post", REC, data, 409)
    assert r["error"] == "series_unavailable" and [o["date_local"] for o in r["unavailable"]] == ["2030-01-21"]
    with agenda["client"].application.app_context():  # nada se guardó (ni el cliente nuevo)
        ids = db.session.scalars(select(AgendaAppointment.id)).all()
    assert ids == [taken["id"]]
    s = call(agenda, "post", REC, {**data, "skip_unavailable": True}, 201)
    assert [a["date_local"] for a in s["appointments"]] == ["2030-01-07", "2030-01-14", "2030-01-28"]
    assert [o["date_local"] for o in s["skipped"]] == ["2030-01-21"]


def test_series_validation(agenda):
    w = world(agenda)
    cases = [
        ({"recurrence": {"frequency": "daily", "count": 3}}, 422, "invalid_frequency"),
        ({"recurrence": {"frequency": "weekly", "count": 1}}, 422, "invalid_number"),
        ({"recurrence": {"frequency": "weekly", "count": 27}}, 422, "invalid_number"),
        ({"recurrence": {"frequency": "weekly", "count": True}}, 422, "invalid_number"),
        ({"recurrence": {"frequency": "weekly", "count": 3, "until": "x"}}, 422, "invalid_field"),
        ({"recurrence": None}, 422, "invalid_field"),
        ({"recurrence": {"frequency": "weekly", "count": 3}, "status": "pending_payment"}, 422, "invalid_status"),
        ({"recurrence": {"frequency": "weekly", "count": 3}, "hold_minutes": 30}, 422, "invalid_fields"),
        ({"recurrence": {"frequency": "weekly", "count": 3}, "skip_unavailable": "yes"}, 422, "invalid_boolean"),
    ]
    for extra, status, error in cases:
        assert call(agenda, "post", REC, {**body(w, "10:00"), **extra}, status)["error"] == error, extra
    assert call(agenda, "get", f"{SER}/999999", None, 404)["error"] == "series_not_found"


def test_cancel_series_cancels_only_future_cancelable_occurrences(agenda, monkeypatch):
    w = world(agenda)
    s = recurring(agenda, w, count=4)
    first, second = s["appointments"][0]["id"], s["appointments"][1]["id"]
    # «Ahora» = 2030-01-14 a las 12:00 (después de la segunda): la primera ya se completó.
    now = utc(DAY + timedelta(weeks=1), "12:00")
    monkeypatch.setattr(booking, "_now", lambda n=None: now)
    call(agenda, "post", f"{AP}/{first}/status", {"status": "completed"})
    assert call(agenda, "post", f"{SER}/{s['id']}/cancel", {"reason": "x"}, 422)["error"] == "required_field"
    r = call(agenda, "post", f"{SER}/{s['id']}/cancel", {"reason": "Se mudó de ciudad"})
    assert r["canceled_ids"] == [a["id"] for a in s["appointments"][2:]]
    assert [a["status"] for a in r["appointments"]] == ["completed", "confirmed", "canceled", "canceled"]
    assert history(agenda, second) == [("created", None, "confirmed")]
    assert call(agenda, "post", f"{SER}/{s['id']}/cancel", {"reason": "Otra vez"}, 409)["error"] == "nothing_to_cancel"


def test_series_idempotency_and_isolation(agenda):
    w = world(agenda)
    headers = {**agenda["ha"], "Idempotency-Key": "serie-0001-abcdef"}
    first = recurring(agenda, w, count=2, headers=headers)
    again = recurring(agenda, w, count=2, headers=headers)
    assert again["id"] == first["id"]
    with agenda["client"].application.app_context():
        assert len(db.session.scalars(select(AgendaAppointment.id)).all()) == 2
    r = agenda["client"].get(f"{SER}/{first['id']}", headers=agenda["hb"])
    assert r.status_code == 404  # otra empresa


# ------------------------------------------------------------------------------------------------ perfil

def test_client_profile_stats_and_history(agenda, monkeypatch):
    w = world(agenda)
    a1 = book(agenda, w, "10:00")
    cid = a1["client"]["id"]
    a2 = book(agenda, w, "12:00", client_id=cid, client=None)
    a3 = book(agenda, w, "16:00", client_id=cid, client=None)
    future = book(agenda, w, "10:00", client_id=cid, client=None, start_at=at("10:00", DAY + timedelta(days=7)))
    now = utc(DAY, "18:00")
    monkeypatch.setattr(booking, "_now", lambda n=None: now)
    call(agenda, "post", f"{AP}/{a1['id']}/status", {"status": "completed"})
    call(agenda, "post", f"{AP}/{a2['id']}/status", {"status": "no_show"})
    call(agenda, "post", f"{AP}/{a3['id']}/cancel", {"reason": "Avisó tarde"})

    p = call(agenda, "get", f"{CL}/{cid}")
    assert p["client"]["name"] == "Lucía Pérez" and p["client"]["phone"] == "669 111 2233"
    st = p["stats"]
    assert (st["total"], st["visits"], st["completed"], st["no_show"], st["canceled"], st["upcoming"]) == \
        (4, 1, 1, 1, 1, 1)
    assert st["spent_by_currency"] == {"MXN": "200.00"}
    assert st["last_visit_at"] == a1["start_at"] == st["first_visit_at"]
    assert st["favorite_service"]["count"] == 3 and st["favorite_professional"]["id"] == w["pro"]
    assert p["next_appointment"]["id"] == future["id"]
    assert [a["id"] for a in p["appointments"]] == [future["id"], a3["id"], a2["id"], a1["id"]]
    assert agenda["client"].get(f"{CL}/{cid}", headers=agenda["hb"]).status_code == 404
    assert call(agenda, "get", f"{CL}/999999", None, 404)["error"] == "client_not_found"


def test_update_client_contact_and_notes_is_audited_without_personal_values(agenda):
    w = world(agenda)
    cid = book(agenda, w, "10:00")["client"]["id"]
    p = call(agenda, "patch", f"{CL}/{cid}", {"email": "lucia@correo.mx", "whatsapp": "669 222 3344",
                                               "notes": "Alérgica al tinte"})
    assert p["client"]["email"] == "lucia@correo.mx" and p["client"]["notes"] == "Alérgica al tinte"
    with agenda["client"].application.app_context():
        audit = db.session.scalar(select(AuditEvent).where(AuditEvent.action == "agenda.client.updated"))
        assert audit.details["fields"] == ["email", "notes", "whatsapp"]
        assert "lucia@" not in str(audit.details)
    cases = [
        ({"email": "no-es-correo"}, 422, "invalid_email"),
        ({"phone": "abc"}, 422, "invalid_phone"),
        ({"first_name": ""}, 422, "required_field"),
        ({"phone": None, "email": None}, 422, "client_contact_required"),
        ({"status": "inactive"}, 422, "invalid_fields"),
        ({}, 422, "invalid_fields"),
    ]
    for payload, status, error in cases:
        assert call(agenda, "patch", f"{CL}/{cid}", payload, status)["error"] == error, payload


# ------------------------------------------------------------------------------------------------ iCalendar

def test_ics_escape_and_fold():
    assert ics.escape("a,b;c\\d\ne") == "a\\,b\\;c\\\\d\\ne"
    folded = ics.fold("SUMMARY:" + "ñ" * 80)
    lines = folded.split("\r\n")
    assert all(len(line.encode("utf-8")) <= 75 for line in lines) and all(line.startswith(" ") for line in lines[1:])
    assert "".join(lines[:1] + [line[1:] for line in lines[1:]]) == "SUMMARY:" + "ñ" * 80


def test_appointment_and_range_ics(agenda):
    w = world(agenda)
    a = book(agenda, w, "10:00", notes="Trae foto, del corte; gracias")
    other = book(agenda, w, "12:00")
    call(agenda, "post", f"{AP}/{other['id']}/cancel", {"reason": "No viene"})

    r = raw(agenda, f"{AP}/{a['id']}/ics")
    assert r.headers["Content-Type"].startswith("text/calendar")
    assert 'filename="cita-' in r.headers["Content-Disposition"] and r.headers["Cache-Control"] == "no-store"
    text = r.get_data(as_text=True)
    assert text.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n") and text.endswith("END:VCALENDAR\r\n")
    assert f"UID:agenda-appointment-{a['id']}@easiacc" in text
    assert "DTSTART:20300107T170000Z" in text and "DTEND:20300107T173000Z" in text
    assert "SUMMARY:Corte America/Mazatlan · Lucía Pérez" in text
    assert "Trae foto\\, del corte\\; gracias" in text.replace("\r\n ", "")
    assert "669" not in text  # sin teléfono del cliente

    q = f"/api/v1/agenda/calendar.ics?branch_id={w['branch']}&from={DAY.isoformat()}&to={DAY.isoformat()}"
    text = raw(agenda, q).get_data(as_text=True)
    assert text.count("BEGIN:VEVENT") == 1
    text = raw(agenda, q + "&include_canceled=true").get_data(as_text=True)
    assert text.count("BEGIN:VEVENT") == 2 and "STATUS:CANCELLED" in text
    assert raw(agenda, f"/api/v1/agenda/calendar.ics?from={DAY.isoformat()}&to={DAY.isoformat()}", 422)
    assert raw(agenda, q.replace(f"to={DAY.isoformat()}", f"to={(DAY + timedelta(days=62)).isoformat()}"), 422)
    assert agenda["client"].get(f"{AP}/{a['id']}/ics", headers=agenda["hb"]).status_code == 404


# ------------------------------------------------------------------------------------------------ permisos

@pytest.mark.parametrize("perm, method, path, payload", [
    ("agenda.create", "post", "/appointments/recurring", {}),
    ("agenda.create", "post", "/appointments/recurring/preview", {}),
    ("agenda.cancel", "post", "/series/1/cancel", {"reason": "abc"}),
    ("agenda.customers.read", "get", "/clients/1", None),
    ("agenda.customers.manage", "patch", "/clients/1", {"notes": "x"}),
    ("agenda.read", "get", "/appointments/1/ics", None),
    ("agenda.read", "get", "/calendar.ics?branch_id=1&from=2030-01-07&to=2030-01-07", None),
])
def test_permissions(agenda, perm, method, path, payload):
    drop_permission(agenda, perm)
    r = getattr(agenda["client"], method)(f"/api/v1/agenda{path}", json=payload, headers=agenda["ha"])
    assert r.status_code == 403
