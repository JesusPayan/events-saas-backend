"""AGENDA-BILLING-01: administración de planes desde el panel de plataforma (solo ``platform.plans.manage``).

- Los planes nuevos (de Events o de Agenda) nacen **inactivos y sin precio**: el dueño captura nombre, límites y
  primer precio. Nada se siembra con precios (D-09 pendiente).
- Activar un plan exige al menos un precio activo y sus límites. Un plan activo aparece en el catálogo de su producto;
  el autoservicio de pago sigue vendiendo solo Events (``product_not_purchasable``).
- Los límites (``billing_plan_entitlements``) no se cambian si el plan tiene suscripciones (vigentes o no): se crea
  otro plan. Así ninguna empresa ve cambiar las condiciones que contrató.
- Los precios después del primero se cambian con las versiones existentes (``reprice``), nunca en su lugar.
Todo queda en la bitácora (``audit_events`` y ``billing_price_audits``).
"""
import re
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.billing import (
    BillingPlan, BillingPlanEntitlement, BillingPlanPrice, BillingPriceAudit, TenantSubscription,
)
from app.services.platform_service import record_audit

# Derechos que se pueden configurar por producto. ``counted`` = número máximo (vacío = ilimitado);
# ``switch`` = incluido (1) o no (0).
FEATURES = {
    "events": (
        ("members", "counted", "Usuarios"),
        ("clients", "counted", "Clientes"),
        ("events", "counted", "Eventos"),
        ("inventory", "switch", "Inventario"),
        ("quotes_contracts", "switch", "Cotizaciones y contratos"),
        ("advanced_reports", "switch", "Reportes avanzados"),
        ("external_api", "switch", "API externa"),
        ("website", "switch", "Página web"),
    ),
    "agenda": (
        ("agenda.access", "switch", "Acceso a EasiAcc Agenda"),
        ("agenda.branches", "counted", "Sucursales"),
        ("agenda.professionals", "counted", "Profesionales"),
    ),
}
PRODUCTS = tuple(FEATURES)
RESERVED_CODES = frozenset({"free"})
CODE_RE = re.compile(r"^[a-z][a-z0-9_-]{2,59}$")
CURRENCIES = ("MXN", "USD")
INTERVALS = ("month", "year")
MAX_AMOUNT = Decimal("999999.99")
AMOUNT_RE = re.compile(r"^\d{1,6}(\.\d{1,2})?$")
MAX_LIMIT = 1_000_000
LIVE_STATUSES = ("active", "trialing", "past_due", "paused")


class PlanAdminError(Exception):
    def __init__(self, code, status=422, field=None):
        super().__init__(code)
        self.code, self.status, self.field = code, status, field


def _iso(value):
    return value.isoformat() if value else None


def feature_catalog():
    return {product: [{"code": c, "kind": k, "label": label} for c, k, label in items]
            for product, items in FEATURES.items()}


def _text(value, field, max_len, *, required=True):
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise PlanAdminError("required", field=field)
        return None
    if not isinstance(value, str):
        raise PlanAdminError("invalid_value", field=field)
    value = " ".join(value.split())
    if len(value) > max_len or "<" in value or ">" in value:
        raise PlanAdminError("invalid_value", field=field)
    return value


def _subscription_count(plan_id, statuses=None):
    query = (select(func.count(TenantSubscription.id))
             .join(BillingPlanPrice, BillingPlanPrice.id == TenantSubscription.plan_price_id)
             .where(BillingPlanPrice.plan_id == plan_id))
    if statuses:
        query = query.where(TenantSubscription.status.in_(statuses))
    return int(db.session.scalar(query) or 0)


def serialize(plan):
    prices = db.session.scalars(select(BillingPlanPrice).where(BillingPlanPrice.plan_id == plan.id)
                                .order_by(BillingPlanPrice.billing_interval, BillingPlanPrice.currency,
                                          BillingPlanPrice.version.desc())).all()
    ents = db.session.scalars(select(BillingPlanEntitlement).where(BillingPlanEntitlement.plan_id == plan.id)
                              .order_by(BillingPlanEntitlement.feature_code)).all()
    total_subs = _subscription_count(plan.id)
    return {
        "id": plan.id, "code": plan.code, "name": plan.name, "description": plan.description,
        "product_code": plan.product_code, "active": bool(plan.active), "created_at": _iso(plan.created_at),
        "is_free_tier": plan.code in RESERVED_CODES,
        "active_subscriptions": _subscription_count(plan.id, LIVE_STATUSES),
        "total_subscriptions": total_subs,
        "entitlements_locked": total_subs > 0 or plan.code in RESERVED_CODES,
        "prices": [{"id": p.id, "currency": p.currency, "billing_interval": p.billing_interval,
                    "amount": str(p.amount), "version": p.version, "active": bool(p.active)} for p in prices],
        "entitlements": [{"feature_code": e.feature_code, "limit_value": e.limit_value} for e in ents],
    }


def list_plans(product=None):
    query = select(BillingPlan)
    if product:
        if product not in PRODUCTS:
            raise PlanAdminError("invalid_product", field="product")
        query = query.where(BillingPlan.product_code == product)
    return [serialize(p) for p in db.session.scalars(query.order_by(BillingPlan.product_code, BillingPlan.id))]


def get_plan(plan_id, *, lock=False):
    query = select(BillingPlan).where(BillingPlan.id == plan_id)
    plan = db.session.scalar(query.with_for_update() if lock else query)
    if plan is None:
        raise PlanAdminError("plan_not_found", 404)
    return plan


def create_plan(body, actor_id):
    if not isinstance(body, dict):
        raise PlanAdminError("invalid_json", 400)
    if set(body) - {"code", "name", "description", "product_code"}:
        raise PlanAdminError("invalid_fields")
    code = body.get("code")
    if not isinstance(code, str) or not CODE_RE.match(code.strip()):
        raise PlanAdminError("invalid_code", field="code")
    code = code.strip()
    if code in RESERVED_CODES:
        raise PlanAdminError("reserved_code", field="code")
    product = body.get("product_code")
    if product not in PRODUCTS:
        raise PlanAdminError("invalid_product", field="product_code")
    name = _text(body.get("name"), "name", 120)
    description = _text(body.get("description"), "description", 500, required=False)
    try:
        if db.session.scalar(select(BillingPlan.id).where(BillingPlan.code == code)) is not None:
            raise PlanAdminError("plan_code_taken", 409, field="code")
        plan = BillingPlan(code=code, name=name, description=description, product_code=product, active=False)
        db.session.add(plan)
        db.session.flush()
        record_audit(actor_id, "billing.plan_created", target_type="billing_plan", target_id=plan.id,
                     details={"code": code, "product_code": product})
        db.session.commit()
        return plan
    except IntegrityError:
        db.session.rollback()
        raise PlanAdminError("plan_code_taken", 409, field="code")
    except Exception:
        db.session.rollback()
        raise


def update_plan(plan_id, body, actor_id):
    if not isinstance(body, dict) or not body:
        raise PlanAdminError("invalid_json", 400)
    if set(body) - {"name", "description", "active"}:
        raise PlanAdminError("invalid_fields")
    try:
        plan = get_plan(plan_id, lock=True)
        changes = {}
        if "name" in body:
            name = _text(body["name"], "name", 120)
            if name != plan.name:
                changes["name"], plan.name = True, name
        if "description" in body:
            description = _text(body["description"], "description", 500, required=False)
            if description != plan.description:
                changes["description"], plan.description = True, description
        if "active" in body:
            if not isinstance(body["active"], bool):
                raise PlanAdminError("invalid_value", field="active")
            if plan.code in RESERVED_CODES:
                raise PlanAdminError("free_tier_locked", 409)
            if body["active"] != bool(plan.active):
                if body["active"]:
                    has_price = db.session.scalar(select(BillingPlanPrice.id).where(
                        BillingPlanPrice.plan_id == plan.id, BillingPlanPrice.active.is_(True)).limit(1))
                    if has_price is None:
                        raise PlanAdminError("plan_without_price", 409)
                    has_limits = db.session.scalar(select(BillingPlanEntitlement.id).where(
                        BillingPlanEntitlement.plan_id == plan.id).limit(1))
                    if has_limits is None:
                        raise PlanAdminError("plan_without_entitlements", 409)
                    if plan.product_code == "agenda" and not _includes(plan.id, "agenda.access"):
                        raise PlanAdminError("plan_without_access", 409)
                changes["active"], plan.active = body["active"], body["active"]
        if not changes:
            raise PlanAdminError("state_unchanged", 409)
        action = "billing.plan_updated"
        if "active" in changes:
            action = "billing.plan_activated" if changes["active"] else "billing.plan_deactivated"
        record_audit(actor_id, action, target_type="billing_plan", target_id=plan.id,
                     details={"fields": sorted(changes)})
        db.session.commit()
        return plan
    except Exception:
        db.session.rollback()
        raise


def _includes(plan_id, feature):
    row = db.session.scalar(select(BillingPlanEntitlement).where(
        BillingPlanEntitlement.plan_id == plan_id, BillingPlanEntitlement.feature_code == feature))
    return row is not None and (row.limit_value is None or row.limit_value > 0)


def set_entitlements(plan_id, body, actor_id):
    """Reemplaza los límites de un plan sin suscripciones. ``{"entitlements": {"feature": limite|null}}``."""
    if not isinstance(body, dict) or set(body) != {"entitlements"} or not isinstance(body["entitlements"], dict):
        raise PlanAdminError("invalid_fields")
    try:
        plan = get_plan(plan_id, lock=True)
        if plan.code in RESERVED_CODES:
            raise PlanAdminError("free_tier_locked", 409)
        if _subscription_count(plan.id) > 0:
            raise PlanAdminError("plan_in_use", 409)
        catalog = {c: kind for c, kind, _ in FEATURES[plan.product_code]} if plan.product_code in FEATURES else {}
        values = {}
        for feature, limit in body["entitlements"].items():
            kind = catalog.get(feature)
            if kind is None:
                raise PlanAdminError("unknown_feature", field=feature)
            if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int)):
                raise PlanAdminError("invalid_limit", field=feature)
            if kind == "switch" and limit not in (0, 1):
                raise PlanAdminError("invalid_limit", field=feature)
            if kind == "counted" and limit is not None and not 0 <= limit <= MAX_LIMIT:
                raise PlanAdminError("invalid_limit", field=feature)
            values[feature] = limit
        missing = sorted(set(catalog) - set(values))
        if missing:
            raise PlanAdminError("missing_feature", field=missing[0])
        if plan.active and plan.product_code == "agenda" and values.get("agenda.access") == 0:
            raise PlanAdminError("plan_without_access", 409)
        existing = {e.feature_code: e for e in db.session.scalars(select(BillingPlanEntitlement).where(
            BillingPlanEntitlement.plan_id == plan.id))}
        changed = []
        for feature, limit in values.items():
            row = existing.pop(feature, None)
            if row is None:
                db.session.add(BillingPlanEntitlement(plan_id=plan.id, feature_code=feature, limit_value=limit))
                changed.append(feature)
            elif row.limit_value != limit:
                row.limit_value = limit
                changed.append(feature)
        for row in existing.values():  # derechos fuera del catálogo (heredados): se quitan
            db.session.delete(row)
            changed.append(row.feature_code)
        if changed:
            record_audit(actor_id, "billing.plan_entitlements_set", target_type="billing_plan", target_id=plan.id,
                         details={"entitlements": values})
        db.session.commit()
        return plan, sorted(changed)
    except Exception:
        db.session.rollback()
        raise


def _amount(raw):
    if not isinstance(raw, str) or not AMOUNT_RE.match(raw.strip()):
        return None
    try:
        amount = Decimal(raw.strip())
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount <= 0 or amount > MAX_AMOUNT:
        return None
    return amount.quantize(Decimal("0.01"))


def add_first_price(plan_id, body, actor_id):
    """Primer precio de un plan para una moneda y periodicidad. Los cambios posteriores van por ``reprice``."""
    if not isinstance(body, dict) or set(body) != {"currency", "billing_interval", "amount"}:
        raise PlanAdminError("invalid_fields")
    currency, interval = body["currency"], body["billing_interval"]
    if currency not in CURRENCIES:
        raise PlanAdminError("invalid_currency", field="currency")
    if interval not in INTERVALS:
        raise PlanAdminError("invalid_interval", field="billing_interval")
    amount = _amount(body["amount"])
    if amount is None:
        raise PlanAdminError("invalid_amount", field="amount")
    try:
        plan = get_plan(plan_id, lock=True)
        if plan.code in RESERVED_CODES:
            raise PlanAdminError("free_tier_locked", 409)
        exists = db.session.scalar(select(BillingPlanPrice.id).where(
            BillingPlanPrice.plan_id == plan.id, BillingPlanPrice.currency == currency,
            BillingPlanPrice.billing_interval == interval).limit(1))
        if exists is not None:
            raise PlanAdminError("price_exists_use_reprice", 409)
        price = BillingPlanPrice(plan_id=plan.id, currency=currency, billing_interval=interval, amount=amount,
                                 version=1, active=True)
        db.session.add(price)
        db.session.flush()
        db.session.add(BillingPriceAudit(plan_id=plan.id, plan_price_id=price.id, previous_price_id=None,
                                         action="activate", old_amount=None, new_amount=amount, actor_id=actor_id))
        record_audit(actor_id, "billing.plan_price_created", target_type="billing_plan", target_id=plan.id,
                     details={"plan_price_id": price.id, "currency": currency, "billing_interval": interval,
                              "amount": str(amount)})
        db.session.commit()
        return price
    except IntegrityError:
        db.session.rollback()
        raise PlanAdminError("price_exists_use_reprice", 409)
    except Exception:
        db.session.rollback()
        raise
