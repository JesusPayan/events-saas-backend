"""AGENDA-QA-01: los listados de Agenda no hacen una consulta por cita (N+1).

Con ~24,000 citas en MySQL la lista de 30 días hacía 1,513 consultas y el corte de caja 5,172 (ver
`docs/agenda/AGENDA-QA-01.md`). `agenda_booking_service.prefetch` carga profesionales, clientes, sucursales y conceptos
por lotes. Aquí se fija que el número de consultas no crece con el número de citas.
"""
from sqlalchemy import event

from app.extensions import db
from tests.test_agenda_booking01_availability import agenda, call, client, tenants, world  # noqa: F401
from tests.test_agenda_booking02_appointments import AP, DAY, at
from tests.test_agenda_core01_suite import agenda_ready  # noqa: F401

HOURS = ["09:00", "10:00", "11:00", "12:00", "13:00", "16:00", "17:00", "18:00", "19:00"]
DAY_QS = f"from={DAY.isoformat()}&to={DAY.isoformat()}"
URLS = {
    "lista de citas": f"{AP}?{DAY_QS}",
    "corte de caja": "/api/v1/agenda/payments",  # cobros de hoy (se registran ahora)
    "calendario": "/api/v1/agenda/calendar?branch_id={branch}&date=" + DAY.isoformat() + "&view=day",
}


def _book(t, w, hhmm, n):
    a = call(t, "post", AP, {"branch_id": w["branch"], "service_id": w["service"], "start_at": at(hhmm),
                             "client": {"first_name": f"Cliente {n}", "phone": f"66900000{n:02d}"}}, 201)
    call(t, "post", f"{AP}/{a['id']}/payments", {"amount": "50", "method": "cash"}, 201)


def _queries(t, url):
    app = t["client"].application
    count = {"n": 0}

    def _count(*_a, **_k):
        count["n"] += 1

    with app.app_context():
        engine = db.engine
    event.listen(engine, "before_cursor_execute", _count)
    try:
        data = call(t, "get", url)
    finally:
        event.remove(engine, "before_cursor_execute", _count)
    return count["n"], data


def test_list_report_and_calendar_queries_do_not_grow_per_appointment(agenda):
    w = world(agenda, pro_hours=(("09:00", "20:00"),))
    urls = {k: v.format(branch=w["branch"]) for k, v in URLS.items()}
    for n, hhmm in enumerate(HOURS[:2]):
        _book(agenda, w, hhmm, n)
    few = {k: _queries(agenda, u) for k, u in urls.items()}
    for n, hhmm in enumerate(HOURS[2:], start=2):
        _book(agenda, w, hhmm, n)
    many = {k: _queries(agenda, u) for k, u in urls.items()}

    assert len(many["lista de citas"][1]["items"]) == len(HOURS)
    assert len(many["corte de caja"][1]["items"]) == len(HOURS)
    for name in urls:
        # Mismo número de consultas con 2 que con 9 citas (cada una con cliente distinto y un cobro).
        assert many[name][0] == few[name][0], (name, few[name][0], many[name][0])
