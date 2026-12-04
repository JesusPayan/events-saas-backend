"""PLATFORM-ADV-01: métricas SaaS de EasiAcc (MRR, ARR, ARPU, churn, conversión, LTV, CAC).

Todas se calculan con datos registrados (suscripciones, su bitácora, pagos verificados de Mercado
Pago y egresos de la plataforma). Cuando no hay datos suficientes el valor es ``None`` con su motivo;
nunca se estiman cifras para rellenar. Montos en MXN (los precios vigentes están en MXN).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select

from app.extensions import db
from app.models import Tenant
from app.models.billing import BillingPlan, BillingPlanPrice, SubscriptionAudit, TenantSubscription
from app.models.finance import FinanceExpense
from app.models.mercadopago import MPPayment
from app.services import finance_service as fin

PAYING = ("active", "past_due")
CHURN_STATUSES = ("canceled", "expired")
CENT = Decimal("0.01")


def _money(value):
    return None if value is None else format(Decimal(value).quantize(CENT), "f")


def _ratio(num, den, digits=1):
    return None if not den else round(float(num) * 100 / float(den), digits)


def _month_bounds(month: date):
    start = month.replace(day=1)
    end = (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    lo, hi = fin._utc_bounds(start, end, fin.platform_zone())
    return start, end, lo, hi


def _latest_subscriptions():
    """Última suscripción de Events de cada empresa con su precio y plan.

    AGENDA-CORE-01: las métricas siguen siendo de Events; las de la suite se agregan cuando Agenda se venda.
    """
    latest = select(TenantSubscription.tenant_id, func.max(TenantSubscription.id).label("sid")) \
        .where(TenantSubscription.product_code == "events") \
        .group_by(TenantSubscription.tenant_id).subquery()
    return db.session.execute(select(TenantSubscription, BillingPlanPrice, BillingPlan).join(
        latest, latest.c.sid == TenantSubscription.id).join(
        BillingPlanPrice, BillingPlanPrice.id == TenantSubscription.plan_price_id).join(
        BillingPlan, BillingPlan.id == BillingPlanPrice.plan_id)).all()


def _monthly(price):
    amount = Decimal(price.amount)
    return amount / 12 if price.billing_interval == "year" else amount


def saas_metrics(month: date, now: datetime | None = None):
    now = now or fin.utc_now()
    start, end, lo, hi = _month_bounds(month)
    rows = _latest_subscriptions()

    paying = [(s, p, pl) for s, p, pl in rows
              if s.status in PAYING and s.current_period_end and s.current_period_end > now]
    trials = [(s, p, pl) for s, p, pl in rows
              if s.status == "trialing" and s.trial_ends_at and s.trial_ends_at > now]
    mrr = sum((_monthly(p) for _, p, _ in paying), Decimal("0"))
    by_plan = {}
    for s, p, pl in paying:
        item = by_plan.setdefault(pl.code, {"plan": pl.name, "companies": 0, "mrr": Decimal("0")})
        item["companies"] += 1
        item["mrr"] += _monthly(p)

    audits = db.session.scalars(select(SubscriptionAudit).join(
        TenantSubscription, TenantSubscription.id == SubscriptionAudit.subscription_id).where(
        TenantSubscription.product_code == "events",
        SubscriptionAudit.created_at >= lo, SubscriptionAudit.created_at < hi)).all()
    churned = {a.tenant_id for a in audits if a.new_status in CHURN_STATUSES and a.old_status in PAYING}
    new_paying = {a.tenant_id for a in audits if a.new_status == "active" and a.old_status not in PAYING}
    converted = {a.tenant_id for a in audits if a.old_status == "trialing" and a.new_status == "active"}
    trials_started = {a.tenant_id for a in audits if a.new_status == "trialing" and a.action == "assigned"}

    # Empresas que pagaban al inicio del mes ≈ pagan ahora − nuevas del mes + perdidas del mes.
    # Solo es válido para el mes en curso: para meses pasados no hay foto histórica de suscripciones.
    current = start == datetime.now(fin.platform_zone()).date().replace(day=1)
    base = (len(paying) - len(new_paying) + len(churned)) if current else 0
    churn_rate = _ratio(len(churned), base)

    collected = db.session.scalar(select(func.coalesce(func.sum(MPPayment.amount), 0)).where(
        MPPayment.created_at >= lo, MPPayment.created_at < hi)) or Decimal("0")
    reversed_amount = db.session.scalar(select(func.coalesce(func.sum(MPPayment.amount), 0)).where(
        MPPayment.status.in_(fin.REVERSED), MPPayment.reversed_at >= lo, MPPayment.reversed_at < hi)) or Decimal("0")
    expenses = dict(db.session.execute(select(FinanceExpense.category, func.sum(FinanceExpense.amount)).where(
        FinanceExpense.scope == "platform", FinanceExpense.status == "active", FinanceExpense.currency == "MXN",
        FinanceExpense.expense_date >= start, FinanceExpense.expense_date <= end)
        .group_by(FinanceExpense.category)).all())
    total_expenses = sum((Decimal(v) for v in expenses.values()), Decimal("0"))
    net_collected = Decimal(collected) - Decimal(reversed_amount)
    marketing = Decimal(expenses.get("publicidad") or 0)
    arpu = (mrr / len(paying)) if paying else None
    monthly_churn = (Decimal(len(churned)) / base) if base else None
    statuses = dict(db.session.execute(select(Tenant.status, func.count(Tenant.id)).group_by(Tenant.status)).all())

    return {
        "month": start.strftime("%Y-%m"), "currency": "MXN", "as_of": now.isoformat() + "Z",
        "is_current_month": current,
        "snapshot_note": "MRR, ARR, ARPU, empresas que pagan y pruebas son la foto actual; churn y LTV solo se "
                         "calculan para el mes en curso. Movimientos, cobros y egresos corresponden al mes elegido.",
        "mrr": _money(mrr), "arr": _money(mrr * 12), "arpu": _money(arpu),
        "paying_companies": len(paying), "trials_active": len(trials),
        "mrr_by_plan": [{"code": k, "plan": v["plan"], "companies": v["companies"], "mrr": _money(v["mrr"])}
                        for k, v in sorted(by_plan.items())],
        "companies": {"active": statuses.get("active", 0), "suspended": statuses.get("suspended", 0),
                      "archived": statuses.get("archived", 0), "total": sum(statuses.values())},
        "new_paying": len(new_paying), "churned": len(churned), "churn_rate": churn_rate,
        "trials_started": len(trials_started), "trials_converted": len(converted),
        "trial_conversion_rate": _ratio(len(converted), len(trials_started)),
        "ltv": _money(arpu / monthly_churn) if arpu is not None and monthly_churn else None,
        "cac": _money(marketing / len(new_paying)) if new_paying and marketing else None,
        "collected": _money(collected), "refunds": _money(reversed_amount), "net_collected": _money(net_collected),
        "expenses": _money(total_expenses),
        "expenses_by_category": {k: _money(v) for k, v in sorted(expenses.items())},
        "infrastructure": _money(expenses.get("infraestructura") or 0),
        "net_result": _money(net_collected - total_expenses),
        "gross_margin": _ratio(net_collected - total_expenses, net_collected) if net_collected else None,
        "definitions": DEFINITIONS,
    }


def revenue_series(months=12, now: datetime | None = None):
    """Cobrado neto por mes (pagos verificados − reversos), últimos ``months`` meses."""
    now = now or fin.utc_now()
    today = datetime.now(fin.platform_zone()).date()
    out, cursor = [], today.replace(day=1)
    for _ in range(months):
        start, end, lo, hi = _month_bounds(cursor)
        collected = db.session.scalar(select(func.coalesce(func.sum(MPPayment.amount), 0)).where(
            MPPayment.created_at >= lo, MPPayment.created_at < hi)) or 0
        reversed_amount = db.session.scalar(select(func.coalesce(func.sum(MPPayment.amount), 0)).where(
            MPPayment.status.in_(fin.REVERSED), MPPayment.reversed_at >= lo, MPPayment.reversed_at < hi)) or 0
        out.append({"month": start.strftime("%Y-%m"), "net_collected": _money(Decimal(collected) - Decimal(reversed_amount))})
        cursor = (start - timedelta(days=1)).replace(day=1)
    return list(reversed(out))


DEFINITIONS = {
    "mrr": "Suma del precio mensual (anual ÷ 12) de la última suscripción de cada empresa en estado active o past_due con periodo vigente. Excluye pruebas y canceladas.",
    "arr": "MRR × 12.",
    "arpu": "MRR ÷ empresas que pagan.",
    "churn_rate": "Empresas que pasaron de active/past_due a canceled/expired en el mes ÷ empresas que pagaban al inicio del mes (estimadas como: pagan hoy − nuevas del mes + perdidas del mes).",
    "trial_conversion_rate": "Empresas que pasaron de trialing a active en el mes ÷ pruebas asignadas en el mes.",
    "ltv": "ARPU ÷ churn mensual. Vacío si no hubo churn en el mes (no se extrapola).",
    "cac": "Egresos de la categoría «publicidad» del mes ÷ empresas nuevas que pagan en el mes. Vacío sin datos.",
    "net_collected": "Pagos de suscripción verificados en Mercado Pago − reembolsos/contracargos del mes (flujo, no utilidad contable).",
    "gross_margin": "(Cobrado neto − egresos registrados de la plataforma) ÷ cobrado neto.",
}
