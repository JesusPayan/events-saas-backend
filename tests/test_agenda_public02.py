"""AGENDA-PUBLIC-02: políticas de cancelación, aviso de privacidad del negocio y consentimiento al reservar en línea.

SQLite en memoria (fixtures existentes); nunca escribe en MySQL.
"""
import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment, AgendaBookingPage, AgendaPolicyVersion
from app.models.platform import AuditEvent
from tests.test_agenda_booking01_availability import (  # noqa: F401  (fixtures y ayudas)
    agenda, call, client, tenants, world,
)
from tests.test_agenda_booking02_appointments import AP
from tests.test_agenda_core02_branches import drop_permission
from tests.test_agenda_public01 import (  # noqa: F401
    BP, PRIVACY, PUB, VISITOR, _fast_forms, anon, at, booked_id, manage, page, publish, reserve,
)

POLICY = "Cancela con 24 horas de anticipación.\nSi no llegas, se cobra el anticipo."


def versions(t):
    with t["client"].application.app_context():
        return db.session.scalars(select(AgendaPolicyVersion).order_by(AgendaPolicyVersion.id)).all()


def appointment(t, appointment_id):
    with t["client"].application.app_context():
        return db.session.get(AgendaAppointment, appointment_id)


# ------------------------------------------------------------------------------------------------ configuración

def test_policy_fields_are_saved_with_line_breaks_and_defaults(agenda):
    data = call(agenda, "get", BP)
    assert data["has_privacy_notice"] is False and data["max_online_reschedules"] == 2
    assert data["cancel_notice_minutes"] is None and data["effective_cancel_notice_minutes"] == 60  # anticipación mínima
    assert data["min_advance_minutes"] == 60
    saved = call(agenda, "put", BP, {"privacy_text": "Responsable: Barbería Demo.\n\n\n\nFinalidad: agendar citas.",
                                     "policy_text": POLICY + "  ", "cancel_notice_minutes": 1440,
                                     "max_online_reschedules": 1})
    assert saved["privacy_text"] == "Responsable: Barbería Demo.\n\nFinalidad: agendar citas."
    assert saved["policy_text"] == POLICY and saved["effective_cancel_notice_minutes"] == 1440
    assert saved["max_online_reschedules"] == 1 and saved["has_privacy_notice"] is True
    assert call(agenda, "put", BP, {"cancel_notice_minutes": None})["effective_cancel_notice_minutes"] == 60
    with agenda["client"].application.app_context():
        event = db.session.scalars(select(AuditEvent).where(AuditEvent.action == "agenda.booking_page.updated")
                                   .order_by(AuditEvent.id)).all()[0]
        assert "privacy_text" in event.details["fields"] and "Finalidad" not in str(event.details)


@pytest.mark.parametrize("payload,error", [
    ({"privacy_url": "http://inseguro.mx/aviso"}, "invalid_url"),
    ({"privacy_url": "javascript:alert(1)"}, "invalid_url"),
    ({"privacy_url": "https://a.mx/" + "x" * 300}, "invalid_url"),
    ({"privacy_url": "https://a.mx/con espacio"}, "invalid_url"),
    ({"privacy_text": "x" * 10001}, "field_too_long"),
    ({"policy_text": "x" * 3001}, "field_too_long"),
    ({"policy_text": 5}, "invalid_field"),
    ({"cancel_notice_minutes": -1}, "invalid_number"),
    ({"cancel_notice_minutes": 43201}, "invalid_number"),
    ({"cancel_notice_minutes": True}, "invalid_number"),
    ({"max_online_reschedules": 6}, "invalid_number"),
    ({"max_online_reschedules": None}, "invalid_number"),
])
def test_policy_validation(agenda, payload, error):
    assert call(agenda, "put", BP, payload, 422)["error"] == error


def test_page_cannot_be_published_without_privacy_notice(agenda):
    r = call(agenda, "put", BP, {"slug": "barberia-centro", "enabled": True}, 409)
    assert r["error"] == "privacy_notice_required" and r["field"] == "privacy_text"
    with agenda["client"].application.app_context():
        assert db.session.get(AgendaBookingPage, agenda["a"]) is None  # nada se guardó
    publish(agenda)
    assert call(agenda, "put", BP, {"privacy_url": None}, 409)["error"] == "privacy_notice_required"
    assert call(agenda, "put", BP, {"privacy_url": None, "privacy_text": "Aviso propio"})["has_privacy_notice"]
    # Una página publicada antes de esta regla (sin aviso) no responde en público.
    with agenda["client"].application.app_context():
        row = db.session.get(AgendaBookingPage, agenda["a"])
        row.privacy_text = None
        db.session.commit()
    assert page(agenda, status=404)["error"] == "booking_page_not_found"


def test_public_page_shows_privacy_and_policy(agenda):
    world(agenda)
    publish(agenda, policy_text=POLICY, cancel_notice_minutes=1440, max_online_reschedules=1)
    data = page(agenda)
    assert data["privacy"] == {"url": PRIVACY["privacy_url"], "text": None}
    assert data["policy"] == {"text": POLICY, "cancel_notice_minutes": 1440, "max_online_reschedules": 1}


# ------------------------------------------------------------------------------------------------ consentimiento

def test_booking_requires_accepting_terms(agenda):
    w = world(agenda)
    publish(agenda)
    for value in (None, False, "si", 1):
        extra = {} if value is None else {"accept_terms": value}
        data = {"branch_id": w["branch"], "service_id": w["service"], "start_at": at("10:00"), "client": VISITOR,
                "form_token": page(agenda)["form_token"], **extra}
        r = anon(agenda, "post", f"{PUB}/barberia-centro/bookings", data, 422)
        assert r["error"] == "terms_not_accepted" and r["field"] == "accept_terms"
    assert booked_id(agenda) is None


def test_consent_is_stored_with_an_immutable_version(agenda):
    w = world(agenda)
    publish(agenda, policy_text=POLICY)
    r = reserve(agenda, w, "10:00")
    first = appointment(agenda, booked_id(agenda))
    assert first.policy_version_id and first.consent_at is not None
    assert r["booking"]["policy"]["text"] == POLICY and r["booking"]["policy"]["accepted_at"]
    reserve(agenda, w, "11:00", client={**VISITOR, "email": "otra@correo.mx", "phone": "669 000 1111"})
    assert appointment(agenda, booked_id(agenda)).policy_version_id == first.policy_version_id  # misma versión
    call(agenda, "put", BP, {"policy_text": "Nueva política"})
    reserve(agenda, w, "12:00", client={**VISITOR, "email": "tercera@correo.mx", "phone": "669 000 2222"})
    assert appointment(agenda, booked_id(agenda)).policy_version_id != first.policy_version_id
    [old, new] = versions(agenda)
    assert old.policy_text == POLICY and new.policy_text == "Nueva política"  # la anterior no cambia
    with agenda["client"].application.app_context():
        event = db.session.scalars(select(AuditEvent).where(AuditEvent.action == "agenda.appointment.booked_online")
                                   .order_by(AuditEvent.id)).first()
        assert event.details["policy_version_id"] == old.id


def test_staff_sees_consent_and_the_accepted_version(agenda):
    w = world(agenda)
    publish(agenda, policy_text=POLICY)
    reserve(agenda, w)
    detail = call(agenda, "get", f"{AP}/{booked_id(agenda)}")
    consent = detail["consent"]
    assert consent["policy_version_id"] and consent["accepted_at"]
    version = call(agenda, "get", f"/api/v1/agenda/policy-versions/{consent['policy_version_id']}")
    assert version["policy_text"] == POLICY and version["privacy_url"] == PRIVACY["privacy_url"]
    assert version["cancel_notice_minutes"] == 60 and len(version["content_hash"]) == 64
    r = agenda["client"].get(f"/api/v1/agenda/policy-versions/{consent['policy_version_id']}", headers=agenda["hb"])
    assert r.status_code == 404 and r.json["error"] == "policy_version_not_found"
    drop_permission(agenda, "agenda.read")
    r = agenda["client"].get(f"/api/v1/agenda/policy-versions/{consent['policy_version_id']}", headers=agenda["ha"])
    assert r.status_code == 403


def test_panel_bookings_have_no_consent(agenda):
    w = world(agenda)
    created = call(agenda, "post", AP, {"branch_id": w["branch"], "service_id": w["service"], "start_at": at("10:00"),
                                        "client": {"first_name": "Ana", "phone": "6691112233"}}, 201)
    assert created["consent"] is None


# ------------------------------------------------------------------------------------------------ política aplicada

def test_accepted_notice_applies_even_if_the_business_changes_it_later(agenda):
    w = world(agenda)
    publish(agenda, cancel_notice_minutes=60)
    token = reserve(agenda, w, "10:00")["manage_token"]
    call(agenda, "put", BP, {"cancel_notice_minutes": 43200})
    assert manage(agenda, token)["can_cancel"] is True  # la versión aceptada sigue rigiendo
    late = reserve(agenda, w, "11:00", client={**VISITOR, "email": "nueva@correo.mx", "phone": "669 333 4444"})
    assert late["booking"]["can_cancel"] is False and late["booking"]["policy"]["cancel_notice_minutes"] == 43200
    assert manage(agenda, late["manage_token"], "cancel", status=409)["error"] == "self_service_closed"


def test_online_reschedule_limit(agenda):
    w = world(agenda)
    publish(agenda, max_online_reschedules=1)
    token = reserve(agenda, w, "10:00")["manage_token"]
    view = manage(agenda, token)
    assert view["reschedules_left"] == 1 and view["can_reschedule"] is True
    moved = manage(agenda, token, "reschedule", {"start_at": at("12:00")})
    assert moved["reschedules_left"] == 0 and moved["can_reschedule"] is False and moved["can_cancel"] is True
    assert manage(agenda, token, "reschedule", {"start_at": at("13:00")}, 409)["error"] == "reschedule_limit_reached"
    # Lo que mueve el personal no cuenta contra el cliente.
    call(agenda, "post", f"{AP}/{booked_id(agenda)}/reschedule", {"start_at": at("16:00")})
    assert manage(agenda, token)["reschedules_left"] == 0
    manage(agenda, token, "cancel")


def test_zero_online_reschedules(agenda):
    w = world(agenda)
    publish(agenda, max_online_reschedules=0)
    token = reserve(agenda, w)["manage_token"]
    view = manage(agenda, token)
    assert view["can_reschedule"] is False and view["can_cancel"] is True
    assert manage(agenda, token, "reschedule", {"start_at": at("12:00")}, 409)["error"] == "reschedule_limit_reached"


def test_version_rows_are_per_tenant(agenda):
    w = world(agenda)
    publish(agenda)
    reserve(agenda, w)
    with agenda["client"].application.app_context():
        assert db.session.scalar(select(func.count(AgendaPolicyVersion.id))
                                 .where(AgendaPolicyVersion.tenant_id == agenda["b"])) == 0
