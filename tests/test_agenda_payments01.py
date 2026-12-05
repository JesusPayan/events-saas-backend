"""AGENDA-PAYMENTS-01: cobros de citas — pagos manuales, anticipos en línea (Mercado Pago simulado), reembolsos y
conciliación.

SQLite en memoria (fixtures existentes); nunca escribe en MySQL ni llama a Mercado Pago (API simulada).
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment
from app.models.agenda_payments import AgendaAppointmentPayment, AgendaPaymentLink
from app.models.online_payment import TenantPaymentConnection
from app.models.website import TenantNotification
from app.services import agenda_payment_service as payments
from app.services import online_payment_service as mp
from app.services.billing.mercadopago_client import MPError
from tests.test_agenda_booking01_availability import (  # noqa: F401  (fixtures y ayudas)
    agenda, call, client, tenants, world,
)
from tests.test_agenda_booking02_appointments import AP
from tests.test_agenda_core02_branches import drop_permission
from tests.test_agenda_public01 import (  # noqa: F401
    BP, PUB, VISITOR, _fast_forms, anon, at, audits, booked_id, manage, publish, reserve,
)
from tests.test_pay01_online_payments import set_flag

KEY = Fernet.generate_key().decode()


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)
WEBHOOK = "/api/v1/payments/mercadopago/webhook/agenda"
REPORT = "/api/v1/agenda/payments"


class FakeMP:
    """API de Mercado Pago simulada (preferencias, pagos, búsqueda y reembolsos)."""

    def __init__(self):
        self.calls = []
        self.payments = {}
        self.fail_preferences = False

    def __call__(self, method, path, payload=None, *, token=None, idempotency_key=None):
        self.calls.append({"method": method, "path": path, "payload": payload, "token": token,
                           "idempotency_key": idempotency_key})
        if path == "/checkout/preferences" and method == "POST":
            if self.fail_preferences:
                raise MPError("mercadopago_unavailable", status_code=503)
            return {"id": "pref-agenda-1",
                    "init_point": "https://www.mercadopago.com.mx/checkout/v1/redirect?pref_id=pref-agenda-1",
                    "sandbox_init_point": "https://sandbox.mercadopago.com.mx/checkout/v1/redirect?pref_id=pa1"}
        if path.startswith("/v1/payments/search"):
            ref = parse_qs(urlparse(path).query)["external_reference"][0]
            return {"results": [p for p in self.payments.values() if p["external_reference"] == ref]}
        if path.endswith("/refunds") and method == "POST":
            pid = path.split("/")[3]
            paid = self.payments[pid]
            paid["transaction_amount_refunded"] = paid.get("transaction_amount_refunded", 0) + payload["amount"]
            if paid["transaction_amount_refunded"] >= paid["transaction_amount"]:
                paid["status"] = "refunded"
            return {"id": 9000 + len(self.calls), "amount": payload["amount"], "status": "approved"}
        if path.startswith("/v1/payments/"):
            pid = path.rsplit("/", 1)[1]
            if pid not in self.payments:
                raise MPError("mercadopago_resource_not_found", status_code=404)
            return dict(self.payments[pid])
        raise AssertionError(f"llamada inesperada {method} {path}")

    def pay(self, pid, link, *, status="approved", amount=None, currency="MXN", refunded=0):
        self.payments[pid] = {"id": int(pid), "status": status, "external_reference": link.external_reference,
                              "transaction_amount": float(amount if amount is not None else link.amount),
                              "transaction_amount_refunded": refunded, "currency_id": currency,
                              "date_approved": datetime.now(timezone.utc).isoformat()}


@pytest.fixture
def fake(agenda):
    agenda["client"].application.config.update(
        MP_CONNECT_CLIENT_ID="1234567890", MP_CONNECT_CLIENT_SECRET="app-secret",
        MP_CONNECT_REDIRECT_URI="https://demo.easiacc.com/api/v1/payments/mercadopago/oauth/callback",
        MP_CONNECT_WEBHOOK_BASE_URL="https://demo.easiacc.com/api/v1/payments/mercadopago/webhook",
        MP_CONNECT_WEBHOOK_SECRET="", PAYMENTS_TOKEN_KEYS=KEY, FRONTEND_PUBLIC_URL="https://demo.easiacc.com",
        RATELIMIT_ENABLED=False)
    api = FakeMP()
    with patch.object(mp, "call", api):
        yield api


def connect(t, tenant_key="a"):
    """Conexión de Mercado Pago activa (como la deja el OAuth de PAY-01) y bandera encendida."""
    set_flag(t["client"], True)
    with t["client"].application.app_context():
        db.session.add(TenantPaymentConnection(
            tenant_id=t[tenant_key], provider="mercadopago", status="active", provider_user_id="98765",
            live_mode=False, access_token_enc=mp._encrypt("APP_USR-seller-token"),
            token_expires_at=utcnow() + timedelta(days=150)))
        db.session.commit()


def with_deposit(t, w, value="50"):
    call(t, "patch", f"/api/v1/agenda/services/{w['service']}", {"deposit_type": "fixed", "deposit_value": value})


def panel_booking(t, w, hhmm="10:00"):
    return call(t, "post", AP, {"branch_id": w["branch"], "service_id": w["service"], "start_at": at(hhmm),
                                "client": {"first_name": "Ana", "phone": "6691112233"}}, 201)["id"]


def pay_url(appointment_id):
    return f"{AP}/{appointment_id}/payments"


def link_of(t, appointment_id):
    with t["client"].application.app_context():
        link = db.session.scalars(select(AgendaPaymentLink).where(AgendaPaymentLink.appointment_id == appointment_id)
                                  .order_by(AgendaPaymentLink.id.desc())).first()
        db.session.expunge(link)
        return link


def notify(t, link, pid, status=200):
    r = t["client"].post(f"{WEBHOOK}/{link.public_id}?type=payment&data.id={pid}",
                         json={"type": "payment", "data": {"id": pid}})
    assert r.status_code == status, r.get_json()
    return r.json


def appt(t, appointment_id):
    with t["client"].application.app_context():
        return db.session.get(AgendaAppointment, appointment_id)


def online_world(t, fake, *, auto_confirm=True, **page):
    w = world(t)
    with_deposit(t, w)
    connect(t)
    publish(t, auto_confirm=auto_confirm, online_deposits=True, **page)
    return w


# ------------------------------------------------------------------------------------------------ pagos manuales

def test_manual_payments_update_the_summary(agenda):
    w = world(agenda)
    with_deposit(agenda, w)
    aid = panel_booking(agenda, w)
    data = call(agenda, "get", pay_url(aid))
    assert data["summary"] == {"currency": "MXN", "price": "200.00", "deposit_required": "50.00", "paid": "0.00",
                               "refunded": "0.00", "balance": "200.00", "pending_review": "0.00",
                               "deposit_paid": False, "fully_paid": False}
    assert data["online_available"] is False
    first = call(agenda, "post", pay_url(aid), {"amount": "50", "method": "cash"}, 201)
    assert first["kind"] == "deposit" and first["status"] == "confirmed" and first["created_by"]
    second = call(agenda, "post", pay_url(aid), {"amount": "150.00", "method": "card", "reference": "VOUCHER 123"},
                  201)
    assert second["kind"] == "payment" and second["reference"] == "VOUCHER 123"
    summary = call(agenda, "get", f"{AP}/{aid}")["payments"]
    assert summary["paid"] == "200.00" and summary["balance"] == "0.00" and summary["fully_paid"] is True
    r = call(agenda, "post", pay_url(aid), {"amount": "1", "method": "cash"}, 409)
    assert r["error"] == "payment_exceeds_balance" and r["balance"] == "0.00"
    event = audits(agenda, "agenda.payment.recorded")[0]
    assert event.details["amount"] == "50.00" and event.details["method"] == "cash"


@pytest.mark.parametrize("body,error", [
    ({"amount": "10", "method": "mercadopago"}, "invalid_payment_method"),
    ({"amount": "10", "method": "bitcoin"}, "invalid_payment_method"),
    ({"amount": "0", "method": "cash"}, "invalid_amount"),
    ({"amount": "-5", "method": "cash"}, "invalid_amount"),
    ({"amount": "10.001", "method": "cash"}, "invalid_amount"),
    ({"amount": "10", "method": "cash", "kind": "tip"}, "invalid_payment_kind"),
    ({"amount": "10", "method": "cash", "paid_at": "2026-01-01T10:00:00"}, "invalid_datetime"),
    ({"amount": "10", "method": "cash", "paid_at": "2999-01-01T10:00:00Z"}, "invalid_datetime"),
    ({"amount": "10", "method": "cash", "status": "confirmed"}, "invalid_fields"),
])
def test_manual_payment_validation(agenda, body, error):
    w = world(agenda)
    aid = panel_booking(agenda, w)
    assert call(agenda, "post", pay_url(aid), body, 422)["error"] == error


def test_payments_need_permissions_and_are_isolated(agenda):
    w = world(agenda)
    aid = panel_booking(agenda, w)
    r = agenda["client"].get(pay_url(aid), headers=agenda["hb"])
    assert r.status_code == 404 and r.json["error"] == "appointment_not_found"
    drop_permission(agenda, "agenda.payments.manage")
    assert call(agenda, "post", pay_url(aid), {"amount": "10", "method": "cash"}, 403)["error"]
    assert call(agenda, "get", pay_url(aid))["payments"] == []  # consultar solo pide agenda.read


def test_cancel_a_wrong_manual_record(agenda):
    w = world(agenda)
    aid = panel_booking(agenda, w)
    pid = call(agenda, "post", pay_url(aid), {"amount": "80", "method": "transfer"}, 201)["id"]
    assert call(agenda, "post", f"{pay_url(aid)}/{pid}/cancel", {}, 422)["error"] == "required_field"
    done = call(agenda, "post", f"{pay_url(aid)}/{pid}/cancel", {"reason": "Se capturó dos veces"})
    assert done["status"] == "cancelled" and done["cancel_reason"] == "Se capturó dos veces"
    assert call(agenda, "get", pay_url(aid))["summary"]["paid"] == "0.00"
    assert call(agenda, "post", f"{pay_url(aid)}/{pid}/cancel", {"reason": "otra vez"}, 409)["error"] == \
        "payment_not_cancellable"


def test_manual_refunds_partial_then_full(agenda):
    w = world(agenda)
    aid = panel_booking(agenda, w)
    pid = call(agenda, "post", pay_url(aid), {"amount": "100", "method": "cash"}, 201)["id"]
    url = f"{pay_url(aid)}/{pid}/refund"
    assert call(agenda, "post", url, {"amount": "30"}, 422)["error"] == "required_field"
    part = call(agenda, "post", url, {"amount": "30", "reason": "Llegó tarde el profesional"})
    assert part["status"] == "confirmed" and part["refunded_amount"] == "30.00" and part["net_amount"] == "70.00"
    r = call(agenda, "post", url, {"amount": "80", "reason": "Demasiado"}, 409)
    assert r["error"] == "refund_exceeds_payment" and r["refundable"] == "70.00"
    full = call(agenda, "post", url, {"reason": "Cancelación con anticipación"})
    assert full["status"] == "refunded" and full["refunded_amount"] == "100.00"
    assert [x["source"] for x in full["refunds"]] == ["manual", "manual"]
    summary = call(agenda, "get", pay_url(aid))["summary"]
    assert summary["paid"] == "0.00" and summary["refunded"] == "100.00"
    assert call(agenda, "post", f"{pay_url(aid)}/{pid}/cancel", {"reason": "nada"}, 409)["error"] == \
        "payment_not_cancellable"
    pid2 = call(agenda, "post", pay_url(aid), {"amount": "10", "method": "cash"}, 201)["id"]
    drop_permission(agenda, "agenda.payments.refund")
    assert call(agenda, "post", f"{pay_url(aid)}/{pid2}/refund", {"reason": "sin permiso"}, 403)["error"]


# ------------------------------------------------------------------------------------------------ configuración

def test_online_deposits_require_the_platform_flag_and_a_connection(agenda, fake):
    publish(agenda)
    assert call(agenda, "get", BP)["online_payments_available"] is False
    r = call(agenda, "put", BP, {"online_deposits": True}, 409)
    assert r["error"] == "online_payments_unavailable" and r["field"] == "online_deposits"
    connect(agenda)
    saved = call(agenda, "put", BP, {"online_deposits": True, "deposit_hold_minutes": 45})
    assert saved["online_deposits"] is True and saved["deposit_hold_minutes"] == 45
    assert saved["online_payments_available"] is True
    for value in (5, 1441, True, None):
        assert call(agenda, "put", BP, {"deposit_hold_minutes": value}, 422)["error"] == "invalid_number"


# ------------------------------------------------------------------------------------------------ anticipo en línea

def test_online_deposit_holds_the_slot_and_confirms_when_paid(agenda, fake):
    w = online_world(agenda, fake, auto_confirm=True)
    r = reserve(agenda, w, "10:00")
    booking = r["booking"]
    assert booking["status"] == "pending_payment"
    assert booking["payment"]["status"] == "pending" and booking["payment"]["deposit_amount"] == "50.00"
    assert booking["payment"]["checkout_url"].startswith("https://sandbox.mercadopago.com.mx/")
    aid = booked_id(agenda)
    hold = appt(agenda, aid).hold_expires_at
    assert timedelta(minutes=29) < hold - utcnow() <= timedelta(minutes=30)
    link = link_of(agenda, aid)
    pref = [c for c in fake.calls if c["path"] == "/checkout/preferences"][0]
    assert pref["payload"]["notification_url"].endswith(f"/webhook/agenda/{link.public_id}")
    assert pref["payload"]["items"][0]["unit_price"] == 50.0 and pref["token"] == "APP_USR-seller-token"
    assert pref["payload"]["back_urls"]["success"] == "https://demo.easiacc.com/reservar/pago"
    assert pref["idempotency_key"] == link.external_reference and link.expires_at == hold
    # Volver a pedir el enlace no crea otra preferencia.
    again = manage(agenda, r["manage_token"], "pay")
    assert again["payment"]["checkout_url"] == booking["payment"]["checkout_url"]
    assert len([c for c in fake.calls if c["path"] == "/checkout/preferences"]) == 1

    fake.pay("777001", link)
    assert notify(agenda, link, "777001")["result"] == "processed"
    a = appt(agenda, aid)
    assert a.status == "confirmed" and a.hold_expires_at is None
    view = manage(agenda, r["manage_token"])
    assert view["payment"]["status"] == "paid" and view["payment"]["checkout_url"] is None
    detail = call(agenda, "get", f"{AP}/{aid}")
    assert detail["payments"]["deposit_paid"] is True and detail["payments"]["paid"] == "50.00"
    assert detail["history"][-1]["to_status"] == "confirmed" and detail["history"][-1]["changed_by"] is None
    items = call(agenda, "get", pay_url(aid))
    assert items["payments"][0]["method"] == "mercadopago" and items["payments"][0]["created_by"] is None
    assert items["links"][0]["status"] == "paid"
    notify(agenda, link, "777001")  # repetida: sin duplicar
    with agenda["client"].application.app_context():
        assert len(db.session.scalars(select(AgendaAppointmentPayment)).all()) == 1
        kinds = {n.kind for n in db.session.scalars(select(TenantNotification))}
    assert "agenda_deposit_paid" in kinds


def test_paid_deposit_respects_manual_confirmation(agenda, fake):
    w = online_world(agenda, fake, auto_confirm=False)
    reserve(agenda, w)
    aid = booked_id(agenda)
    link = link_of(agenda, aid)
    fake.pay("777002", link)
    notify(agenda, link, "777002")
    assert appt(agenda, aid).status == "pending_confirmation"


def test_without_online_deposits_the_business_confirms(agenda, fake):
    w = world(agenda)
    with_deposit(agenda, w)
    connect(agenda)
    publish(agenda, auto_confirm=True)
    booking = reserve(agenda, w)["booking"]
    assert booking["status"] == "pending_confirmation" and booking["payment"]["status"] == "offline"
    assert not [c for c in fake.calls if c["path"] == "/checkout/preferences"]
    # Si la plataforma apaga la bandera, la página vuelve al cobro en el negocio aunque lo tenga encendido.
    call(agenda, "put", BP, {"online_deposits": True})
    set_flag(agenda["client"], False)
    assert reserve(agenda, w, "11:00", client={**VISITOR, "email": "otra@correo.mx"})["booking"]["status"] == \
        "pending_confirmation"


def test_services_without_deposit_have_no_payment_block(agenda, fake):
    w = world(agenda)
    connect(agenda)
    publish(agenda, online_deposits=True)
    booking = reserve(agenda, w)["booking"]
    assert booking["payment"] is None and booking["status"] == "pending_confirmation"


def test_provider_failure_keeps_the_hold_and_the_client_can_retry(agenda, fake):
    w = online_world(agenda, fake)
    fake.fail_preferences = True
    r = reserve(agenda, w)
    assert r["booking"]["status"] == "pending_payment" and r["booking"]["payment"]["checkout_url"] is None
    assert manage(agenda, r["manage_token"], "pay", status=503)["error"] == "payment_provider_unavailable"
    fake.fail_preferences = False
    assert manage(agenda, r["manage_token"], "pay")["payment"]["checkout_url"].startswith("https://")


def test_late_payment_is_kept_for_review_without_reviving_the_slot(agenda, fake):
    w = online_world(agenda, fake)
    r = reserve(agenda, w)
    aid = booked_id(agenda)
    link = link_of(agenda, aid)
    with agenda["client"].application.app_context():
        db.session.get(AgendaAppointment, aid).hold_expires_at = utcnow() - timedelta(minutes=1)
        db.session.commit()
    assert manage(agenda, r["manage_token"], "pay", status=409)["error"] == "payment_not_pending"
    fake.pay("777003", link)
    notify(agenda, link, "777003")
    a = appt(agenda, aid)
    assert a.status == "pending_payment"  # no se revive: el horario pudo ocuparse
    record = call(agenda, "get", pay_url(aid))["payments"][0]
    assert record["status"] == "confirmed" and "ya no estaba apartada" in record["review_reason"]
    with agenda["client"].application.app_context():
        assert payments_count_kind(agenda, "agenda_deposit_review") >= 1


def payments_count_kind(t, kind):
    return len(db.session.scalars(select(TenantNotification).where(TenantNotification.kind == kind)).all())


def test_wrong_amount_is_pending_review(agenda, fake):
    w = online_world(agenda, fake)
    r = reserve(agenda, w)
    aid = booked_id(agenda)
    link = link_of(agenda, aid)
    fake.pay("777004", link, amount="5")
    notify(agenda, link, "777004")
    assert appt(agenda, aid).status == "pending_payment"
    data = call(agenda, "get", pay_url(aid))
    assert data["payments"][0]["status"] == "pending" and data["summary"]["pending_review"] == "5.00"
    assert manage(agenda, r["manage_token"])["payment"]["status"] == "review"


def test_foreign_or_unknown_notifications_are_ignored(agenda, fake):
    w = online_world(agenda, fake)
    reserve(agenda, w)
    link = link_of(agenda, booked_id(agenda))
    fake.payments["777005"] = {"id": 777005, "status": "approved", "external_reference": "otra-referencia",
                               "transaction_amount": 50.0, "currency_id": "MXN"}
    assert notify(agenda, link, "777005")["result"] == "ignored"
    assert agenda["client"].post(f"{WEBHOOK}/no-es-id?type=payment&data.id=1").status_code == 404
    assert agenda["client"].post(f"{WEBHOOK}/{'a' * 32}?type=payment&data.id=1").status_code == 404
    assert agenda["client"].post(f"{WEBHOOK}/{link.public_id}?type=merchant_order&data.id=1").json["ignored"]
    assert agenda["client"].post(f"{WEBHOOK}/{link.public_id}?type=payment&data.id=abc").status_code == 400


def test_canceling_closes_open_links(agenda, fake):
    w = online_world(agenda, fake)
    r = reserve(agenda, w)
    manage(agenda, r["manage_token"], "cancel")
    assert link_of(agenda, booked_id(agenda)).status == "cancelled"
    second = reserve(agenda, w, "11:00", client={**VISITOR, "email": "dos@correo.mx", "phone": "669 222 3344"})
    aid = booked_id(agenda)
    call(agenda, "post", f"{AP}/{aid}/cancel", {"reason": "El cliente llamó"})
    assert link_of(agenda, aid).status == "cancelled"
    assert manage(agenda, second["manage_token"], "pay", status=409)["error"] == "payment_not_pending"


def test_online_refund_through_the_api_and_reconciliation(agenda, fake):
    w = online_world(agenda, fake)
    reserve(agenda, w)
    aid = booked_id(agenda)
    link = link_of(agenda, aid)
    fake.pay("777006", link)
    notify(agenda, link, "777006")
    pid = call(agenda, "get", pay_url(aid))["payments"][0]["id"]
    url = f"{pay_url(aid)}/{pid}/refund"
    assert call(agenda, "post", f"{pay_url(aid)}/{pid}/cancel", {"reason": "Error de captura"}, 409)["error"] == \
        "online_payment_not_cancellable"
    part = call(agenda, "post", url, {"amount": "20", "reason": "Política: 40 % de reembolso"})
    refund_call = [c for c in fake.calls if c["path"].endswith("/refunds")][0]
    assert refund_call["path"] == "/v1/payments/777006/refunds" and refund_call["payload"] == {"amount": 20.0}
    assert refund_call["idempotency_key"] == f"eaa-refund-{pid}-1"
    assert part["refunded_amount"] == "20.00" and part["refunds"][0]["source"] == "mercadopago"
    # Mercado Pago confirma lo mismo: la conciliación no lo duplica.
    call(agenda, "post", f"/api/v1/agenda/payment-links/{link.id}/sync")
    assert call(agenda, "get", pay_url(aid))["payments"][0]["refunded_amount"] == "20.00"
    # Un reembolso hecho directamente en la cuenta de Mercado Pago se concilia al revisar.
    fake.payments["777006"]["transaction_amount_refunded"] = 50.0
    fake.payments["777006"]["status"] = "refunded"
    synced = call(agenda, "post", f"/api/v1/agenda/payment-links/{link.id}/sync")
    assert synced["last_checked_at"]
    record = call(agenda, "get", pay_url(aid))["payments"][0]
    assert record["status"] == "refunded" and [x["source"] for x in record["refunds"]] == ["mercadopago", "provider"]
    # Sin la bandera, el reembolso por la API no está disponible.
    set_flag(agenda["client"], False)
    pid2 = call(agenda, "post", pay_url(aid), {"amount": "10", "method": "cash"}, 201)["id"]
    assert call(agenda, "post", f"{pay_url(aid)}/{pid2}/refund", {"reason": "efectivo"})["status"] == "refunded"


def test_chargeback_is_recorded(agenda, fake):
    w = online_world(agenda, fake)
    reserve(agenda, w)
    aid = booked_id(agenda)
    link = link_of(agenda, aid)
    fake.pay("777007", link)
    notify(agenda, link, "777007")
    fake.payments["777007"]["status"] = "charged_back"
    notify(agenda, link, "777007")
    record = call(agenda, "get", pay_url(aid))["payments"][0]
    assert record["status"] == "refunded" and record["refunds"][0]["reason"].startswith("Contracargo")


def test_reconcile_finds_missed_payments_and_expires_links(agenda, fake):
    w = online_world(agenda, fake)
    reserve(agenda, w, "10:00")
    first = booked_id(agenda)
    reserve(agenda, w, "11:00", client={**VISITOR, "email": "dos@correo.mx", "phone": "669 222 3344"})
    second = booked_id(agenda)
    fake.pay("777008", link_of(agenda, first))  # la notificación nunca llegó
    with agenda["client"].application.app_context():
        late = db.session.get(AgendaPaymentLink, link_of(agenda, second).id)
        late.expires_at = utcnow() - timedelta(minutes=1)
        db.session.commit()
        result = payments.reconcile()
    assert result == {"checked": 2, "errors": 0, "expired": 1}
    assert appt(agenda, first).status == "confirmed"
    assert link_of(agenda, second).status == "expired"


# ------------------------------------------------------------------------------------------------ reporte

def test_payments_report_totals_by_method(agenda, fake):
    w = online_world(agenda, fake)
    reserve(agenda, w)
    online_id = booked_id(agenda)
    link = link_of(agenda, online_id)
    fake.pay("777009", link)
    notify(agenda, link, "777009")
    aid = panel_booking(agenda, w, "12:00")
    call(agenda, "post", pay_url(aid), {"amount": "100", "method": "cash"}, 201)
    card = call(agenda, "post", pay_url(aid), {"amount": "50", "method": "card"}, 201)["id"]
    call(agenda, "post", f"{pay_url(aid)}/{card}/refund", {"amount": "10", "reason": "Descuento"})
    wrong = call(agenda, "post", pay_url(aid), {"amount": "20", "method": "transfer"}, 201)["id"]
    call(agenda, "post", f"{pay_url(aid)}/{wrong}/cancel", {"reason": "Duplicado"})
    data = call(agenda, "get", REPORT)
    assert len(data["items"]) == 4 and data["items"][0]["client_name"]
    assert data["totals"]["MXN"] == {"received": "200.00", "refunded": "10.00", "net": "190.00",
                                     "pending_review": "0.00",
                                     "by_method": {"card": "40.00", "cash": "100.00", "mercadopago": "50.00"}}
    assert len(call(agenda, "get", f"{REPORT}?method=cash")["items"]) == 1
    assert call(agenda, "get", f"{REPORT}?from=2026-01-10&to=2026-01-01", status=422)["error"] == "invalid_date_range"
    assert call(agenda, "get", f"{REPORT}?from=2026-01-01&to=2026-06-01", status=422)["error"] == \
        "date_range_too_long"
    r = agenda["client"].get(REPORT, headers=agenda["hb"])
    assert r.status_code == 200 and r.json["items"] == []  # otra empresa no ve nada
    drop_permission(agenda, "agenda.reports.read")
    assert call(agenda, "get", REPORT, status=403)["error"]


def test_payment_return_path_is_a_reserved_slug(agenda):
    # El regreso de Mercado Pago es /reservar/pago: ningún negocio puede tomar esa dirección.
    assert call(agenda, "put", BP, {"slug": "pago"}, 409)["error"] == "slug_reserved"
