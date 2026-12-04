"""PAY-01: cobro de contratos con la cuenta de Mercado Pago de cada empresa (API simulada)."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.extensions import db
from app.models.contract_payment import ContractPayment
from app.models.modules import FeatureFlag
from app.models.online_payment import ContractPaymentLink, PaymentOAuthState, TenantPaymentConnection
from app.services import online_payment_service as svc
from app.services.billing.mercadopago_client import MPError
from tests.test_fin01_finance import company, make_contract
from tests.test_identity import client  # noqa: F401
from tests.test_roles_catalog import audit_actions

API = "/api/v1"
KEY = Fernet.generate_key().decode()


class FakeMP:
    """Simula la API de Mercado Pago y registra las llamadas."""

    def __init__(self):
        self.calls = []
        self.payments = {}
        self.token = {"access_token": "APP_USR-seller-access-token-123456789", "refresh_token": "TG-refresh-abc",
                      "expires_in": 15552000, "user_id": 98765, "live_mode": False, "scope": "offline_access read write"}

    def __call__(self, method, path, payload=None, *, token=None, idempotency_key=None):
        self.calls.append({"method": method, "path": path, "payload": payload, "token": token})
        if path == "/oauth/token":
            return dict(self.token)
        if path == "/checkout/preferences" and method == "POST":
            return {"id": "pref-1", "init_point": "https://www.mercadopago.com.mx/checkout/v1/redirect?pref_id=pref-1",
                    "sandbox_init_point": "https://sandbox.mercadopago.com.mx/checkout/v1/redirect?pref_id=pref-1"}
        if path.startswith("/checkout/preferences/") and method == "PUT":
            return {"id": path.rsplit("/", 1)[1]}
        if path.startswith("/v1/payments/search"):
            ref = parse_qs(urlparse(path).query)["external_reference"][0]
            return {"results": [p for p in self.payments.values() if p["external_reference"] == ref]}
        if path.startswith("/v1/payments/"):
            pid = path.rsplit("/", 1)[1]
            if pid not in self.payments:
                raise MPError("mercadopago_resource_not_found", status_code=404)
            return dict(self.payments[pid])
        raise AssertionError(f"llamada inesperada {method} {path}")

    def pay(self, pid, link, *, status="approved", amount=None, currency=None, reference=None):
        self.payments[pid] = {"id": int(pid), "status": status,
                              "external_reference": reference or link["external_reference"],
                              "transaction_amount": float(amount if amount is not None else link["amount"]),
                              "currency_id": currency or link["currency"],
                              "date_approved": "2026-12-03T10:00:00.000-06:00"}


@pytest.fixture
def mp(client):
    client.application.config.update(
        MP_CONNECT_CLIENT_ID="1234567890", MP_CONNECT_CLIENT_SECRET="app-secret",
        MP_CONNECT_REDIRECT_URI="https://demo.easiacc.com/api/v1/payments/mercadopago/oauth/callback",
        MP_CONNECT_WEBHOOK_BASE_URL="https://demo.easiacc.com/api/v1/payments/mercadopago/webhook",
        MP_CONNECT_WEBHOOK_SECRET="", PAYMENTS_TOKEN_KEYS=KEY, MP_CONNECT_USE_PKCE=True,
        FRONTEND_PUBLIC_URL="https://demo.easiacc.com", RATELIMIT_ENABLED=False)
    fake = FakeMP()
    with patch.object(svc, "call", fake):
        yield fake


def set_flag(client, enabled):
    with client.application.app_context():
        flag = db.session.get(FeatureFlag, svc.FLAG)
        if flag is None:
            db.session.add(FeatureFlag(code=svc.FLAG, enabled=enabled, description="PAY-01"))
        else:
            flag.enabled = enabled
        db.session.commit()


def connect(client, h):
    r = client.post(f"{API}/payments/mercadopago/connection/authorize", headers=h)
    assert r.status_code == 201, r.json
    query = parse_qs(urlparse(r.json["authorization_url"]).query)
    state = query["state"][0]
    cb = client.get(f"{API}/payments/mercadopago/oauth/callback?state={state}&code=TG-code-1")
    assert cb.status_code == 302 and cb.headers["Location"].endswith("/settings/payments?mp=connected"), \
        cb.headers.get("Location")
    return query, state


def setup_company(client, mp, email, slug, total="10000.00"):
    set_flag(client, True)
    tenant_id, h, user_id, client_id, event_id = company(client, email, slug)
    contract_id = make_contract(client, tenant_id, user_id, client_id, event_id, total=total, number=f"C-{slug}")
    connect(client, h)
    return tenant_id, h, contract_id


def new_link(client, h, contract_id, amount="3000.00", **extra):
    r = client.post(f"{API}/contracts/{contract_id}/payment-links", headers=h,
                    json={"amount": amount, "payment_type": "advance", **extra})
    assert r.status_code == 201, r.json
    with client.application.app_context():
        link = db.session.get(ContractPaymentLink, r.json["id"])
        return {**r.json, "public_id": link.public_id, "external_reference": link.external_reference}


def notify(client, link, pid, **headers):
    return client.post(f"{API}/payments/mercadopago/webhook/{link['public_id']}?type=payment&data.id={pid}",
                       json={"type": "payment", "data": {"id": pid}}, headers=headers)


def balance(client, h, contract_id):
    return client.get(f"{API}/contracts/{contract_id}/payments/balance", headers=h).json


def test_disabled_by_default(client, mp):
    tenant_id, h, user_id, client_id, event_id = company(client, "pay0@example.test", "pay0")
    contract_id = make_contract(client, tenant_id, user_id, client_id, event_id)
    status = client.get(f"{API}/payments/mercadopago/connection", headers=h)
    assert status.status_code == 200 and status.json["enabled"] is False and status.json["connection"] is None
    assert status.json["commission_percent"] == "0"
    r = client.post(f"{API}/payments/mercadopago/connection/authorize", headers=h)
    assert r.status_code == 403 and r.json["error"] == "feature_disabled"
    r = client.post(f"{API}/contracts/{contract_id}/payment-links", headers=h, json={"amount": "100"})
    assert r.status_code == 403 and r.json["error"] == "feature_disabled"
    assert mp.calls == []


def test_not_configured_without_keys(client, mp):
    set_flag(client, True)
    client.application.config["PAYMENTS_TOKEN_KEYS"] = ""
    _, h, *_ = company(client, "pay0b@example.test", "pay0b")
    r = client.post(f"{API}/payments/mercadopago/connection/authorize", headers=h)
    assert r.status_code == 503 and r.json["error"] == "payments_not_configured"


def test_oauth_connect_stores_encrypted_tokens(client, mp):
    set_flag(client, True)
    tenant_id, h, *_ = company(client, "pay1@example.test", "pay1")
    query, state = connect(client, h)
    assert query["client_id"] == ["1234567890"] and query["response_type"] == ["code"]
    assert query["platform_id"] == ["mp"] and query["code_challenge_method"] == ["S256"]
    exchange = mp.calls[0]
    assert exchange["path"] == "/oauth/token" and exchange["token"] is None
    assert exchange["payload"]["grant_type"] == "authorization_code" and exchange["payload"]["code"] == "TG-code-1"
    assert exchange["payload"]["code_verifier"] and exchange["payload"]["client_secret"] == "app-secret"
    with client.application.app_context():
        conn = db.session.scalar(select(TenantPaymentConnection).where(TenantPaymentConnection.tenant_id == tenant_id))
        assert conn.status == "active" and conn.provider_user_id == "98765"
        assert "seller-access-token" not in conn.access_token_enc and "TG-refresh" not in conn.refresh_token_enc
        assert svc.Fernet(KEY.encode()).decrypt(conn.access_token_enc.encode()).decode() == mp.token["access_token"]
        # Solo se guarda el hash del state.
        assert db.session.scalar(select(PaymentOAuthState).where(PaymentOAuthState.state_hash == state)) is None
    status = client.get(f"{API}/payments/mercadopago/connection", headers=h).json
    assert status["connection"]["status"] == "active" and "access_token" not in str(status)
    assert "payments.mercadopago_connected" in audit_actions(client, tenant_id)
    # El state es de un solo uso.
    again = client.get(f"{API}/payments/mercadopago/oauth/callback?state={state}&code=TG-code-2")
    assert "mp=error" in again.headers["Location"] and "invalid_state" in again.headers["Location"]


def test_oauth_rejects_expired_or_unknown_state(client, mp):
    set_flag(client, True)
    tenant_id, h, *_ = company(client, "pay2@example.test", "pay2")
    r = client.post(f"{API}/payments/mercadopago/connection/authorize", headers=h)
    state = parse_qs(urlparse(r.json["authorization_url"]).query)["state"][0]
    with client.application.app_context():
        record = db.session.scalar(select(PaymentOAuthState).where(PaymentOAuthState.tenant_id == tenant_id))
        record.expires_at = svc.utc_now() - timedelta(minutes=1)
        db.session.commit()
    expired = client.get(f"{API}/payments/mercadopago/oauth/callback?state={state}&code=x")
    assert "invalid_state" in expired.headers["Location"]
    unknown = client.get(f"{API}/payments/mercadopago/oauth/callback?state={'z' * 43}&code=x")
    assert "invalid_state" in unknown.headers["Location"]
    denied = client.get(f"{API}/payments/mercadopago/oauth/callback?error=access_denied")
    assert "authorization_denied" in denied.headers["Location"]
    assert [c for c in mp.calls if c["path"] == "/oauth/token"] == []


def test_payment_link_approved_payment_is_confirmed_once(client, mp):
    tenant_id, h, contract_id = setup_company(client, mp, "pay3@example.test", "pay3")
    link = new_link(client, h, contract_id, "3000.00")
    assert link["checkout_url"].startswith("https://sandbox.mercadopago.com.mx/") and link["status"] == "open"
    pref = [c for c in mp.calls if c["path"] == "/checkout/preferences"][0]
    assert pref["token"] == mp.token["access_token"]
    body = pref["payload"]
    assert "marketplace_fee" not in body and body["external_reference"] == link["external_reference"]
    assert body["notification_url"].endswith(f"/payments/mercadopago/webhook/{link['public_id']}")
    assert body["items"][0]["unit_price"] == 3000.0 and body["items"][0]["currency_id"] == "MXN"
    assert body["back_urls"]["success"] == "https://demo.easiacc.com/pago/resultado"

    mp.pay("111", link)
    r = notify(client, link, "111")
    assert r.status_code == 200 and r.json["result"] == "processed", r.json
    assert notify(client, link, "111").status_code == 200  # duplicada: sin efecto
    payments = client.get(f"{API}/contracts/{contract_id}/payments", headers=h).json
    items = payments if isinstance(payments, list) else payments.get("items", payments.get("payments"))
    online = [p for p in items if p["payment_method"] == "mercadopago"]
    assert len(online) == 1 and online[0]["status"] == "confirmed" and online[0]["reference"] == "MP-111"
    assert balance(client, h, contract_id)["balance"] == "7000.00"
    links = client.get(f"{API}/contracts/{contract_id}/payment-links", headers=h).json
    assert links["items"][0]["status"] == "paid" and links["items"][0]["checkout_url"] is None
    assert links["summary"]["paid"] == "3000.00"
    notes = client.get(f"{API}/notifications", headers=h).json
    assert "Pago en línea recibido" in str(notes)

    # Reembolso en Mercado Pago: el pago deja de sumar.
    mp.pay("111", link, status="refunded")
    assert notify(client, link, "111").status_code == 200
    with client.application.app_context():
        cp = db.session.scalar(select(ContractPayment).where(ContractPayment.reference == "MP-111"))
        assert cp.status == "refunded"
    assert balance(client, h, contract_id)["balance"] == "10000.00"


def test_mismatched_amount_stays_pending(client, mp):
    _, h, contract_id = setup_company(client, mp, "pay4@example.test", "pay4")
    link = new_link(client, h, contract_id, "3000.00")
    mp.pay("222", link, amount="2500.00")
    assert notify(client, link, "222").status_code == 200
    with client.application.app_context():
        cp = db.session.scalar(select(ContractPayment).where(ContractPayment.reference == "MP-222"))
        assert cp.status == "pending" and cp.amount == Decimal("2500.00") and "Requiere revisión" in cp.notes
    assert balance(client, h, contract_id)["balance"] == "10000.00"


def test_foreign_reference_and_unknown_links_are_ignored(client, mp):
    _, h, contract_id = setup_company(client, mp, "pay5@example.test", "pay5")
    link = new_link(client, h, contract_id, "1000.00")
    mp.pay("333", link, reference="eac-de-otra-empresa")
    r = notify(client, link, "333")
    assert r.status_code == 200 and r.json["result"] == "ignored"
    with client.application.app_context():
        assert db.session.scalar(select(ContractPayment).where(ContractPayment.reference == "MP-333")) is None
    assert client.post(f"{API}/payments/mercadopago/webhook/{'0' * 32}?type=payment&data.id=1").status_code == 404
    assert client.post(f"{API}/payments/mercadopago/webhook/no-valido?type=payment&data.id=1").status_code == 404
    bad = client.post(f"{API}/payments/mercadopago/webhook/{link['public_id']}?type=payment&data.id=abc")
    assert bad.status_code == 400
    other = client.post(f"{API}/payments/mercadopago/webhook/{link['public_id']}?type=merchant_order&data.id=9")
    assert other.status_code == 200 and other.json["ignored"] is True


def test_invalid_signature_is_rejected_when_secret_configured(client, mp):
    _, h, contract_id = setup_company(client, mp, "pay6@example.test", "pay6")
    client.application.config["MP_CONNECT_WEBHOOK_SECRET"] = "webhook-secret-123456"
    link = new_link(client, h, contract_id, "1000.00")
    mp.pay("444", link)
    r = notify(client, link, "444", **{"x-signature": "ts=1,v1=" + "0" * 64, "x-request-id": "req-1"})
    assert r.status_code == 401
    with client.application.app_context():
        assert db.session.scalar(select(ContractPayment).where(ContractPayment.reference == "MP-444")) is None


def test_link_validation_and_balance(client, mp):
    _, h, contract_id = setup_company(client, mp, "pay7@example.test", "pay7", total="5000.00")
    url = f"{API}/contracts/{contract_id}/payment-links"
    assert client.post(url, headers=h, json={"amount": "6000"}).json["error"] == "payment_exceeds_balance"
    assert client.post(url, headers=h, json={"amount": "-1"}).status_code == 422
    assert client.post(url, headers=h, json={"amount": "10", "expires_in_days": 90}).status_code == 422
    assert client.post(url, headers=h, json={"amount": "10", "tenant_id": 1}).status_code == 422
    # Registrar manualmente un pago «mercadopago» no está permitido.
    manual = client.post(f"{API}/contracts/{contract_id}/payments", headers=h,
                         json={"amount": "10", "payment_type": "advance", "payment_method": "mercadopago"})
    assert manual.status_code == 400


def test_cancel_sync_and_disconnect(client, mp):
    tenant_id, h, contract_id = setup_company(client, mp, "pay8@example.test", "pay8")
    first = new_link(client, h, contract_id, "1000.00")
    r = client.post(f"{API}/contracts/{contract_id}/payment-links/{first['id']}/cancel", headers=h)
    assert r.status_code == 200 and r.json["status"] == "cancelled"
    assert any(c["method"] == "PUT" for c in mp.calls)
    assert client.post(f"{API}/contracts/{contract_id}/payment-links/{first['id']}/cancel",
                       headers=h).status_code == 409

    # Verificación manual: encuentra el pago aunque no llegue la notificación.
    second = new_link(client, h, contract_id, "2000.00")
    mp.pay("555", second)
    s = client.post(f"{API}/contracts/{contract_id}/payment-links/{second['id']}/sync", headers=h)
    assert s.status_code == 200 and s.json["status"] == "paid", s.json
    assert balance(client, h, contract_id)["balance"] == "8000.00"

    third = new_link(client, h, contract_id, "500.00")
    d = client.delete(f"{API}/payments/mercadopago/connection", headers=h)
    assert d.status_code == 200 and d.json["connection"]["status"] == "revoked"
    with client.application.app_context():
        conn = db.session.scalar(select(TenantPaymentConnection).where(TenantPaymentConnection.tenant_id == tenant_id))
        assert conn.access_token_enc is None and conn.refresh_token_enc is None
        assert db.session.get(ContractPaymentLink, third["id"]).status == "cancelled"
    assert client.post(f"{API}/contracts/{contract_id}/payment-links", headers=h,
                       json={"amount": "10"}).json["error"] == "not_connected"
    assert "payments.mercadopago_disconnected" in audit_actions(client, tenant_id)


def test_tenant_isolation(client, mp):
    _, h_a, contract_a = setup_company(client, mp, "pay9a@example.test", "pay9a")
    link = new_link(client, h_a, contract_a, "1000.00")
    _, h_b, _ = setup_company(client, mp, "pay9b@example.test", "pay9b")
    assert client.get(f"{API}/contracts/{contract_a}/payment-links", headers=h_b).status_code == 404
    assert client.post(f"{API}/contracts/{contract_a}/payment-links/{link['id']}/cancel",
                       headers=h_b).status_code == 404
    assert client.post(f"{API}/contracts/{contract_a}/payment-links", headers=h_b,
                       json={"amount": "10"}).status_code == 404
