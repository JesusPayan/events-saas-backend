"""FIN-01 + TEN-ADM: finanzas de la plataforma y de cada empresa; administración de empresas."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models import Tenant
from app.models.billing import BillingPlan, BillingPlanPrice, TenantSubscription
from app.models.contract import Contract
from app.models.contract_payment import ContractPayment
from app.models.finance import FinanceExpense, FinanceExpenseRevision
from app.models.mercadopago import MPCheckout, MPPayment
from app.models.quote import Quote
from app.services.billing.mercadopago_service import reconcile_payment
from app.services.contract_payment_service import confirm_payment, register_payment
from tests.test_identity import client  # noqa: F401
from tests.test_roles_catalog import audit_actions, grant, login, make_owner, new_event, owner

from zoneinfo import ZoneInfo

# «Hoy» en la zona horaria de las empresas de prueba (America/Mazatlan), no en UTC.
TODAY = datetime.now(ZoneInfo("America/Mazatlan")).date().isoformat()


def me(client, h):
    return client.get("/api/v1/auth/me", headers={"Authorization": h["Authorization"]}).json


def make_contract(client, tenant_id, user_id, client_id, event_id, total="10000.00", number="C-1", currency="MXN"):
    with client.application.app_context():
        quote = Quote(tenant_id=tenant_id, event_id=event_id, client_id=client_id, quote_number=f"Q-{number}",
                      status="accepted", currency=currency, subtotal=Decimal(total), total=Decimal(total),
                      created_by=user_id)
        db.session.add(quote)
        db.session.flush()
        contract = Contract(tenant_id=tenant_id, quote_id=quote.id, event_id=event_id, client_id=client_id,
                            contract_number=number, status="active", currency=currency, subtotal=Decimal(total),
                            discount_total=0, tax_total=0, total=Decimal(total), created_by=user_id)
        db.session.add(contract)
        db.session.commit()
        return contract.id


def pay(client, tenant_id, contract_id, user_id, amount, *, confirm=True, kind="advance"):
    with client.application.app_context():
        p = register_payment(tenant_id, contract_id, user_id, amount, kind, "bank_transfer")
        if confirm:
            confirm_payment(tenant_id, contract_id, p.id, user_id)
        return p.id


def company(client, email, slug):
    tenant_id, h = owner(client, email, slug)
    user_id = me(client, h)["id"]
    client_id, event_id = new_event(client, h)
    return tenant_id, h, user_id, client_id, event_id


def subscription_setup(client, tenant_id, sub_id="fin-sub", amount="299"):
    with client.application.app_context():
        plan = BillingPlan(code=f"plan-{sub_id}", name="Profesional", active=True)
        db.session.add(plan)
        db.session.flush()
        price = BillingPlanPrice(plan_id=plan.id, currency="MXN", billing_interval="month",
                                 amount=Decimal(amount), active=True)
        db.session.add(price)
        db.session.flush()
        db.session.add(MPCheckout(tenant_id=tenant_id, plan_price_id=price.id, payer_email="x@example.test",
                                  external_reference=f"ref-{sub_id}", provider_subscription_id=sub_id,
                                  status="authorized"))
        db.session.commit()


def mp_notify(client, payment_id, sub_id="fin-sub", status="approved", amount=299):
    body = {"id": payment_id, "preapproval_id": sub_id, "transaction_amount": amount, "currency_id": "MXN",
            "status": status}
    with client.application.app_context():
        with patch("app.services.billing.mercadopago_service.api", return_value=body):
            return reconcile_payment(payment_id)


def expense(client, h, prefix="", **extra):
    body = {"expense_date": TODAY, "amount": "1500.00", "currency": "MXN", "category": "transporte",
            "description": "Gasolina para el montaje", **extra}
    return client.post(f"/api/v1{prefix}/finance/expenses", json=body, headers=h)


# ----------------------------------------------------------------------------
# Finanzas de la empresa
# ----------------------------------------------------------------------------

def test_company_finance_counts_only_collected_money_and_totals_match(client):
    tenant_id, h, user_id, client_id, event_id = company(client, "fin-a@example.test", "fin-a")
    contract_id = make_contract(client, tenant_id, user_id, client_id, event_id, total="10000.00")
    pay(client, tenant_id, contract_id, user_id, "3000.00")                       # anticipo confirmado
    pay(client, tenant_id, contract_id, user_id, "2000.00", kind="installment")   # pago parcial confirmado
    pay(client, tenant_id, contract_id, user_id, "1000.00", confirm=False)        # pendiente: no es ingreso
    assert expense(client, h, event_id=event_id).status_code == 201

    r = client.get("/api/v1/finance/movements", headers=h)
    assert r.status_code == 200, r.json
    items = r.json["items"]
    assert {i["source"] for i in items} == {"contract_payment", "expense"}
    assert sorted(i["amount"] for i in items if i["type"] == "income") == ["2000.00", "3000.00"]
    income = [i for i in items if i["type"] == "income"]
    assert all(i["event"]["id"] == event_id and i["contract"]["number"] == "C-1" for i in income)
    mxn = r.json["totals"]["MXN"]
    assert mxn == {"income": "5000.00", "expenses": "1500.00", "refunds": "0.00", "net": "3500.00", "count": 3}

    summary = client.get("/api/v1/finance/summary", headers=h).json
    assert summary["totals"] == r.json["totals"]
    # Información separada (no suma al flujo): saldo por cobrar y pagos por confirmar.
    assert summary["receivables"]["MXN"] == {"receivable": "5000.00", "pending_confirmation": "1000.00"}
    assert "utilidad" in summary["notes"]["metric"]

    # Totales = movimientos filtrados (por tipo y por evento).
    only_income = client.get("/api/v1/finance/movements?type=income", headers=h).json
    assert only_income["totals"]["MXN"]["net"] == "5000.00" and only_income["total"] == 2
    by_event = client.get(f"/api/v1/finance/movements?event_id={event_id}", headers=h).json
    assert by_event["total"] == 3
    assert client.get("/api/v1/finance/movements?currency=USD", headers=h).json["totals"] == {}


def test_totals_are_per_currency_and_period_uses_effective_date(client):
    tenant_id, h, user_id, client_id, event_id = company(client, "fin-cur@example.test", "fin-cur")
    mxn = make_contract(client, tenant_id, user_id, client_id, event_id, total="1000.00", number="C-MXN")
    with client.application.app_context():
        quote2 = Quote(tenant_id=tenant_id, event_id=event_id, client_id=client_id, quote_number="Q-2",
                       status="accepted", currency="USD", total=Decimal("500"), subtotal=Decimal("500"),
                       created_by=user_id)
        db.session.add(quote2)
        db.session.flush()
        usd = Contract(tenant_id=tenant_id, quote_id=quote2.id, event_id=event_id, client_id=client_id,
                       contract_number="C-USD", status="active", currency="USD", subtotal=Decimal("500"),
                       discount_total=0, tax_total=0, total=Decimal("500"), created_by=user_id)
        db.session.add(usd)
        db.session.commit()
        usd_id = usd.id
    pay(client, tenant_id, mxn, user_id, "400.00")
    old = pay(client, tenant_id, usd_id, user_id, "100.00")
    with client.application.app_context():
        row = db.session.get(ContractPayment, old)
        row.confirmed_at = datetime(2025, 1, 15, 18, 0)  # periodo anterior
        db.session.commit()
    totals = client.get("/api/v1/finance/summary", headers=h).json["totals"]
    assert set(totals) == {"MXN"} and totals["MXN"]["income"] == "400.00"
    jan = client.get("/api/v1/finance/summary?from=2025-01-01&to=2025-01-31", headers=h).json["totals"]
    assert jan == {"USD": {"income": "100.00", "expenses": "0.00", "refunds": "0.00", "net": "100.00", "count": 1}}
    for bad in ("from=2025-13-01", "from=2025-02-01&to=2025-01-01", "type=otro", "currency=EUR", "event_id=abc"):
        assert client.get(f"/api/v1/finance/movements?{bad}", headers=h).status_code == 422, bad


def test_subscription_paid_to_easiacc_is_expense_without_duplicates_and_refund_offsets(client):
    tenant_id, h, *_ = company(client, "fin-sub@example.test", "fin-sub")
    subscription_setup(client, tenant_id)
    assert mp_notify(client, "pay-1")
    assert mp_notify(client, "pay-1")            # notificación duplicada: un solo efecto
    rows = client.get("/api/v1/finance/movements", headers=h).json
    subs = [i for i in rows["items"] if i["source"] == "mp_payment"]
    assert len(subs) == 1 and subs[0]["type"] == "expense" and subs[0]["category"] == "suscripcion_easiacc"
    assert subs[0]["id"] == f"mp_payment:{subs[0]['source_id']}"
    # La suscripción no se puede capturar a mano (evita duplicar el pago de origen).
    assert expense(client, h, category="suscripcion_easiacc").status_code == 422

    assert mp_notify(client, "pay-1", status="refunded")
    assert mp_notify(client, "pay-1", status="refunded")
    rows = client.get("/api/v1/finance/movements", headers=h).json
    refunds = [i for i in rows["items"] if i["type"] == "refund"]
    assert len(refunds) == 1 and refunds[0]["direction"] == "in"
    assert refunds[0]["original"]["source_id"] == subs[0]["source_id"]
    assert rows["totals"]["MXN"] == {"income": "0.00", "expenses": "299.00", "refunds": "299.00",
                                     "net": "0.00", "count": 2}


def test_expense_corrections_are_audited_and_voiding_is_idempotent(client):
    tenant_id, h, *_ = company(client, "fin-exp@example.test", "fin-exp")
    created = expense(client, h)
    assert created.status_code == 201
    eid = created.json["expense"]["id"]
    assert client.patch(f"/api/v1/finance/expenses/{eid}", json={"amount": "1600.00"}, headers=h).json["error"] == "reason_required"
    stale = client.patch(f"/api/v1/finance/expenses/{eid}", json={"amount": "1600.00", "reason": "Ticket", "version": 9}, headers=h)
    assert stale.status_code == 409 and stale.json["error"] == "stale_version"
    ok = client.patch(f"/api/v1/finance/expenses/{eid}", json={"amount": "1600.00", "reason": "Ticket correcto", "version": 1}, headers=h)
    assert ok.status_code == 200 and ok.json["changed"] and ok.json["expense"]["version"] == 2
    void = client.post(f"/api/v1/finance/expenses/{eid}/void", json={"reason": "Duplicado"}, headers=h)
    assert void.status_code == 200 and void.json["changed"]
    again = client.post(f"/api/v1/finance/expenses/{eid}/void", json={"reason": "Duplicado"}, headers=h)
    assert again.status_code == 200 and again.json["changed"] is False
    assert client.patch(f"/api/v1/finance/expenses/{eid}", json={"amount": "1.00", "reason": "x y z"}, headers=h).status_code == 409
    detail = client.get(f"/api/v1/finance/expenses/{eid}", headers=h).json
    assert [x["action"] for x in detail["history"]] == ["created", "updated", "voided"]
    assert detail["history"][1]["before"]["amount"] == "1500.00" and detail["history"][1]["after"]["amount"] == "1600.00"
    assert detail["history"][1]["actor_email"] == "fin-exp@example.test"
    assert client.get("/api/v1/finance/movements", headers=h).json["totals"] == {}   # anulado: fuera de totales
    assert {"finance.expense_created", "finance.expense_corrected", "finance.expense_voided"} <= set(audit_actions(client, tenant_id))
    for bad in ({"amount": "0"}, {"amount": "10.001"}, {"amount": True}, {"currency": "EUR"},
                {"category": "nada"}, {"description": ""}, {"expense_date": "2999-01-01"}, {"extra": 1}):
        assert expense(client, h, **bad).status_code in (400, 422), bad


def test_expense_creation_with_idempotency_key_has_single_effect(client):
    tenant_id, h, *_ = company(client, "fin-idem@example.test", "fin-idem")
    hk = {**h, "Idempotency-Key": "gasto-123"}
    first = expense(client, hk)
    second = expense(client, hk)
    assert first.status_code == second.status_code == 201
    assert first.json["expense"]["id"] == second.json["expense"]["id"]
    with client.application.app_context():
        assert db.session.query(FinanceExpense).filter_by(tenant_id=tenant_id).count() == 1
    conflict = expense(client, hk, amount="99.00")
    assert conflict.status_code == 409 and conflict.json["error"] == "idempotency_key_conflict"


def test_company_cannot_reach_other_company_finances(client):
    a, h_a, user_a, client_a, event_a = company(client, "fin-iso-a@example.test", "fin-iso-a")
    b, h_b, user_b, client_b, event_b = company(client, "fin-iso-b@example.test", "fin-iso-b")
    contract_b = make_contract(client, b, user_b, client_b, event_b, number="B-1")
    pay(client, b, contract_b, user_b, "777.00")
    eid_b = expense(client, h_b).json["expense"]["id"]
    # Otra empresa: ni listados, ni filtros, ni IDs, ni exportación.
    assert client.get("/api/v1/finance/movements", headers=h_a).json["totals"] == {}
    assert client.get(f"/api/v1/finance/movements?event_id={event_b}", headers=h_a).json["total"] == 0
    assert client.get(f"/api/v1/finance/expenses/{eid_b}", headers=h_a).status_code == 404
    assert client.patch(f"/api/v1/finance/expenses/{eid_b}", json={"amount": "1.00", "reason": "hack"}, headers=h_a).status_code == 404
    assert client.post(f"/api/v1/finance/expenses/{eid_b}/void", json={"reason": "hack"}, headers=h_a).status_code == 404
    assert expense(client, h_a, event_id=event_b).status_code == 404       # evento ajeno
    csv_a = client.get("/api/v1/finance/movements.csv", headers=h_a)
    assert csv_a.status_code == 200 and "777" not in csv_a.get_data(as_text=True)
    # Cambiar X-Tenant-ID a la otra empresa sin membresía: prohibido.
    assert client.get("/api/v1/finance/movements", headers={**h_a, "X-Tenant-ID": str(b)}).status_code == 403
    # El CSV respeta filtros y alcance; protege contra fórmulas.
    expense(client, h_b, description="=HYPERLINK(1)")
    text = client.get("/api/v1/finance/movements.csv?type=expense", headers=h_b).get_data(as_text=True)
    assert "'=HYPERLINK" in text and "777" not in text


def test_finance_permissions_by_role_and_delegated_access(client):
    tenant_id, h, *_ = company(client, "fin-role@example.test", "fin-role")
    for role, can_read, can_write in (("admin", True, True), ("staff", False, False), ("viewer", False, False)):
        email = f"fin-{role}@example.test"
        with client.application.app_context():
            from app.models.identity import Membership, User
            from app.services.members_service import ensure_role
            from werkzeug.security import generate_password_hash
            user = User(email=email, password_hash=generate_password_hash("a-very-long-password"), is_active=True)
            db.session.add(user)
            db.session.flush()
            role_row = ensure_role(tenant_id, role)
            db.session.add(Membership(tenant_id=tenant_id, user_id=user.id, role_id=role_row.id, status="active"))
            db.session.commit()
        hm = {**login(client, email), "X-Tenant-ID": str(tenant_id)}
        assert (client.get("/api/v1/finance/summary", headers=hm).status_code == 200) is can_read, role
        assert (expense(client, hm).status_code == 201) is can_write, role


def test_platform_permission_does_not_open_company_finances(client):
    tenant_id, h, *_ = company(client, "fin-cust@example.test", "fin-cust")
    owner(client, "fin-root@example.test", "fin-root")
    make_owner(client, "fin-root@example.test")
    h_root = login(client, "fin-root@example.test")
    assert client.get("/api/v1/finance/movements", headers={**h_root, "X-Tenant-ID": str(tenant_id)}).status_code == 403
    # Y un administrador de empresa no entra a las finanzas de la plataforma.
    assert client.get("/api/v1/platform/finance/summary", headers=h).status_code == 403
    assert client.post("/api/v1/platform/finance/expenses", json={}, headers=h).status_code == 403


# ----------------------------------------------------------------------------
# Finanzas de la plataforma
# ----------------------------------------------------------------------------

def test_platform_finance_income_refunds_expenses_and_scope(client):
    tenant_id, h, user_id, client_id, event_id = company(client, "fin-pl@example.test", "fin-pl")
    contract_id = make_contract(client, tenant_id, user_id, client_id, event_id, number="P-1")
    pay(client, tenant_id, contract_id, user_id, "5555.00")      # cobro de la empresa a su cliente
    subscription_setup(client, tenant_id, sub_id="pl-sub")
    assert mp_notify(client, "pl-1", sub_id="pl-sub")
    assert mp_notify(client, "pl-2", sub_id="pl-sub")
    assert mp_notify(client, "pl-1", sub_id="pl-sub", status="charged_back")
    assert mp_notify(client, "pl-3", sub_id="pl-sub", status="rejected") is not None   # fallido: sin ingreso
    expense(client, h)                                           # egreso privado de la empresa

    owner(client, "fin-plroot@example.test", "fin-plroot")
    make_owner(client, "fin-plroot@example.test")
    h_root = login(client, "fin-plroot@example.test")
    created = client.post("/api/v1/platform/finance/expenses", json={
        "expense_date": TODAY, "amount": "100.00", "currency": "MXN", "category": "infraestructura",
        "description": "Servidor"}, headers=h_root)
    assert created.status_code == 201, created.json
    assert client.post("/api/v1/platform/finance/expenses", json={
        "expense_date": TODAY, "amount": "1.00", "category": "infraestructura", "description": "x",
        "event_id": event_id}, headers=h_root).status_code == 422
    rows = client.get("/api/v1/platform/finance/movements", headers=h_root).json
    sources = {i["source"] for i in rows["items"]}
    assert sources == {"mp_payment", "mp_reversal", "expense"}   # nunca cobros ni egresos de empresas
    assert "5555.00" not in {i["amount"] for i in rows["items"]}
    assert rows["totals"]["MXN"] == {"income": "598.00", "expenses": "100.00", "refunds": "299.00",
                                     "net": "199.00", "count": 4}
    reversal = next(i for i in rows["items"] if i["source"] == "mp_reversal")
    assert reversal["category"] == "contracargo" and reversal["original"]["provider_payment_id"] == "pl-1"
    assert reversal["tenant"] == {"id": tenant_id, "name": "Empresa fin-pl"}
    by_company = client.get(f"/api/v1/platform/finance/movements?tenant_id={tenant_id}", headers=h_root).json
    assert by_company["totals"]["MXN"]["expenses"] == "0.00"   # los egresos de EasiAcc no son de la empresa
    other = client.get("/api/v1/platform/finance/movements?tenant_id=999999", headers=h_root).json
    assert other["totals"] == {}
    page = client.get("/api/v1/platform/finance/movements?per_page=2&page=2", headers=h_root).json
    assert page["total"] == 4 and len(page["items"]) == 2 and page["pages"] == 2
    notes = client.get("/api/v1/platform/finance/summary", headers=h_root).json["notes"]
    assert notes["undated_reversals"] == 0 and "comisiones" in notes["fees"].lower()


def test_platform_admin_without_finance_permission_is_denied(client):
    owner(client, "fin-own2@example.test", "fin-own2")
    make_owner(client, "fin-own2@example.test")
    h_root = login(client, "fin-own2@example.test")
    owner(client, "fin-adm2@example.test", "fin-adm2")
    assert grant(client, h_root, "fin-adm2@example.test", "platform_admin").status_code in (200, 201)
    h_adm = login(client, "fin-adm2@example.test")
    assert client.get("/api/v1/platform/finance/summary", headers=h_adm).status_code == 403
    assert client.get("/api/v1/platform/organizations", headers=h_adm).status_code == 200


def test_reversal_before_upgrade_is_reported_not_counted(client):
    tenant_id, *_ = company(client, "fin-old@example.test", "fin-old")
    subscription_setup(client, tenant_id, sub_id="old-sub")
    assert mp_notify(client, "old-1", sub_id="old-sub")
    with client.application.app_context():
        row = db.session.scalar(select(MPPayment).where(MPPayment.provider_payment_id == "old-1"))
        row.status, row.reversed_at = "refunded", None    # reverso registrado antes de v1.4.0
        db.session.commit()
    owner(client, "fin-oldroot@example.test", "fin-oldroot")
    make_owner(client, "fin-oldroot@example.test")
    h_root = login(client, "fin-oldroot@example.test")
    summary = client.get("/api/v1/platform/finance/summary", headers=h_root).json
    assert summary["totals"]["MXN"]["refunds"] == "0.00" and summary["notes"]["undated_reversals"] == 1


# ----------------------------------------------------------------------------
# Administración de empresas
# ----------------------------------------------------------------------------

def test_company_lifecycle_activate_suspend_reactivate_archive(client):
    tenant_id, h, *_ = company(client, "life@example.test", "life")
    other_id, h_other = owner(client, "life2@example.test", "life2")
    # La misma persona pertenece a otra empresa.
    with client.application.app_context():
        from app.models.identity import Membership, Role, User
        user = db.session.scalar(select(User).where(User.email == "life@example.test"))
        role = db.session.scalar(select(Role).where(Role.tenant_id == other_id, Role.name == "owner"))
        db.session.add(Membership(tenant_id=other_id, user_id=user.id, role_id=role.id, status="active"))
        db.session.commit()
    h_same_other = {**h, "X-Tenant-ID": str(other_id)}
    owner(client, "life-root@example.test", "life-root")
    make_owner(client, "life-root@example.test")
    h_root = login(client, "life-root@example.test")
    url = f"/api/v1/platform/organizations/{tenant_id}/status"

    assert client.patch(url, json={"status": "suspended"}, headers=h_root).json["error"] == "reason_required"
    r = client.patch(url, json={"status": "suspended", "reason": "Revisión de cuenta"}, headers=h_root)
    assert r.status_code == 200 and r.json["changed"]
    # La sesión emitida antes del cambio ya no opera esa empresa; la otra empresa sigue disponible.
    assert client.get("/api/v1/clients", headers=h).json["error"] == "tenant_suspended"
    assert client.get("/api/v1/clients", headers=h_same_other).status_code == 200
    retry = client.patch(url, json={"status": "suspended", "reason": "Revisión de cuenta"}, headers=h_root)
    assert retry.status_code == 200 and retry.json["changed"] is False
    assert client.patch(url, json={"status": "active"}, headers=h_root).json["changed"]
    assert client.get("/api/v1/clients", headers=h).status_code == 200

    r = client.patch(url, json={"status": "archived", "reason": "Solicitud del cliente"}, headers=h_root)
    assert r.status_code == 200 and r.json["organization"]["status"] == "archived"
    assert client.get("/api/v1/clients", headers=h).json["error"] == "tenant_archived"
    assert tenant_id not in me(client, h)["tenants"] and other_id in me(client, h)["tenants"]
    listed = client.get("/api/v1/platform/organizations?per_page=100", headers=h_root).json["items"]
    assert tenant_id not in {o["id"] for o in listed}
    archived = client.get("/api/v1/platform/organizations?status=archived&per_page=100", headers=h_root).json["items"]
    assert tenant_id in {o["id"] for o in archived}
    detail = client.get(f"/api/v1/platform/organizations/{tenant_id}", headers=h_root).json["organization"]
    assert detail["status_reason"] == "Solicitud del cliente" and detail["archived_at"]
    assert detail["status_changed_by"] == "life-root@example.test" and detail["actions"]["restore"]["allowed"]
    # Datos conservados: restaurar devuelve el acceso.
    assert client.patch(url, json={"status": "active", "reason": "Reactivación aprobada"}, headers=h_root).json["changed"]
    assert client.get("/api/v1/clients", headers=h).status_code == 200
    actions = audit_actions(client, tenant_id)
    for action in ("organization.suspend", "organization.activate", "organization.archive", "organization.restore"):
        assert action in actions
    with client.application.app_context():
        from app.models.platform import AuditEvent
        ev = db.session.scalar(select(AuditEvent).where(AuditEvent.action == "organization.archive",
                                                        AuditEvent.tenant_id == tenant_id))
        assert ev.details["previous"] == "active" and ev.details["status"] == "archived"
        assert ev.details["reason"] == "Solicitud del cliente" and ev.details["result"] == "applied"


def test_archive_blocked_with_automatic_renewal_and_never_touches_billing(client):
    tenant_id, h, *_ = company(client, "renew@example.test", "renew")
    subscription_setup(client, tenant_id, sub_id="renew-sub")
    assert mp_notify(client, "renew-1", sub_id="renew-sub")
    owner(client, "renew-root@example.test", "renew-root")
    make_owner(client, "renew-root@example.test")
    h_root = login(client, "renew-root@example.test")
    url = f"/api/v1/platform/organizations/{tenant_id}/status"
    blocked = client.patch(url, json={"status": "archived", "reason": "Baja"}, headers=h_root)
    assert blocked.status_code == 409 and blocked.json["error"] == "subscription_renewal_active"
    assert blocked.json["subscription"]["renews_automatically"] is True
    detail = client.get(f"/api/v1/platform/organizations/{tenant_id}", headers=h_root).json["organization"]
    assert detail["status"] == "active" and detail["actions"]["archive"]["blocked_reason"] == "subscription_renewal_active"
    assert "organization.status_rejected" in audit_actions(client, tenant_id)
    # Suspender no cambia la suscripción ni los pagos.
    with client.application.app_context():
        before = [(s.status, s.current_period_end) for s in db.session.query(TenantSubscription).all()]
    assert client.patch(url, json={"status": "suspended", "reason": "Revisión"}, headers=h_root).status_code == 200
    with client.application.app_context():
        assert [(s.status, s.current_period_end) for s in db.session.query(TenantSubscription).all()] == before
        assert db.session.query(MPPayment).count() == 1


def test_lifecycle_permissions_and_invalid_transitions(client):
    tenant_id, h, *_ = company(client, "perm-life@example.test", "perm-life")
    owner(client, "perm-own@example.test", "perm-own")
    make_owner(client, "perm-own@example.test")
    h_root = login(client, "perm-own@example.test")
    owner(client, "perm-adm@example.test", "perm-adm")
    grant(client, h_root, "perm-adm@example.test", "platform_admin")
    h_adm = login(client, "perm-adm@example.test")
    url = f"/api/v1/platform/organizations/{tenant_id}/status"
    # El administrador puede suspender, pero no archivar (permiso exclusivo del dueño).
    assert client.patch(url, json={"status": "suspended", "reason": "Revisión"}, headers=h_adm).status_code == 200
    assert client.patch(url, json={"status": "archived", "reason": "Baja"}, headers=h_adm).status_code == 403
    # Una empresa no administra su propio estado.
    assert client.patch(url, json={"status": "active"}, headers=h).status_code == 403
    assert client.get(f"/api/v1/platform/organizations/{tenant_id}", headers=h).status_code == 403
    assert client.patch(url, json={"status": "deleted"}, headers=h_root).status_code == 422
    assert client.patch(url, json={"status": "archived", "reason": "Baja definitiva"}, headers=h_root).status_code == 200
    bad = client.patch(url, json={"status": "suspended", "reason": "x y z"}, headers=h_root)
    assert bad.status_code == 409 and bad.json["error"] == "invalid_transition"
    assert client.patch(url, json={"status": "active"}, headers=h_root).json["error"] == "reason_required"
    assert client.get("/api/v1/platform/organizations/999999", headers=h_root).status_code == 404
