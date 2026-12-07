"""AGENDA-NOTIF-01: avisos a clientes de Agenda (correo y WhatsApp en sandbox) y recordatorios.

SQLite en memoria (fixtures existentes). Nunca envía correos ni mensajes reales: ``send_email`` se sustituye y WhatsApp
usa el adaptador ``memory`` (Cloud API simulada con ``requests.post`` falso).
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment
from app.models.agenda_notifications import AgendaNotification
from app.models.modules import FeatureFlag
from app.services import agenda_notification_service as svc
from app.services import agenda_whatsapp as wa
from app.services.email_service import EmailDeliveryError
from tests.test_agenda_booking01_availability import (  # noqa: F401  (fixtures y ayudas)
    agenda, call, client, tenants, world,
)
from tests.test_agenda_booking02_appointments import AP
from tests.test_agenda_core02_branches import drop_permission
from tests.test_agenda_public01 import (  # noqa: F401
    DAY, PUB, _fast_forms, anon, at, audits, booked_id, manage, publish, reserve,
)

SETTINGS = "/api/v1/agenda/notification-settings"
KEY = Fernet.generate_key().decode()


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Outbox:
    def __init__(self):
        self.sent, self.fail = [], 0

    def __call__(self, *, to_email, subject, text_body, sender_name=None, reply_to=None):
        if self.fail:
            self.fail -= 1
            raise EmailDeliveryError("No se pudo entregar el correo")
        self.sent.append({"to": to_email, "subject": subject, "body": text_body, "sender_name": sender_name,
                          "reply_to": reply_to})


@pytest.fixture
def mail(agenda, monkeypatch):
    agenda["client"].application.config.update(AGENDA_LINK_KEYS=KEY, FRONTEND_PUBLIC_URL="https://demo.easiacc.com",
                                               AGENDA_PUBLIC_BASE_URL="", AGENDA_WHATSAPP_BACKEND="disabled")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "avisos@easiacc.test")
    box = Outbox()
    with patch("app.services.email_service.send_email", box):
        yield box


def run(t, now=None):
    with t["client"].application.app_context():
        return svc.run(now=now)


def rows(t, appointment_id=None):
    with t["client"].application.app_context():
        q = select(AgendaNotification).order_by(AgendaNotification.id)
        if appointment_id is not None:
            q = q.where(AgendaNotification.appointment_id == appointment_id)
        out = db.session.scalars(q).all()
        for r in out:
            db.session.expunge(r)
        return out


def appt(t, appointment_id):
    with t["client"].application.app_context():
        a = db.session.get(AgendaAppointment, appointment_id)
        db.session.expunge(a)
        return a


def set_created(t, appointment_id, when):
    with t["client"].application.app_context():
        db.session.get(AgendaAppointment, appointment_id).created_at = when
        db.session.commit()


def set_flag(t, code, enabled):
    with t["client"].application.app_context():
        flag = db.session.get(FeatureFlag, code)
        if flag is None:
            db.session.add(FeatureFlag(code=code, enabled=enabled, description=code))
        else:
            flag.enabled = enabled
        db.session.commit()


def panel_booking(t, w, hhmm="10:00", client=None, **extra):
    body = {"branch_id": w["branch"], "service_id": w["service"], "start_at": at(hhmm),
            "client": client or {"first_name": "Ana", "phone": "6691112233"}, **extra}
    return call(t, "post", AP, body, 201)["id"]


def whatsapp_on(t):
    t["client"].application.config["AGENDA_WHATSAPP_BACKEND"] = "memory"
    set_flag(t, "agenda.whatsapp", True)
    wa.OUTBOX.clear()


# ------------------------------------------------------------------------------------------------ configuración

def test_settings_defaults_update_validation_and_audit(agenda, mail):
    data = call(agenda, "get", SETTINGS)
    assert data == {"email_enabled": True, "remind_24h": True, "remind_2h": False, "whatsapp_enabled": False,
                    "extra_message": None, "email_available": True, "whatsapp_available": False,
                    "links_available": True}
    saved = call(agenda, "patch", SETTINGS, {"remind_2h": True, "extra_message": "  Llega 5 minutos antes.  "})
    assert saved["remind_2h"] is True and saved["extra_message"] == "Llega 5 minutos antes."
    assert call(agenda, "patch", SETTINGS, {"remind_2h": "si"}, 422)["error"] == "invalid_field"
    assert call(agenda, "patch", SETTINGS, {"sms": True}, 422)["error"] == "invalid_fields"
    assert call(agenda, "patch", SETTINGS, {}, 422)["error"] == "invalid_fields"
    assert call(agenda, "patch", SETTINGS, {"extra_message": "x" * 301}, 422)["error"] == "field_too_long"
    r = call(agenda, "patch", SETTINGS, {"whatsapp_enabled": True}, 409)
    assert r["error"] == "whatsapp_unavailable"
    event = audits(agenda, "agenda.notifications.settings_updated")[0]
    assert event.details["changed"] == ["extra_message", "remind_2h"] and event.details["remind_2h"] is True
    assert "extra_message" not in event.details  # el texto no va a la auditoría
    drop_permission(agenda, "agenda.settings.manage")
    assert call(agenda, "patch", SETTINGS, {"remind_2h": False}, 403)["error"]
    assert call(agenda, "get", SETTINGS)["remind_2h"] is True  # consultar solo pide agenda.read
    other = agenda["client"].get(SETTINGS, headers=agenda["hb"]).json
    assert other["remind_2h"] is False  # cada empresa tiene su configuración


# ------------------------------------------------------------------------------------------------ portal

def test_portal_booking_sends_confirmation_with_private_link(agenda, mail):
    w = world(agenda)
    publish(agenda, auto_confirm=True)
    assert anon(agenda, "get", f"{PUB}/barberia-centro")["notifications"] == {"mail": True, "whatsapp": False}
    result = reserve(agenda, w)
    aid = booked_id(agenda)
    queued = rows(agenda, aid)
    assert [(n.event, n.channel, n.status) for n in queued] == [("created", "email", "queued")]
    assert run(agenda)["sent"] == 1
    sent = mail.sent[0]
    assert sent["to"] == "lucia@correo.mx" and sent["sender_name"].endswith("(EasiAcc Agenda)")
    assert sent["subject"].startswith("Tu cita en") and sent["subject"].endswith("está confirmada")
    assert result["manage_url"] in sent["body"] and "Hola Lucía:" in sent["body"]
    assert "Hora: 10:00 a.m. a 10:30 a.m. (hora local)" in sent["body"]
    assert "Precio: $200.00 MXN" in sent["body"] and "No compartas este enlace" in sent["body"]
    stored = rows(agenda, aid)[0]
    assert stored.status == "sent" and stored.appointment_status == "confirmed" and stored.attempts == 1
    assert result["manage_token"] not in stored.body and svc.LINK_PLACEHOLDER in stored.body
    with agenda["client"].application.app_context():
        enc = db.session.get(AgendaAppointment, aid).public_token_enc
    assert enc and result["manage_token"] not in enc
    assert run(agenda)["sent"] == 0 and len(mail.sent) == 1  # no se reenvía


def test_without_link_keys_the_notice_has_no_link(agenda, mail):
    agenda["client"].application.config["AGENDA_LINK_KEYS"] = ""
    w = world(agenda)
    publish(agenda, auto_confirm=True)
    result = reserve(agenda, w)
    assert appt(agenda, booked_id(agenda)).public_token_enc is None
    run(agenda)
    body = mail.sent[0]["body"]
    assert result["manage_token"] not in body and "usa el enlace que recibiste al reservar" in body
    assert call(agenda, "get", SETTINGS)["links_available"] is False


def test_pending_confirmation_then_confirmed(agenda, mail):
    w = world(agenda)
    publish(agenda, auto_confirm=False)
    reserve(agenda, w)
    aid = booked_id(agenda)
    run(agenda)
    assert mail.sent[0]["subject"].startswith("Recibimos tu solicitud de cita")
    call(agenda, "post", f"{AP}/{aid}/status", {"status": "confirmed"})
    run(agenda)
    assert mail.sent[1]["subject"].startswith("Cita confirmada") and "confirmó tu cita" in mail.sent[1]["body"]
    assert [n.event for n in rows(agenda, aid)] == ["created", "confirmed"]


def test_confirmed_before_sending_is_not_repeated(agenda, mail):
    w = world(agenda)
    publish(agenda, auto_confirm=False)
    reserve(agenda, w)
    aid = booked_id(agenda)
    call(agenda, "post", f"{AP}/{aid}/status", {"status": "confirmed"})
    result = run(agenda)
    assert result["sent"] == 1 and result["skipped"] == 1
    assert len(mail.sent) == 1 and mail.sent[0]["subject"].endswith("está confirmada")
    assert [(n.event, n.status, n.skip_reason) for n in rows(agenda, aid)] == [
        ("created", "sent", None), ("confirmed", "skipped", "already_informed")]


def test_portal_cancel_and_staff_cancel(agenda, mail):
    w = world(agenda)
    publish(agenda, auto_confirm=True)
    token = reserve(agenda, w)["manage_token"]
    manage(agenda, token, "cancel", {"reason": "Me surgió algo"})
    run(agenda)
    [canceled] = mail.sent  # la confirmación encolada ya no aplica
    assert canceled["subject"].startswith("Cita cancelada") and "Cancelaste tu cita en" in canceled["body"]
    assert "reservar/barberia-centro" in canceled["body"] and token not in canceled["body"]
    assert [(n.status, n.skip_reason) for n in rows(agenda, booked_id(agenda))] == [
        ("skipped", "appointment_changed"), ("sent", None)]
    other = panel_booking(agenda, w, "11:00", client={"first_name": "Rosa", "email": "rosa@correo.mx"})
    call(agenda, "post", f"{AP}/{other}/cancel", {"reason": "Profesional enfermo"})
    run(agenda)
    last = mail.sent[-1]
    assert last["to"] == "rosa@correo.mx" and "canceló tu cita." in last["body"]
    assert "Profesional enfermo" not in last["body"]  # el motivo interno no se comparte


def test_rescheduled_twice_sends_only_the_latest(agenda, mail):
    w = world(agenda)
    aid = panel_booking(agenda, w, client={"first_name": "Rosa", "email": "rosa@correo.mx"})
    run(agenda)
    call(agenda, "post", f"{AP}/{aid}/reschedule", {"start_at": at("11:00")})
    call(agenda, "post", f"{AP}/{aid}/reschedule", {"start_at": at("12:00")})
    run(agenda)
    assert len(mail.sent) == 2 and mail.sent[1]["subject"].startswith("Cambio de horario")
    assert "Hora: 12:00 p.m." in mail.sent[1]["body"]
    assert [(n.event, n.status) for n in rows(agenda, aid)] == [
        ("created", "sent"), ("rescheduled", "skipped"), ("rescheduled", "sent")]
    assert "comunícate con" in mail.sent[0]["body"]  # cita del panel: sin enlace privado


def test_panel_client_without_email_is_skipped(agenda, mail):
    w = world(agenda)
    aid = panel_booking(agenda, w)
    run(agenda)
    n = rows(agenda, aid)[0]
    assert (n.status, n.skip_reason) == ("skipped", "no_recipient") and mail.sent == []


def test_walk_in_and_disabled_email_queue_nothing(agenda, mail):
    w = world(agenda, branch_hours=(("00:00", "23:59"),), pro_hours=(("00:00", "23:59"),))
    call(agenda, "post", "/api/v1/agenda/appointments/walk-in", {"branch_id": w["branch"], "service_id": w["service"],
                                          "client": {"first_name": "Rosa", "email": "rosa@correo.mx"}}, 201)
    assert rows(agenda) == []
    call(agenda, "patch", SETTINGS, {"email_enabled": False})
    panel_booking(agenda, w, client={"first_name": "Rosa", "email": "rosa@correo.mx"})
    assert rows(agenda) == []


def test_disabling_after_queueing_skips(agenda, mail):
    w = world(agenda)
    aid = panel_booking(agenda, w, client={"first_name": "Rosa", "email": "rosa@correo.mx"})
    call(agenda, "patch", SETTINGS, {"email_enabled": False})
    run(agenda)
    assert rows(agenda, aid)[0].skip_reason == "disabled" and mail.sent == []


def test_queue_failure_never_breaks_the_booking(agenda, mail, monkeypatch):
    w = world(agenda)
    publish(agenda)

    def boom(*a, **k):
        raise RuntimeError("falla")
    monkeypatch.setattr(svc, "queue", boom)
    reserve(agenda, w)
    assert booked_id(agenda) and rows(agenda) == []


# ------------------------------------------------------------------------------------------------ recordatorios

def test_reminders_24h_and_2h(agenda, mail):
    w = world(agenda)
    call(agenda, "patch", SETTINGS, {"remind_2h": True})
    aid = panel_booking(agenda, w, client={"first_name": "Rosa", "email": "rosa@correo.mx"})
    start = appt(agenda, aid).start_at
    set_created(agenda, aid, start - timedelta(days=5))
    run(agenda, now=start - timedelta(days=4))  # confirmación; aún no toca recordatorio
    assert [n.event for n in rows(agenda, aid)] == ["created"]
    run(agenda, now=start - timedelta(hours=23))
    assert mail.sent[-1]["subject"].startswith("Recordatorio: tu cita es el")
    run(agenda, now=start - timedelta(hours=22))  # idempotente
    run(agenda, now=start - timedelta(hours=1))
    assert mail.sent[-1]["subject"].startswith("Tu cita es hoy a las 10:00 a.m.")
    assert [n.event for n in rows(agenda, aid)] == ["created", "reminder_24h", "reminder_2h"]
    assert len(mail.sent) == 3


def test_reminders_skip_recent_canceled_and_disabled(agenda, mail):
    w = world(agenda)
    recent = panel_booking(agenda, w, "10:00", client={"first_name": "Rosa", "email": "rosa@correo.mx"})
    start = appt(agenda, recent).start_at
    set_created(agenda, recent, start - timedelta(hours=10))  # reservada dentro de las 24 h
    canceled = panel_booking(agenda, w, "11:00", client={"first_name": "Eva", "email": "eva@correo.mx"})
    set_created(agenda, canceled, start - timedelta(days=3))
    call(agenda, "post", f"{AP}/{canceled}/cancel", {"reason": "No asistirá"})
    assert run(agenda, now=start - timedelta(hours=5))["reminders_queued"] == 0
    third = panel_booking(agenda, w, "12:00", client={"first_name": "Sol", "email": "sol@correo.mx"})
    set_created(agenda, third, start - timedelta(days=3))
    call(agenda, "patch", SETTINGS, {"remind_24h": False})
    assert run(agenda, now=start - timedelta(hours=5))["reminders_queued"] == 0


def test_reminder_after_reschedule_is_outdated(agenda, mail):
    w = world(agenda)
    aid = panel_booking(agenda, w, client={"first_name": "Rosa", "email": "rosa@correo.mx"})
    start = appt(agenda, aid).start_at
    set_created(agenda, aid, start - timedelta(days=5))
    with agenda["client"].application.app_context():
        svc.queue_reminders(now=start - timedelta(hours=23))
    call(agenda, "post", f"{AP}/{aid}/reschedule", {"start_at": at("12:00")})
    run(agenda, now=start - timedelta(hours=23))
    reminder = [n for n in rows(agenda, aid) if n.event == "reminder_24h"][0]
    assert (reminder.status, reminder.skip_reason) == ("skipped", "appointment_changed")


def test_hold_expired_notice(agenda, mail):
    w = world(agenda)
    aid = panel_booking(agenda, w, client={"first_name": "Rosa", "email": "rosa@correo.mx"}, status="pending_payment",
                        hold_minutes=15)
    from app.services.agenda_booking_service import expire_holds
    with agenda["client"].application.app_context():
        expire_holds(now=utcnow() + timedelta(minutes=20))
    run(agenda)
    subjects = [m["subject"] for m in mail.sent]
    assert subjects[-1].startswith("Tu apartado venció") and len(subjects) == 1  # el aviso inicial ya no aplica
    assert [(n.event, n.status) for n in rows(agenda, aid)] == [("created", "skipped"), ("hold_expired", "sent")]


# ------------------------------------------------------------------------------------------------ entrega

def test_failures_retry_with_backoff_then_fail(agenda, mail):
    w = world(agenda)
    aid = panel_booking(agenda, w, client={"first_name": "Rosa", "email": "rosa@correo.mx"})
    mail.fail = 1
    assert run(agenda)["retry"] == 1
    n = rows(agenda, aid)[0]
    assert n.status == "queued" and n.attempts == 1 and n.next_attempt_at > utcnow() + timedelta(minutes=9)
    assert run(agenda)["sent"] == 0  # todavía no toca
    assert run(agenda, now=utcnow() + timedelta(minutes=11))["sent"] == 1
    other = panel_booking(agenda, w, "11:00", client={"first_name": "Eva", "email": "eva@correo.mx"})
    mail.fail = 99
    now = utcnow()
    for _ in range(svc.MAX_ATTEMPTS):
        run(agenda, now=now)
        now += timedelta(hours=2)
    n = rows(agenda, other)[0]
    assert (n.status, n.attempts) == ("failed", svc.MAX_ATTEMPTS) and "entregar" in n.last_error


def test_stuck_sending_is_recovered(agenda, mail):
    w = world(agenda)
    aid = panel_booking(agenda, w, client={"first_name": "Rosa", "email": "rosa@correo.mx"})
    with agenda["client"].application.app_context():
        n = db.session.scalar(select(AgendaNotification).where(AgendaNotification.appointment_id == aid))
        n.status, n.next_attempt_at = "sending", utcnow() + svc.SENDING_TIMEOUT
        db.session.commit()
    assert run(agenda)["sent"] == 0
    assert run(agenda, now=utcnow() + timedelta(minutes=16))["sent"] == 1


# ------------------------------------------------------------------------------------------------ panel

def test_list_resend_limits_and_isolation(agenda, mail):
    w = world(agenda)
    aid = panel_booking(agenda, w, client={"first_name": "Rosa", "email": "rosa@correo.mx"})
    run(agenda)
    data = call(agenda, "get", f"{AP}/{aid}/notifications")
    item = data["notifications"][0]
    assert item["recipient"] == "ro***@correo.mx" and item["status"] == "sent" and "body" not in item
    assert data["whatsapp_opt_in"] is False and data["settings"]["email_enabled"] is True
    for _ in range(svc.SUMMARY_PER_DAY):
        assert call(agenda, "post", f"{AP}/{aid}/notifications/resend", None, 202)["notifications"]
    r = call(agenda, "post", f"{AP}/{aid}/notifications/resend", None, 429)
    assert r["error"] == "resend_limit_reached"
    run(agenda)
    assert mail.sent[-1]["subject"].startswith("Datos de tu cita")
    assert audits(agenda, "agenda.notification.resend_requested")
    assert agenda["client"].get(f"{AP}/{aid}/notifications", headers=agenda["hb"]).status_code == 404
    call(agenda, "post", f"{AP}/{aid}/cancel", {"reason": "No asistirá"})
    assert call(agenda, "post", f"{AP}/{aid}/notifications/resend", None, 409)["error"] == "appointment_not_active"
    drop_permission(agenda, "agenda.update")
    assert call(agenda, "post", f"{AP}/{aid}/notifications/resend", None, 403)["error"]


# ------------------------------------------------------------------------------------------------ WhatsApp

def test_whatsapp_sandbox_with_consent(agenda, mail):
    whatsapp_on(agenda)
    w = world(agenda)
    publish(agenda, auto_confirm=True)
    call(agenda, "patch", SETTINGS, {"whatsapp_enabled": True})
    assert anon(agenda, "get", f"{PUB}/barberia-centro")["notifications"]["whatsapp"] is True
    result = reserve(agenda, w, whatsapp_opt_in=True)
    assert result["booking"]["notifications"] == {"whatsapp_available": True, "whatsapp_opt_in": True, "mail": True}
    run(agenda)
    msg = wa.OUTBOX[-1]
    assert msg["to"] == "526691112233" and msg["template"]["name"] == "easiacc_agenda_created"
    params = [p["text"] for p in msg["template"]["components"][0]["parameters"]]
    assert params[0] == "Lucía" and params[4] == "10:00 a.m." and len(params) == 6
    n = [n for n in rows(agenda) if n.channel == "whatsapp"][0]
    assert n.status == "sent" and n.provider == "memory" and n.provider_message_id.startswith("mem-")
    data = manage(agenda, result["manage_token"], "notifications", {"whatsapp": False})
    assert data["notifications"]["whatsapp_opt_in"] is False
    assert audits(agenda, "agenda.appointment.whatsapp_opt_out")
    call(agenda, "post", f"{AP}/{booked_id(agenda)}/notifications/resend", None, 202)
    run(agenda)
    last = rows(agenda)[-1]
    assert (last.channel, last.status, last.skip_reason) == ("whatsapp", "skipped", "no_consent")


def test_whatsapp_not_offered_ignores_consent_and_rejects_opt_in(agenda, mail):
    w = world(agenda)
    publish(agenda)
    result = reserve(agenda, w, whatsapp_opt_in=True)
    assert appt(agenda, booked_id(agenda)).whatsapp_opt_in_at is None
    r = manage(agenda, result["manage_token"], "notifications", {"whatsapp": True}, 409)
    assert r["error"] == "whatsapp_unavailable"
    assert manage(agenda, result["manage_token"], "notifications", {"whatsapp": "si"}, 422)["error"] == \
        "invalid_field"
    assert reserve(agenda, w, "11:00", 422, whatsapp_opt_in="si")["error"] == "invalid_field"
    assert all(n.channel == "email" for n in rows(agenda))


class FakeResponse:
    def __init__(self, status, data=None):
        self.status_code, self._data = status, data or {}
        self.content = b"{}"

    def json(self):
        return self._data


def test_cloud_api_adapter(agenda):
    app = agenda["client"].application
    app.config.update(AGENDA_WHATSAPP_BACKEND="cloud_api", AGENDA_WHATSAPP_TOKEN="", AGENDA_WHATSAPP_PHONE_NUMBER_ID="")
    with app.app_context():
        assert wa.configured() is False
        with pytest.raises(wa.WhatsAppError) as e:
            wa.send_template("526691112233", "easiacc_agenda_created", "es_MX", ["a"])
        assert e.value.retryable is False
        app.config.update(AGENDA_WHATSAPP_TOKEN="tok", AGENDA_WHATSAPP_PHONE_NUMBER_ID="123")
        with patch("app.services.agenda_whatsapp.requests.post",
                   return_value=FakeResponse(200, {"messages": [{"id": "wamid.1"}]})) as post:
            assert wa.send_template("526691112233", "easiacc_agenda_created", "es_MX", ["a"]) == "wamid.1"
        url, kwargs = post.call_args.args[0], post.call_args.kwargs
        assert url.endswith("/123/messages") and kwargs["headers"]["Authorization"] == "Bearer tok"
        assert kwargs["json"]["template"]["language"] == {"code": "es_MX"}
        with patch("app.services.agenda_whatsapp.requests.post", return_value=FakeResponse(429)):
            with pytest.raises(wa.WhatsAppError) as e:
                wa.send_template("526691112233", "t", "es_MX", [])
            assert e.value.retryable is True
        with patch("app.services.agenda_whatsapp.requests.post", return_value=FakeResponse(400)):
            with pytest.raises(wa.WhatsAppError) as e:
                wa.send_template("526691112233", "t", "es_MX", [])
            assert e.value.retryable is False


@pytest.mark.parametrize("raw,expected", [
    ("669 111 2233", "526691112233"), ("+1 (415) 555-0100", "14155550100"), ("12", None), (None, None),
    ("52 669 111 2233", "526691112233"),
])
def test_phone_normalization(raw, expected):
    assert wa.to_e164_digits(raw) == expected


def test_spanish_date_and_time_texts():
    local = datetime(2026, 12, 8, 16, 5)
    assert svc._date_text(local) == "martes 8 de diciembre de 2026"
    assert svc._time_text(local) == "4:05 p.m." and svc._time_text(datetime(2026, 1, 1, 0, 30)) == "12:30 a.m."
