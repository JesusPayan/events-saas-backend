"""AGENDA-BILLING-01: planes administrables (Events y Agenda) y base de CFDI-01 (SQLite).

Sin precios sembrados: los planes nacen inactivos y sin precio. Las facturas solo se encolan con la bandera
``billing.cfdi`` y solo se timbran con el adaptador ``fake`` (folio de prueba).
"""
from decimal import Decimal
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models.billing import BillingPlanEntitlement, BillingPriceAudit, TenantSubscription
from app.models.cfdi import BillingInvoice, TenantFiscalProfile
from app.models.mercadopago import MPPayment
from app.models.modules import FeatureFlag
from app.services.billing import cfdi_provider, cfdi_service
from app.services.billing.entitlements_service import entitlement
from app.services.billing.mercadopago_service import reconcile_payment
from tests.test_billing_v1_hardening import API, _checkout, _invoice, _price
from tests.test_identity import client  # noqa: F401
from tests.test_roles_catalog import audit_actions, grant, login, make_owner, owner

ISSUER = {"CFDI_ISSUER_RFC": "EAS010101AB1", "CFDI_ISSUER_NAME": "Emisor de prueba",
          "CFDI_ISSUER_REGIME": "601", "CFDI_ISSUER_POSTAL_CODE": "64000", "CFDI_PRODUCT_KEY": "00000000",
          "CFDI_UNIT_KEY": "XXX", "CFDI_PRICES_INCLUDE_TAX": "true", "CFDI_TAX_RATE": "0.160000",
          "CFDI_PAYMENT_FORM": "99"}
PROFILE = {"rfc": "ABC010101AB1", "legal_name": "Empresa de Prueba", "tax_regime": "601",
           "postal_code": "64000", "cfdi_use": "G03", "email": "facturas@example.test"}


def set_flag(client, code, enabled):
    with client.application.app_context():
        flag = db.session.get(FeatureFlag, code)
        if flag is None:
            db.session.add(FeatureFlag(code=code, enabled=enabled, description=code))
        else:
            flag.enabled = enabled
        db.session.commit()


@pytest.fixture
def root(client):
    owner(client, "bill01-root@example.test", "bill01-root")
    make_owner(client, "bill01-root@example.test")
    return login(client, "bill01-root@example.test")


# ----------------------------------------------------------------------------------------------------------------
# Planes
# ----------------------------------------------------------------------------------------------------------------
def test_plan_admin_requires_plans_manage(client, root):
    _, tenant_h = owner(client, "bill01-ten@example.test", "bill01-ten")
    owner(client, "bill01-adm@example.test", "bill01-adm")
    assert grant(client, root, "bill01-adm@example.test", "platform_admin").status_code in (200, 201)
    admin_h = login(client, "bill01-adm@example.test")
    for headers, expected in ((tenant_h, 403), (admin_h, 403), ({}, 401)):
        assert client.get("/api/v1/billing/admin/plans", headers=headers).status_code == expected
        assert client.post("/api/v1/billing/admin/plans", headers=headers,
                           json={"code": "x-plan", "name": "X", "product_code": "agenda"}).status_code == expected
    # El administrador de plataforma sí opera facturas; la empresa no.
    assert client.get("/api/v1/billing/admin/invoices", headers=admin_h).status_code == 200
    assert client.get("/api/v1/billing/admin/invoices", headers=tenant_h).status_code == 403


def test_agenda_plan_lifecycle_without_seeded_prices(client, root):
    r = client.get("/api/v1/billing/admin/plans?product=agenda", headers=root)
    assert r.status_code == 200 and r.json["items"] == []          # nada sembrado
    assert [f["code"] for f in r.json["features"]["agenda"]] == ["agenda.access", "agenda.branches",
                                                                 "agenda.professionals"]
    for bad, error in (({"code": "AB", "name": "x", "product_code": "agenda"}, "invalid_code"),
                       ({"code": "free", "name": "x", "product_code": "agenda"}, "reserved_code"),
                       ({"code": "ag-x", "name": "x", "product_code": "pos"}, "invalid_product"),
                       ({"code": "ag-x", "name": " ", "product_code": "agenda"}, "required"),
                       ({"code": "ag-x", "name": "x", "product_code": "agenda", "price": 1}, "invalid_fields")):
        resp = client.post("/api/v1/billing/admin/plans", headers=root, json=bad)
        assert resp.status_code == 422 and resp.json["error"] == error, bad
    r = client.post("/api/v1/billing/admin/plans", headers=root,
                    json={"code": "agenda-solo", "name": "Agenda Solo", "product_code": "agenda"})
    assert r.status_code == 201, r.json
    plan = r.json["plan"]
    assert plan["active"] is False and plan["prices"] == [] and plan["entitlements"] == []
    pid = plan["id"]
    assert client.post("/api/v1/billing/admin/plans", headers=root,
                       json={"code": "agenda-solo", "name": "Otro", "product_code": "agenda"}).status_code == 409
    # Activar exige precio y límites.
    r = client.patch(f"/api/v1/billing/admin/plans/{pid}", headers=root, json={"active": True})
    assert r.status_code == 409 and r.json["error"] == "plan_without_price"
    # Límites: todos los derechos del producto, con tipos válidos.
    url = f"/api/v1/billing/admin/plans/{pid}/entitlements"
    for bad, error in (({"agenda.access": 1}, "missing_feature"),
                       ({"agenda.access": 2, "agenda.branches": 1, "agenda.professionals": 3}, "invalid_limit"),
                       ({"agenda.access": 1, "agenda.branches": -1, "agenda.professionals": 3}, "invalid_limit"),
                       ({"agenda.access": 1, "agenda.branches": True, "agenda.professionals": 3}, "invalid_limit"),
                       ({"agenda.access": 1, "agenda.branches": 1, "agenda.professionals": 3, "events": 1},
                        "unknown_feature")):
        resp = client.put(url, headers=root, json={"entitlements": bad})
        assert resp.status_code == 422 and resp.json["error"] == error, bad
    r = client.put(url, headers=root, json={"entitlements": {"agenda.access": 1, "agenda.branches": 1,
                                                             "agenda.professionals": None}})
    assert r.status_code == 200 and r.json["changed"] == ["agenda.access", "agenda.branches", "agenda.professionals"]
    # Primer precio (lo captura el dueño); el segundo para la misma moneda y periodo va por reprice.
    purl = f"/api/v1/billing/admin/plans/{pid}/prices"
    for bad in ({"currency": "EUR", "billing_interval": "month", "amount": "10.00"},
                {"currency": "MXN", "billing_interval": "week", "amount": "10.00"},
                {"currency": "MXN", "billing_interval": "month", "amount": "0"},
                {"currency": "MXN", "billing_interval": "month", "amount": "1e3"},
                {"currency": "MXN", "billing_interval": "month"}):
        assert client.post(purl, headers=root, json=bad).status_code == 422, bad
    r = client.post(purl, headers=root, json={"currency": "MXN", "billing_interval": "month", "amount": "123.45"})
    assert r.status_code == 201 and r.json["plan"]["prices"][0]["amount"] == "123.45"
    price_id = r.json["plan"]["prices"][0]["id"]
    r = client.post(purl, headers=root, json={"currency": "MXN", "billing_interval": "month", "amount": "150.00"})
    assert r.status_code == 409 and r.json["error"] == "price_exists_use_reprice"
    r = client.patch(f"/api/v1/billing/admin/plans/{pid}", headers=root, json={"active": True, "name": "Agenda Uno"})
    assert r.status_code == 200 and r.json["plan"]["active"] is True and r.json["plan"]["name"] == "Agenda Uno"
    # Una empresa de Events no ve el plan de Agenda en su catálogo, y el autoservicio no lo vende.
    tenant, tenant_h = owner(client, "bill01-ag@example.test", "bill01-ag")
    codes = [p["code"] for p in client.get("/api/v1/billing/plans", headers=tenant_h).json["items"]]
    assert "agenda-solo" not in codes
    # Asignación manual (plataforma): la suscripción de Agenda otorga acceso y límites de Agenda.
    r = client.post(f"/api/v1/billing/admin/tenants/{tenant}/subscriptions", headers=root,
                    json={"plan_price_id": price_id, "status": "trialing", "trial_days": 30})
    assert r.status_code == 201 and r.json["subscription"]["product_code"] == "agenda", r.json
    with client.application.app_context():
        assert entitlement(tenant, "agenda.access")["allowed"] is True
        assert entitlement(tenant, "agenda.branches")["limit"] == 1
    # Con suscripciones, los límites ya no cambian (se crea otro plan).
    r = client.put(url, headers=root, json={"entitlements": {"agenda.access": 1, "agenda.branches": 5,
                                                             "agenda.professionals": None}})
    assert r.status_code == 409 and r.json["error"] == "plan_in_use"
    listed = client.get("/api/v1/billing/admin/plans?product=agenda", headers=root).json["items"][0]
    assert listed["active_subscriptions"] == 1 and listed["entitlements_locked"] is True
    with client.application.app_context():
        audits = db.session.scalars(select(BillingPriceAudit).where(BillingPriceAudit.plan_id == pid)).all()
        assert [(a.action, a.old_amount, a.new_amount) for a in audits] == [("activate", None, Decimal("123.45"))]
    actions = audit_actions(client)
    for action in ("billing.plan_created", "billing.plan_entitlements_set", "billing.plan_price_created",
                   "billing.plan_activated"):
        assert action in actions
    assert client.get("/api/v1/billing/admin/plans?product=pos", headers=root).status_code == 422


def test_agenda_plan_activation_requires_access(client, root):
    pid = client.post("/api/v1/billing/admin/plans", headers=root,
                      json={"code": "agenda-off", "name": "Sin acceso", "product_code": "agenda"}).json["plan"]["id"]
    client.put(f"/api/v1/billing/admin/plans/{pid}/entitlements", headers=root,
               json={"entitlements": {"agenda.access": 0, "agenda.branches": 1, "agenda.professionals": 1}})
    client.post(f"/api/v1/billing/admin/plans/{pid}/prices", headers=root,
                json={"currency": "MXN", "billing_interval": "year", "amount": "10.00"})
    r = client.patch(f"/api/v1/billing/admin/plans/{pid}", headers=root, json={"active": True})
    assert r.status_code == 409 and r.json["error"] == "plan_without_access"
    assert client.patch(f"/api/v1/billing/admin/plans/{pid}", headers=root,
                        json={"active": "yes"}).status_code == 422
    assert client.patch("/api/v1/billing/admin/plans/999999", headers=root, json={"name": "x"}).status_code == 404


def test_free_tier_and_events_entitlements(client, root):
    with client.application.app_context():
        from app.services.billing.catalog_seed import seed_free_tier
        seed_free_tier()
    plans = client.get("/api/v1/billing/admin/plans?product=events", headers=root).json["items"]
    free = next(p for p in plans if p["code"] == "free")
    assert free["is_free_tier"] is True and free["entitlements_locked"] is True
    assert client.put(f"/api/v1/billing/admin/plans/{free['id']}/entitlements", headers=root,
                      json={"entitlements": {}}).status_code == 409
    assert client.patch(f"/api/v1/billing/admin/plans/{free['id']}", headers=root,
                        json={"active": False}).status_code == 409
    pid = client.post("/api/v1/billing/admin/plans", headers=root,
                      json={"code": "events-pro2", "name": "Pro 2", "product_code": "events"}).json["plan"]["id"]
    ents = {"members": 5, "clients": None, "events": 100, "inventory": 1, "quotes_contracts": 1,
            "advanced_reports": 0, "external_api": 0, "website": 0}
    r = client.put(f"/api/v1/billing/admin/plans/{pid}/entitlements", headers=root, json={"entitlements": ents})
    assert r.status_code == 200
    with client.application.app_context():
        rows = db.session.scalars(select(BillingPlanEntitlement).where(BillingPlanEntitlement.plan_id == pid)).all()
        assert {e.feature_code: e.limit_value for e in rows} == ents


# ----------------------------------------------------------------------------------------------------------------
# Datos fiscales
# ----------------------------------------------------------------------------------------------------------------
def test_fiscal_profile_validation_and_audit(client):
    tenant, h = owner(client, "bill01-fis@example.test", "bill01-fis")
    r = client.get("/api/v1/billing/fiscal-profile", headers=h)
    assert r.status_code == 200 and r.json["profile"] is None and r.json["invoicing_enabled"] is False
    assert {u["code"] for u in r.json["catalogs"]["cfdi_uses"]} == {"G03", "S01"}
    cases = (({**PROFILE, "rfc": "ABC"}, "invalid_rfc", "rfc"),
             ({**PROFILE, "rfc": "XAXX010101000"}, "generic_rfc_not_supported", "rfc"),
             ({**PROFILE, "tax_regime": "999"}, "invalid_tax_regime", "tax_regime"),
             ({**PROFILE, "tax_regime": "612"}, "tax_regime_not_allowed_for_rfc", "tax_regime"),
             ({**PROFILE, "postal_code": "6400"}, "invalid_postal_code", "postal_code"),
             ({**PROFILE, "cfdi_use": "G01"}, "invalid_cfdi_use", "cfdi_use"),
             ({**PROFILE, "rfc": "ABCD010101AB1", "tax_regime": "605"}, "cfdi_use_not_allowed_for_regime",
              "cfdi_use"),
             ({**PROFILE, "email": "no-es-correo"}, "invalid_email", "email"),
             ({**PROFILE, "legal_name": "<b>x</b>"}, "invalid_value", "legal_name"),
             ({**PROFILE, "extra": 1}, "invalid_fields", "extra"))
    for body, error, field in cases:
        r = client.put("/api/v1/billing/fiscal-profile", headers=h, json=body)
        assert r.status_code == 422 and (r.json["error"], r.json.get("field")) == (error, field), body
    r = client.put("/api/v1/billing/fiscal-profile", headers=h, json={**PROFILE, "rfc": " abc010101ab1 "})
    assert r.status_code == 200 and r.json["profile"]["rfc"] == "ABC010101AB1"
    assert r.json["profile"]["person_type"] == "moral"
    # Persona física con 605 y uso S01.
    r = client.put("/api/v1/billing/fiscal-profile", headers=h,
                   json={**PROFILE, "rfc": "ABCD010101AB1", "tax_regime": "605", "cfdi_use": "S01"})
    assert r.status_code == 200 and r.json["changed"] == ["cfdi_use", "rfc", "tax_regime"]
    assert r.json["profile"]["person_type"] == "fisica"
    with client.application.app_context():
        from app.models.platform import AuditEvent
        events = db.session.scalars(select(AuditEvent).where(AuditEvent.tenant_id == tenant,
                                                             AuditEvent.action.like("billing.fiscal_%"))).all()
        assert [e.action for e in events] == ["billing.fiscal_profile_created", "billing.fiscal_profile_updated"]
        assert "ABCD010101AB1" not in str([e.details for e in events])   # sin valores fiscales en la bitácora
    # Otra empresa no ve los datos.
    _, other_h = owner(client, "bill01-fis2@example.test", "bill01-fis2")
    assert client.get("/api/v1/billing/fiscal-profile", headers=other_h).json["profile"] is None
    assert client.get("/api/v1/billing/fiscal-profile").status_code == 401


# ----------------------------------------------------------------------------------------------------------------
# Facturas (CFDI-01)
# ----------------------------------------------------------------------------------------------------------------
def _paid(client, tenant, payment_id, provider_id):
    with client.application.app_context():
        price = _price(code="bill01-" + provider_id)
        _checkout(tenant, price, provider_id=provider_id)
        with patch(API, return_value=_invoice(payment_id, provider_id=provider_id)):
            assert reconcile_payment(payment_id) is True


def test_no_invoice_without_flag(client):
    tenant, _ = owner(client, "bill01-nf@example.test", "bill01-nf")
    _paid(client, tenant, "pay-nf", "sub-nf")
    with client.application.app_context():
        assert db.session.query(MPPayment).count() == 1
        assert db.session.query(BillingInvoice).count() == 0


def test_invoice_queue_stamp_and_reversal(client, root):
    set_flag(client, "billing.cfdi", True)
    tenant, h = owner(client, "bill01-inv@example.test", "bill01-inv")
    _paid(client, tenant, "pay-1", "sub-inv")
    with client.application.app_context():
        invoice = db.session.query(BillingInvoice).one()
        assert invoice.status == "needs_fiscal_data" and invoice.amount == Decimal("299.00")
        assert invoice.description == "Suscripción Básico (mensual)" and invoice.product_code == "events"
        sub = db.session.query(TenantSubscription).one()
        assert sub.status == "active"                                  # el pago no depende de la factura
        # Sin PAC ni emisor no se timbra nada.
        assert cfdi_service.process_due()["skipped"] == "provider_disabled"
    # Al capturar los datos fiscales la factura vuelve a la cola.
    r = client.put("/api/v1/billing/fiscal-profile", headers=h, json=PROFILE)
    assert r.status_code == 200
    app = client.application
    app.config["CFDI_PROVIDER"] = "fake"
    with app.app_context():
        assert db.session.query(BillingInvoice).one().status == "pending"
        assert cfdi_service.process_due()["skipped"] == "issuer_not_configured"
        app.config.update(ISSUER)
        before = len(cfdi_provider.OUTBOX)
        summary = cfdi_service.process_due()
        assert summary["stamped"] == 1, summary
        invoice = db.session.query(BillingInvoice).one()
        assert invoice.status == "stamped" and invoice.test_mode is True and len(invoice.uuid) == 36
        assert invoice.recipient["rfc"] == "ABC010101AB1"
        payload = cfdi_provider.OUTBOX[before]["payload"]
        # Precio con IVA incluido: 299.00 = 257.76 + 41.24
        assert (payload["subtotal"], payload["total"]) == ("257.76", "299.00")
        assert payload["conceptos"][0]["traslados"][0]["importe"] == "41.24"
        assert payload["receptor"]["uso"] == "G03" and payload["emisor"]["rfc"] == ISSUER["CFDI_ISSUER_RFC"]
        # Cambiar los datos después no altera la factura timbrada.
    client.put("/api/v1/billing/fiscal-profile", headers=h, json={**PROFILE, "postal_code": "01000"})
    with app.app_context():
        assert db.session.query(BillingInvoice).one().recipient["postal_code"] == "64000"
        # Reembolso posterior: se marca para revisión (no se cancela ante el SAT).
        with patch(API, return_value=_invoice("pay-1", provider_id="sub-inv", charge="refunded")):
            assert reconcile_payment("pay-1") is True
        invoice = db.session.query(BillingInvoice).one()
        assert invoice.status == "stamped" and invoice.review_reason == "payment_reversed"
    # La empresa ve su factura; otra empresa no.
    items = client.get("/api/v1/billing/invoices", headers=h).json["items"]
    assert len(items) == 1 and items[0]["test_mode"] is True and "last_error" not in items[0]
    _, other_h = owner(client, "bill01-inv2@example.test", "bill01-inv2")
    assert client.get("/api/v1/billing/invoices", headers=other_h).json["total"] == 0
    review = client.get("/api/v1/billing/admin/invoices?status=review", headers=root).json
    assert review["total"] == 1 and review["status"]["issuer_configured"] is True
    assert review["items"][0]["recipient_rfc"] == "ABC010101AB1"
    assert client.get("/api/v1/billing/admin/invoices?status=bad", headers=root).status_code == 422
    for key in ISSUER:
        app.config[key] = ""
    app.config["CFDI_PROVIDER"] = "disabled"


def test_unstamped_invoice_canceled_on_reversal_and_retry(client, root):
    set_flag(client, "billing.cfdi", True)
    tenant, h = owner(client, "bill01-rv@example.test", "bill01-rv")
    client.put("/api/v1/billing/fiscal-profile", headers=h, json=PROFILE)
    _paid(client, tenant, "pay-rv", "sub-rv")
    app = client.application
    with app.app_context():
        assert db.session.query(BillingInvoice).one().status == "pending"
        with patch(API, return_value=_invoice("pay-rv", provider_id="sub-rv", charge="charged_back")):
            assert reconcile_payment("pay-rv") is True
        invoice = db.session.query(BillingInvoice).one()
        assert (invoice.status, invoice.status_reason) == ("canceled", "payment_reversed")
    # Fallas del PAC: reintento con espera y luego definitivo; el reintento manual lo audita.
    tenant, h2 = owner(client, "bill01-rv2@example.test", "bill01-rv2")   # una suscripción de Events por empresa
    client.put("/api/v1/billing/fiscal-profile", headers=h2, json=PROFILE)
    _paid(client, tenant, "pay-f", "sub-f")
    app.config.update(ISSUER, CFDI_PROVIDER="fake")
    with app.app_context():
        with patch.object(cfdi_provider, "stamp", side_effect=cfdi_provider.CfdiProviderError("timeout")):
            assert cfdi_service.process_due()["retry"] == 1
            assert cfdi_service.process_due()["processed"] == 0           # aún no toca
        invoice = db.session.scalar(select(BillingInvoice).where(BillingInvoice.status == "failed"))
        assert invoice.attempts == 1 and invoice.next_attempt_at is not None and invoice.last_error == "timeout"
        with patch.object(cfdi_provider, "stamp",
                          side_effect=cfdi_provider.CfdiProviderError("rfc_not_found", retryable=False)):
            invoice.next_attempt_at = None
            invoice.status = "pending"
            db.session.commit()
            assert cfdi_service.process_due()["failed"] == 1
        invoice_id = invoice.id
        db.session.refresh(invoice)
        assert (invoice.status, invoice.status_reason, invoice.next_attempt_at) == ("failed", "rejected", None)
        assert cfdi_service.process_due()["processed"] == 0               # definitivo: solo a mano
    r = client.post(f"/api/v1/billing/admin/invoices/{invoice_id}/retry", headers=root)
    assert r.status_code == 200 and r.json["invoice"]["status"] == "pending" and r.json["invoice"]["attempts"] == 0
    assert client.post(f"/api/v1/billing/admin/invoices/{invoice_id}/retry", headers=root).status_code == 409
    assert client.post("/api/v1/billing/admin/invoices/999999/retry", headers=root).status_code == 404
    assert "billing.invoice_retry" in audit_actions(client, tenant)
    with app.app_context():
        assert cfdi_service.process_due()["stamped"] == 1
    for key in ISSUER:
        app.config[key] = ""
    app.config["CFDI_PROVIDER"] = "disabled"


def test_flag_and_profile_model_defaults(client):
    with client.application.app_context():
        assert cfdi_service.enabled() is False
        assert cfdi_service.status()["provider"] == "disabled"
        assert set(cfdi_service.status()["missing_config"]) == set(cfdi_service.ISSUER_KEYS)
        assert db.session.query(TenantFiscalProfile).count() == 0
