"""AGENDA-PUBLIC-01: página pública de reservas, reserva en línea y gestión de la cita por enlace privado.

SQLite en memoria (fixtures existentes); nunca escribe en MySQL. La API pública usa la hora real (las reglas de
anticipación siempre se aplican), así que las fechas son relativas a hoy.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment, AgendaBookingPage
from app.models.crm import Client
from app.models.platform import AuditEvent
from app.services import agenda_public_service as portal
from tests.test_agenda_booking01_availability import (  # noqa: F401  (fixtures y ayudas)
    MAZ, agenda, call, client, pro, tenants, utc, world,
)
from tests.test_agenda_booking02_appointments import AP, history
from tests.test_agenda_core02_branches import drop_permission

BP = "/api/v1/agenda/booking-page"
PUB = "/api/v1/public/agenda"
DAY = (datetime.now(ZoneInfo(MAZ)) + timedelta(days=3)).date()
VISITOR = {"first_name": "Lucía", "last_name": "Pérez", "phone": "669 111 2233", "email": "lucia@correo.mx"}


@pytest.fixture(autouse=True)
def _fast_forms(tenants):
    tenants["client"].application.config["AGENDA_PUBLIC_MIN_FILL_SECONDS"] = 0


def at(hhmm, day=DAY):
    return utc(day, hhmm).isoformat() + "Z"


def anon(t, method, url, body=None, status=200, headers=None):
    r = getattr(t["client"], method)(url, json=body, headers=headers or {})
    assert r.status_code == status, (url, r.get_json())
    return r.json


PRIVACY = {"privacy_url": "https://barberia.example/privacidad"}


def publish(t, w=None, **extra):
    return call(t, "put", BP, {"slug": "barberia-centro", "enabled": True, **PRIVACY, **extra})


def page(t, slug="barberia-centro", status=200):
    return anon(t, "get", f"{PUB}/{slug}", status=status)


def reserve(t, w, hhmm="10:00", code=201, slug="barberia-centro", headers=None, **extra):
    token = page(t, slug)["form_token"]
    data = {"branch_id": w["branch"], "service_id": w["service"], "start_at": at(hhmm), "client": dict(VISITOR),
            "form_token": token, "accept_terms": True, **extra}
    return anon(t, "post", f"{PUB}/{slug}/bookings", data, code, headers)


def appointment(t, appointment_id):
    with t["client"].application.app_context():
        return db.session.get(AgendaAppointment, appointment_id)


def audits(t, action):
    with t["client"].application.app_context():
        return db.session.scalars(select(AuditEvent).where(AuditEvent.action == action)).all()


def booked_id(t):
    with t["client"].application.app_context():
        return db.session.scalars(select(AgendaAppointment.id).order_by(AgendaAppointment.id.desc())).first()


# ------------------------------------------------------------------------------------------------ panel

def test_page_defaults_update_and_audit(agenda):
    data = call(agenda, "get", BP)
    assert data["configured"] is False and data["enabled"] is False and data["show_prices"] is True
    assert data["url"].endswith("/reservar/" + data["slug"])
    saved = call(agenda, "put", BP, {"slug": "Barberia-Centro", "enabled": True, "headline": "Reserva tu corte",
                                     "welcome_text": "Te esperamos", "auto_confirm": True, "show_prices": False,
                                     **PRIVACY})
    assert saved["slug"] == "barberia-centro" and saved["enabled"] and saved["auto_confirm"]
    assert saved["show_prices"] is False and saved["url"].endswith("/reservar/barberia-centro")
    assert call(agenda, "get", BP)["headline"] == "Reserva tu corte"
    [event] = audits(agenda, "agenda.booking_page.updated")
    assert set(event.details["fields"]) >= {"slug", "enabled", "headline"} and event.details["enabled"] is True


@pytest.mark.parametrize("slug,code,error", [
    ("a", 422, "invalid_slug"), ("con espacios", 422, "invalid_slug"), ("doble--guion", 422, "invalid_slug"),
    ("-inicio", 422, "invalid_slug"), ("reservar", 409, "slug_reserved"), (123, 422, "invalid_slug"),
])
def test_slug_validation(agenda, slug, code, error):
    assert call(agenda, "put", BP, {"slug": slug}, code)["error"] == error


def test_slug_is_unique_across_tenants_and_fields_are_validated(agenda):
    publish(agenda)
    r = agenda["client"].put(BP, json={"slug": "barberia-centro"}, headers=agenda["hb"])
    assert r.status_code == 409 and r.json["error"] == "slug_taken"
    assert call(agenda, "put", BP, {"enabled": "si"}, 422)["error"] == "invalid_boolean"
    assert call(agenda, "put", BP, {"color": "#000"}, 422)["error"] == "invalid_fields"
    assert call(agenda, "put", BP, {"headline": "x" * 121}, 422)["error"] == "field_too_long"


def test_page_requires_permissions(agenda):
    drop_permission(agenda, "agenda.settings.manage")
    assert call(agenda, "put", BP, {"enabled": True}, 403)["error"]
    assert call(agenda, "get", BP)["configured"] is False  # leer solo pide agenda.read


def test_qr_png_and_svg(agenda):
    publish(agenda)
    r = agenda["client"].get(f"{BP}/qr.png", headers=agenda["ha"])
    assert r.status_code == 200 and r.mimetype == "image/png" and r.data[:4] == b"\x89PNG"
    r = agenda["client"].get(f"{BP}/qr.svg", headers=agenda["ha"])
    assert r.status_code == 200 and b"<svg" in r.data
    assert agenda["client"].get(f"{BP}/qr.gif", headers=agenda["ha"]).status_code == 404


# ------------------------------------------------------------------------------------------------ página pública

def test_public_page_lists_only_online_offer(agenda):
    w = world(agenda)
    hidden = call(agenda, "post", "/api/v1/agenda/services", {
        "name": "Solo en mostrador", "duration_minutes": 30, "price": "100", "branch_ids": [w["branch"]],
        "online_booking": False}, 201)
    pro(agenda, w["branch"], hidden["id"], "Beto")
    offline = pro(agenda, w["branch"], w["service"], "Carla")
    call(agenda, "patch", f"/api/v1/agenda/professionals/{offline}", {"online_booking": False})
    publish(agenda, headline="Hola")
    data = page(agenda)
    assert data["business_name"] and data["headline"] == "Hola" and data["form_token"]
    [branch] = data["branches"]
    assert [s["id"] for s in branch["services"]] == [w["service"]]
    assert [p["id"] for p in branch["services"][0]["professionals"]] == [w["pro"]]
    assert branch["services"][0]["price"] == "200.00" and branch["services"][0]["price_max"] == "200.00"
    pro(agenda, w["branch"], w["service"], "Dora", link={"custom_price": "260"})
    svc = page(agenda)["branches"][0]["services"][0]
    assert (svc["price"], svc["price_max"]) == ("200.00", "260.00")
    assert "email" not in str(data) and "phone" not in str(branch["services"])


def test_public_page_hidden_when_disabled_unknown_or_without_agenda(agenda):
    assert page(agenda, "no-existe", 404)["error"] == "booking_page_not_found"
    call(agenda, "put", BP, {"slug": "barberia-centro", "enabled": False})
    assert page(agenda, status=404)["error"] == "booking_page_not_found"
    publish(agenda)
    page(agenda)
    with agenda["client"].application.app_context():
        from app.models.tenant import Tenant
        db.session.get(Tenant, agenda["a"]).status = "suspended"
        db.session.commit()
    assert page(agenda, status=404)["error"] == "booking_page_not_found"


def test_public_page_hidden_without_agenda_access(agenda, monkeypatch):
    publish(agenda)
    monkeypatch.setattr("app.services.suite_service.app_access", lambda tenant_id, code: (False, "flag_off"))
    assert page(agenda, status=404)["error"] == "booking_page_not_found"


def test_public_availability_is_online_only_and_can_hide_prices(agenda):
    w = world(agenda)
    publish(agenda, show_prices=False)
    q = f"branch_id={w['branch']}&service_id={w['service']}&from={DAY.isoformat()}"
    result = anon(agenda, "get", f"{PUB}/barberia-centro/availability?{q}")
    slot = result["days"][0]["slots"][0]
    assert slot["start_local"] == "10:00" and "price" not in slot["professionals"][0]
    assert "eligible_professionals" not in result and result["apply_policy"] is True and result["online_only"]
    assert "price" not in page(agenda)["branches"][0]["services"][0]
    assert anon(agenda, "get", f"{PUB}/barberia-centro/availability?{q}&days=8", status=422)["error"] == "invalid_days"
    call(agenda, "patch", f"/api/v1/agenda/services/{w['service']}", {"online_booking": False})
    assert anon(agenda, "get", f"{PUB}/barberia-centro/availability?{q}", status=409)["error"] \
        == "service_not_bookable_online"


# ------------------------------------------------------------------------------------------------ reservar

def test_public_booking_creates_pending_appointment_and_private_link(agenda):
    w = world(agenda)
    publish(agenda)
    r = reserve(agenda, w, notes="Primera vez")
    b = r["booking"]
    assert b["status"] == "pending_confirmation" and b["start_local"] == "10:00" and b["can_cancel"]
    assert b["client_first_name"] == "Lucía" and "client" not in b and "history" not in b
    assert r["manage_url"].endswith("/reservar/cita#" + r["manage_token"]) and len(r["manage_token"]) >= 40
    appt = appointment(agenda, booked_id(agenda))
    assert appt.source == "portal" and appt.created_by is None and appt.notes == "Primera vez"
    assert appt.public_token_hash == portal.token_hash(r["manage_token"]) and r["manage_token"] not in str(
        appt.public_token_hash)
    assert history(agenda, appt.id) == [("created", None, "pending_confirmation")]
    [event] = audits(agenda, "agenda.appointment.booked_online")
    assert event.actor_user_id is None and event.details["new_client"] is True
    # El panel ve la cita y el horario ya no está libre en el portal.
    listed = call(agenda, "get", f"{AP}?from={DAY.isoformat()}&to={DAY.isoformat()}")["items"]
    assert [a["source"] for a in listed] == ["portal"]
    assert reserve(agenda, w, code=409)["error"] == "slot_unavailable"


def test_auto_confirm_and_deposit_requires_manual_confirmation(agenda):
    w = world(agenda)
    publish(agenda, auto_confirm=True)
    assert reserve(agenda, w, "10:00")["booking"]["status"] == "confirmed"
    call(agenda, "patch", f"/api/v1/agenda/services/{w['service']}", {"deposit_type": "fixed", "deposit_value": "50"})
    assert reserve(agenda, w, "11:00")["booking"]["status"] == "pending_confirmation"
    assert history(agenda, booked_id(agenda)) == [("created", None, "pending_confirmation")]


def test_existing_client_is_reused_without_exposing_or_changing_it(agenda):
    w = world(agenda)
    publish(agenda)
    with agenda["client"].application.app_context():
        c = Client(tenant_id=agenda["a"], client_type="individual", status="active", first_name="Lucía Original",
                   email="LUCIA@correo.mx", phone="669 000 0000")
        db.session.add(c)
        db.session.commit()
        cid = c.id
    r = reserve(agenda, w, client={**VISITOR, "first_name": "Otra"})
    assert r["booking"]["client_first_name"] == "Lucía"  # nombre guardado del cliente, no el enviado
    appt = appointment(agenda, booked_id(agenda))
    assert appt.client_id == cid
    with agenda["client"].application.app_context():
        assert db.session.get(Client, cid).first_name == "Lucía Original"
        assert db.session.scalar(select(db.func.count(Client.id)).where(Client.tenant_id == agenda["a"])) == 1
    assert audits(agenda, "agenda.appointment.booked_online")[0].details["new_client"] is False


def test_public_booking_validation_and_anti_bot(agenda):
    w = world(agenda)
    publish(agenda)
    cases = [
        ({"client": {**VISITOR, "email": None}}, 422, "client_contact_required"),
        ({"client": {**VISITOR, "email": "x"}}, 422, "invalid_email"),
        ({"client": {**VISITOR, "id": 1}}, 422, "invalid_field"),
        ({"status": "confirmed"}, 422, "invalid_fields"),
        ({"client_id": 1}, 422, "invalid_fields"),
        ({"company_url": "http://spam"}, 400, "invalid_request"),
        ({"form_token": "falso"}, 400, "form_expired"),
        ({"start_at": "2030-01-01T10:00:00"}, 422, "invalid_start_at"),
    ]
    for extra, code, error in cases:
        assert reserve(agenda, w, code=code, **extra)["error"] == error, extra
    # Token de otra página.
    call(agenda, "put", BP, {"slug": "otra-pagina"})
    token = page(agenda, "otra-pagina")["form_token"]
    call(agenda, "put", BP, {"slug": "barberia-centro"})
    data = {"branch_id": w["branch"], "service_id": w["service"], "start_at": at("10:00"), "client": VISITOR,
            "form_token": token, "accept_terms": True}
    assert anon(agenda, "post", f"{PUB}/barberia-centro/bookings", data, 400)["error"] == "form_expired"
    # Llenado demasiado rápido.
    agenda["client"].application.config["AGENDA_PUBLIC_MIN_FILL_SECONDS"] = 60
    assert reserve(agenda, w, code=429)["error"] == "too_fast"
    agenda["client"].application.config["AGENDA_PUBLIC_MIN_FILL_SECONDS"] = 0
    assert booked_id(agenda) is None


def test_turnstile_is_checked_when_configured(agenda, monkeypatch):
    w = world(agenda)
    publish(agenda)
    monkeypatch.setattr("app.api.public_site._turnstile_ok", lambda token: token == "ok")
    assert reserve(agenda, w, code=400)["error"] == "captcha_failed"
    reserve(agenda, w, turnstile_token="ok")


def test_public_booking_respects_policy_and_online_professionals(agenda):
    w = world(agenda)
    publish(agenda)
    past = (datetime.now(ZoneInfo(MAZ)) - timedelta(days=1)).date()
    assert reserve(agenda, w, start_at=at("10:00", past), code=409)["error"] == "slot_unavailable"
    far = DAY + timedelta(days=90)  # más allá de max_advance_days (60)
    assert reserve(agenda, w, start_at=at("10:00", far), code=409)["error"] == "slot_unavailable"
    call(agenda, "patch", f"/api/v1/agenda/professionals/{w['pro']}", {"online_booking": False})
    assert reserve(agenda, w, code=409)["error"] == "slot_unavailable"


def test_public_booking_idempotency(agenda):
    w = world(agenda)
    publish(agenda)
    first = reserve(agenda, w, headers={"Idempotency-Key": "pub-1"})
    again = reserve(agenda, w, headers={"Idempotency-Key": "pub-1"})
    assert again == first
    with agenda["client"].application.app_context():
        assert len(db.session.scalars(select(AgendaAppointment.id)).all()) == 1


# ------------------------------------------------------------------------------------------------ enlace privado

def manage(t, token, action="view", body=None, status=200):
    return anon(t, "post", f"{PUB}/manage/{action}", {"token": token, **(body or {})}, status)


def test_manage_view_cancel_and_audit(agenda):
    w = world(agenda)
    publish(agenda)
    token = reserve(agenda, w)["manage_token"]
    view = manage(agenda, token)
    assert view["service_name"] and view["branch"]["name"] and view["can_cancel"] and view["can_reschedule"]
    assert "client" not in view and "notes" not in view
    assert manage(agenda, "x" * 43, status=404)["error"] == "booking_not_found"
    assert manage(agenda, None, status=404)["error"] == "booking_not_found"
    assert anon(agenda, "post", f"{PUB}/manage/view", [token], 422)["error"] == "invalid_fields"
    canceled = manage(agenda, token, "cancel")
    assert canceled["status"] == "canceled" and canceled["can_cancel"] is False
    appt = appointment(agenda, booked_id(agenda))
    assert appt.cancel_reason == "Cancelada por el cliente en línea"
    assert history(agenda, appt.id)[-1] == ("status_changed", "pending_confirmation", "canceled")
    assert audits(agenda, "agenda.appointment.canceled_online")[0].actor_user_id is None
    assert manage(agenda, token, "cancel", status=409)["error"] == "self_service_closed"
    assert manage(agenda, token, "cancel", {"motivo": "x"}, 422)["error"] == "invalid_fields"


def test_manage_closes_inside_min_advance(agenda):
    w = world(agenda)
    publish(agenda, cancel_notice_minutes=43200)  # 30 días de aviso para cancelar en línea
    token = reserve(agenda, w)["manage_token"]
    view = manage(agenda, token)
    assert view["can_cancel"] is False and view["can_reschedule"] is False
    assert manage(agenda, token, "cancel", status=409)["error"] == "self_service_closed"


def test_manage_reschedule_uses_same_engine(agenda):
    w = world(agenda)
    publish(agenda)
    token = reserve(agenda, w, "10:00")["manage_token"]
    slots = manage(agenda, token, "availability", {"from": DAY.isoformat()})["days"][0]["slots"]
    assert "10:00" in [s["start_local"] for s in slots]  # su propio horario cuenta como libre
    moved = manage(agenda, token, "reschedule", {"start_at": at("12:00")})
    assert moved["start_local"] == "12:00"
    appt = appointment(agenda, booked_id(agenda))
    assert history(agenda, appt.id)[-1][0] == "rescheduled"
    assert audits(agenda, "agenda.appointment.rescheduled_online")
    # Otro visitante toma las 10:00 (ya libre); la cita no puede ir a un horario ocupado.
    reserve(agenda, w, "10:00", client={**VISITOR, "email": "otro@correo.mx", "phone": "669 222 3344"})
    assert manage(agenda, token, "reschedule", {"start_at": at("10:00")}, 409)["error"] == "slot_unavailable"
    assert manage(agenda, token, "reschedule", {"start_at": at("13:00"), "x": 1}, 422)["error"] \
        == "invalid_fields"


def test_manage_reschedule_requires_enabled_page(agenda):
    w = world(agenda)
    publish(agenda)
    token = reserve(agenda, w)["manage_token"]
    call(agenda, "put", BP, {"enabled": False})
    view = manage(agenda, token)
    assert view["can_cancel"] is True and view["can_reschedule"] is False
    assert manage(agenda, token, "reschedule", {"start_at": at("12:00")}, 409)["error"] \
        == "self_service_closed"
    manage(agenda, token, "cancel")


def test_staff_cancel_closes_link_and_tenant_isolation(agenda):
    w = world(agenda)
    publish(agenda)
    token = reserve(agenda, w)["manage_token"]
    appt_id = booked_id(agenda)
    # La empresa B no ve la cita de A.
    r = agenda["client"].get(f"{AP}/{appt_id}", headers=agenda["hb"])
    assert r.status_code == 404
    call(agenda, "post", f"{AP}/{appt_id}/cancel", {"reason": "Cerrado por lluvia"})
    assert manage(agenda, token)["can_cancel"] is False


def test_public_endpoints_need_no_session_and_send_no_store(agenda):
    w = world(agenda)
    publish(agenda)
    r = agenda["client"].get(f"{PUB}/barberia-centro")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert r.headers["X-Robots-Tag"] == "noindex"
    with agenda["client"].application.app_context():
        assert db.session.get(AgendaBookingPage, agenda["a"]).slug == "barberia-centro"
