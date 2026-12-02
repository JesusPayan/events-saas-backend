"""PLATFORM-ADV-01: métricas SaaS calculadas solo con datos registrados."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.extensions import db
from app.models.billing import BillingPlan, BillingPlanPrice, SubscriptionAudit, TenantSubscription
from app.models.mercadopago import MPPayment
from tests.test_identity import client  # noqa: F401
from tests.test_roles_catalog import grant, login, make_owner, owner

NOW = datetime.now(timezone.utc).replace(tzinfo=None)
MONTH = datetime.now(ZoneInfo("America/Mazatlan")).strftime("%Y-%m")
TODAY = datetime.now(ZoneInfo("America/Mazatlan")).date().isoformat()


def plan(code, month_amount, year_amount):
    p = BillingPlan(code=code, name=code.title(), active=True)
    db.session.add(p)
    db.session.flush()
    monthly = BillingPlanPrice(plan_id=p.id, currency="MXN", billing_interval="month", amount=Decimal(month_amount), active=True)
    yearly = BillingPlanPrice(plan_id=p.id, currency="MXN", billing_interval="year", amount=Decimal(year_amount), active=True)
    db.session.add_all([monthly, yearly])
    db.session.flush()
    return monthly, yearly


def sub(tenant_id, price, status, *, period_days=20, trial_days=None):
    s = TenantSubscription(tenant_id=tenant_id, plan_price_id=price.id, status=status, created_at=NOW,
                           current_period_start=NOW - timedelta(days=5),
                           current_period_end=NOW + timedelta(days=period_days),
                           trial_ends_at=NOW + timedelta(days=trial_days) if trial_days else None,
                           provider="mercadopago" if status != "trialing" else None)
    db.session.add(s)
    db.session.flush()
    return s


def audit(s, old, new, action):
    db.session.add(SubscriptionAudit(tenant_id=s.tenant_id, subscription_id=s.id, old_status=old, new_status=new,
                                     action=action, created_at=NOW - timedelta(minutes=5)))


def test_saas_metrics_from_recorded_data_and_permissions(client):
    tenants = [owner(client, f"saas{i}@example.test", f"saas{i}")[0] for i in range(5)]
    _, h_company = owner(client, "saas-company@example.test", "saas-company")
    owner(client, "saas-root@example.test", "saas-root")
    make_owner(client, "saas-root@example.test")
    h_root = login(client, "saas-root@example.test")
    with client.application.app_context():
        basic_m, _ = plan("basic", "299.00", "2511.60")
        pro_m, pro_y = plan("professional", "699.00", "5871.60")
        a = sub(tenants[0], pro_m, "active")                      # 699
        b = sub(tenants[1], pro_y, "active")                      # 5871.60 / 12 = 489.30
        sub(tenants[2], basic_m, "trialing", trial_days=10)       # prueba vigente: fuera del MRR
        c = sub(tenants[3], basic_m, "canceled")                  # perdida este mes
        audit(c, "active", "canceled", "mp_canceled")
        e = sub(tenants[4], basic_m, "active")                    # convertida de prueba este mes
        audit(e, None, "trialing", "assigned")
        audit(e, "trialing", "active", "mp_payment_verified")
        db.session.add_all([
            MPPayment(provider_payment_id="m1", provider_subscription_id="s1", status="approved",
                      amount=Decimal("699.00"), currency="MXN", created_at=NOW - timedelta(minutes=1)),
            MPPayment(provider_payment_id="m2", provider_subscription_id="s2", status="refunded",
                      amount=Decimal("299.00"), currency="MXN", created_at=NOW - timedelta(minutes=1),
                      reversed_at=NOW - timedelta(minutes=1)),
        ])
        db.session.commit()
    for category, amount in (("publicidad", "500.00"), ("infraestructura", "432.00")):
        r = client.post("/api/v1/platform/finance/expenses", json={
            "expense_date": TODAY, "amount": amount, "category": category, "description": category}, headers=h_root)
        assert r.status_code == 201, r.json

    r = client.get(f"/api/v1/platform/metrics?month={MONTH}", headers=h_root)
    assert r.status_code == 200, r.json
    m = r.json["metrics"]
    assert m["paying_companies"] == 3 and m["trials_active"] == 1
    assert m["mrr"] == "1487.30"                                  # 699 + 489.30 + 299
    assert m["arr"] == "17847.60" and m["arpu"] == "495.77"
    assert m["new_paying"] == 1 and m["churned"] == 1
    assert m["churn_rate"] == 33.3                                # 1 ÷ (3 − 1 + 1)
    assert m["trials_started"] == 1 and m["trials_converted"] == 1 and m["trial_conversion_rate"] == 100.0
    assert m["cac"] == "500.00" and m["ltv"] == "1487.30"         # 495.77 ÷ (1/3)
    assert m["collected"] == "998.00" and m["refunds"] == "299.00" and m["net_collected"] == "699.00"
    assert m["expenses"] == "932.00" and m["infrastructure"] == "432.00" and m["net_result"] == "-233.00"
    assert {p["code"]: p["companies"] for p in m["mrr_by_plan"]} == {"basic": 1, "professional": 2}
    assert m["companies"]["active"] >= 6 and "mrr" in m["definitions"]
    assert len(r.json["series"]) == 12 and r.json["series"][-1]["net_collected"] == "699.00"

    # Mes sin datos: no se inventan cifras.
    empty = client.get("/api/v1/platform/metrics?month=2020-01", headers=h_root).json["metrics"]
    assert empty["churn_rate"] is None and empty["ltv"] is None and empty["cac"] is None
    assert empty["gross_margin"] is None and empty["collected"] == "0.00"

    assert client.get("/api/v1/platform/metrics?month=2026-13", headers=h_root).status_code == 422
    # Solo con permiso de finanzas de plataforma (dueño); ni administradores ni empresas.
    owner(client, "saas-adm@example.test", "saas-adm")
    grant(client, h_root, "saas-adm@example.test", "platform_admin")
    assert client.get("/api/v1/platform/metrics", headers=login(client, "saas-adm@example.test")).status_code == 403
    assert client.get("/api/v1/platform/metrics", headers=h_company).status_code == 403
