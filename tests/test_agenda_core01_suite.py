"""AGENDA-CORE-01: EasiAcc Suite — apps, suscripciones por producto, acceso, terminología y permisos.

SQLite en memoria (fixtures existentes); nunca escribe en MySQL.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models.billing import BillingPlan, BillingPlanEntitlement, BillingPlanPrice, TenantSubscription
from app.models.identity import Permission, Role, RolePermission
from app.models.modules import FeatureFlag
from app.models.platform import AuditEvent
from app.models.suite import TenantTerminology
from app.services.billing.entitlements_service import entitlement
from app.services.billing.subscription_service import get_tenant_subscription
from app.suite_registry import (
    AGENDA_PERMISSIONS, APPS_BY_CODE, COMING_SOON, PREVIEW, product_for_feature,
)
from tests.test_billing_api import tenants  # noqa: F401  (fixture)
from tests.test_identity import client  # noqa: F401  (fixture)


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def plan(code, product="events", features=(("clients", 1),), amount="299.00"):
    p = BillingPlan(code=code, name=code, product_code=product)
    db.session.add(p)
    db.session.flush()
    price = BillingPlanPrice(plan_id=p.id, currency="MXN", billing_interval="month", amount=Decimal(amount))
    db.session.add(price)
    db.session.flush()
    for feature, limit in features:
        db.session.add(BillingPlanEntitlement(plan_id=p.id, feature_code=feature, limit_value=limit))
    db.session.commit()
    return p, price


def subscribe(tenant_id, price, product="events", status="active"):
    now = _now()
    sub = TenantSubscription(tenant_id=tenant_id, plan_price_id=price.id, product_code=product, status=status,
                             current_period_start=now - timedelta(days=1), current_period_end=now + timedelta(days=20),
                             trial_ends_at=now + timedelta(days=10) if status == "trialing" else None)
    db.session.add(sub)
    db.session.commit()
    return sub


def set_flag(enabled=True):
    flag = db.session.get(FeatureFlag, "suite.agenda")
    if flag is None:
        db.session.add(FeatureFlag(code="suite.agenda", enabled=enabled))
    else:
        flag.enabled = enabled
    db.session.commit()


def agenda_ready(tenant_id):
    """Bandera encendida + suscripción vigente de Agenda con el derecho de acceso."""
    set_flag(True)
    _, price = plan(f"agenda-{tenant_id}", "agenda", features=(("agenda.access", None),))
    return subscribe(tenant_id, price, "agenda", status="trialing")


def apps_by_code(c, headers):
    r = c.get("/api/v1/suite/apps", headers=headers)
    assert r.status_code == 200, r.get_json()
    return {a["code"]: a for a in r.json["items"]}


# ------------------------------------------------------------------------------------------------ registro


def test_registry_rules():
    assert APPS_BY_CODE["events"].status == "available"
    assert APPS_BY_CODE["agenda"].status == PREVIEW
    assert APPS_BY_CODE["agenda"].feature_flag == "suite.agenda"
    assert all(a.status == COMING_SOON for code, a in APPS_BY_CODE.items() if code not in ("events", "agenda"))
    assert product_for_feature("agenda.access") == "agenda"
    assert product_for_feature("clients") == "events"
    assert product_for_feature("agendax") == "events"
    assert product_for_feature(None) == "events"
    assert all(code.startswith("agenda.") for code in AGENDA_PERMISSIONS)


def test_defaults_keep_existing_rows_as_events(tenants):
    with tenants["client"].application.app_context():
        p = BillingPlan(code="legacy", name="legacy")
        db.session.add(p)
        db.session.flush()
        price = BillingPlanPrice(plan_id=p.id, currency="MXN", billing_interval="month", amount=Decimal("1"))
        db.session.add(price)
        db.session.flush()
        sub = TenantSubscription(tenant_id=tenants["a"], plan_price_id=price.id, status="active")
        db.session.add(sub)
        db.session.commit()
        assert p.product_code == "events" and sub.product_code == "events"


# ------------------------------------------------------------------------------------------------ catálogo


def test_apps_without_flag_hide_agenda_and_keep_events_open(tenants):
    apps = apps_by_code(tenants["client"], tenants["ha"])
    assert "agenda" not in apps
    assert apps["events"]["access"] == {"allowed": True, "reason": "allowed"}
    assert apps["events"]["route"] == "/dashboard"
    assert apps["events"]["purchasable"] is True
    for code in ("pos", "vet", "crm", "marketing"):
        assert apps[code]["status"] == "coming_soon"
        assert apps[code]["access"]["allowed"] is False
        assert apps[code]["route"] is None
        assert apps[code]["purchasable"] is False


def test_agenda_visible_with_flag_but_denied_without_subscription(tenants):
    with tenants["client"].application.app_context():
        set_flag(True)
    apps = apps_by_code(tenants["client"], tenants["ha"])
    assert apps["agenda"]["status"] == "preview"
    assert apps["agenda"]["access"] == {"allowed": False, "reason": "not_subscribed"}
    assert apps["agenda"]["route"] is None
    assert apps["agenda"]["purchasable"] is False


def test_agenda_access_with_subscription_is_tenant_scoped(tenants):
    with tenants["client"].application.app_context():
        agenda_ready(tenants["a"])
    a = apps_by_code(tenants["client"], tenants["ha"])
    b = apps_by_code(tenants["client"], tenants["hb"])
    assert a["agenda"]["access"]["allowed"] is True
    assert a["agenda"]["route"] == "/agenda"
    assert a["agenda"]["subscription"]["status"] == "trialing"
    assert b["agenda"]["access"]["allowed"] is False
    assert b["agenda"]["subscription"] is None


def test_flag_off_closes_agenda_even_with_subscription(tenants):
    c = tenants["client"]
    with c.application.app_context():
        agenda_ready(tenants["a"])
        set_flag(False)
    r = c.get("/api/v1/suite/apps/agenda/access", headers=tenants["ha"])
    assert r.status_code == 200
    assert r.json == {"app": "agenda", "allowed": False, "reason": "app_unavailable"}


def test_access_endpoint_unknown_and_coming_soon(tenants):
    c = tenants["client"]
    assert c.get("/api/v1/suite/apps/nope/access", headers=tenants["ha"]).status_code == 404
    r = c.get("/api/v1/suite/apps/pos/access", headers=tenants["ha"])
    assert r.json["allowed"] is False and r.json["reason"] == "app_coming_soon"


def test_suite_requires_auth_and_tenant(tenants):
    c = tenants["client"]
    assert c.get("/api/v1/suite/apps").status_code == 401
    other = dict(tenants["ha"], **{"X-Tenant-ID": str(tenants["b"])})
    assert c.get("/api/v1/suite/apps", headers=other).status_code == 403


# ------------------------------------------------------------------------------------------------ productos


def test_agenda_subscription_does_not_replace_events_subscription(tenants):
    with tenants["client"].application.app_context():
        _, events_price = plan("events-basic", features=(("clients", 1),))
        subscribe(tenants["a"], events_price)
        agenda_ready(tenants["a"])  # más reciente
        assert get_tenant_subscription(tenants["a"])["subscription"]["plan_code"] == "events-basic"
        assert get_tenant_subscription(tenants["a"], "agenda")["subscription"]["plan_code"].startswith("agenda-")
        assert entitlement(tenants["a"], "clients")["limit"] == 1
        assert entitlement(tenants["a"], "agenda.access")["allowed"] is True
    r = tenants["client"].get("/api/v1/billing/subscription", headers=tenants["ha"])
    assert r.json["subscription"]["plan_code"] == "events-basic"


def test_products_never_grant_each_other(tenants):
    with tenants["client"].application.app_context():
        _, events_price = plan("events-only", features=(("clients", None), ("agenda.access", None)))
        subscribe(tenants["a"], events_price)
        # Un derecho «agenda.*» se evalúa contra la suscripción de Agenda, aunque el plan de Events lo liste.
        assert entitlement(tenants["a"], "agenda.access")["reason"] == "not_subscribed"
        agenda_ready(tenants["b"])
        assert entitlement(tenants["b"], "clients")["reason"] == "not_subscribed"


def test_events_plan_catalog_excludes_agenda_plans(tenants):
    with tenants["client"].application.app_context():
        plan("events-cat")
        plan("agenda-cat", "agenda", features=(("agenda.access", None),))
    r = tenants["client"].get("/api/v1/billing/plans", headers=tenants["ha"])
    codes = {p["code"] for p in r.json["items"]}
    assert "events-cat" in codes and "agenda-cat" not in codes
    assert all(p["product_code"] == "events" for p in r.json["items"])


def test_manual_assignment_is_per_product(tenants):
    from app.services.billing.subscription_admin_service import (
        SubscriptionError, assign_subscription, change_plan,
    )
    with tenants["client"].application.app_context():
        _, events_price = plan("events-manual")
        _, agenda_price = plan("agenda-manual", "agenda", features=(("agenda.access", None),))
        _, agenda_price_2 = plan("agenda-manual-2", "agenda", features=(("agenda.access", None),))
        events_sub = assign_subscription(tenants["a"], events_price.id, None, trial_days=10)
        agenda_sub = assign_subscription(tenants["a"], agenda_price.id, None, trial_days=10)
        assert events_sub.product_code == "events" and agenda_sub.product_code == "agenda"
        with pytest.raises(SubscriptionError) as exc:
            assign_subscription(tenants["a"], agenda_price_2.id, None, trial_days=10)
        assert exc.value.code == "subscription_already_exists"
        with pytest.raises(SubscriptionError) as exc:
            change_plan(tenants["a"], events_sub.id, agenda_price.id, None)
        assert exc.value.code == "product_mismatch"
        changed = change_plan(tenants["a"], agenda_sub.id, agenda_price_2.id, None)
        assert changed.product_code == "agenda"


def test_self_service_checkout_never_sells_agenda(tenants):
    from app.services.billing.mercadopago_service import BillingMPError, create_checkout
    with tenants["client"].application.app_context():
        _, agenda_price = plan("agenda-checkout", "agenda", features=(("agenda.access", None),))
        with pytest.raises(BillingMPError) as exc:
            create_checkout(tenants["a"], agenda_price.id, "owner@example.test")
        assert exc.value.code == "product_not_purchasable"


def test_platform_org_list_reports_events_subscription(tenants):
    from app.services.platform_service import _subscription_status
    with tenants["client"].application.app_context():
        _, events_price = plan("events-org")
        subscribe(tenants["a"], events_price, status="active")
        agenda_ready(tenants["a"])
        assert _subscription_status([tenants["a"]])[tenants["a"]] == "active"


# ------------------------------------------------------------------------------------------------ terminología


def test_terminology_requires_agenda_access(tenants):
    c = tenants["client"]
    r = c.get("/api/v1/suite/terminology/agenda", headers=tenants["ha"])
    assert r.status_code == 403
    assert r.json["error"] == "app_access_denied"
    r = c.put("/api/v1/suite/terminology/agenda", json={"preset": "barbershop"}, headers=tenants["ha"])
    assert r.status_code == 403


def test_terminology_defaults_update_preset_and_reset(tenants):
    c = tenants["client"]
    with c.application.app_context():
        agenda_ready(tenants["a"])
        agenda_ready(tenants["b"])
    r = c.get("/api/v1/suite/terminology/agenda", headers=tenants["ha"])
    assert r.status_code == 200
    assert r.json["terms"]["professional"]["singular"] == "Profesional"
    assert "barbershop" in r.json["presets"]

    r = c.put("/api/v1/suite/terminology/agenda", json={"preset": "barbershop"}, headers=tenants["ha"])
    assert r.status_code == 200
    assert r.json["terms"]["professional"] == {
        "singular": "Barbero", "plural": "Barberos", "default_singular": "Profesional",
        "default_plural": "Profesionales", "customized": True}

    r = c.put("/api/v1/suite/terminology/agenda",
              json={"terms": {"appointment": {"singular": "  Reservación ", "plural": "Reservaciones"}}},
              headers=tenants["ha"])
    assert r.json["terms"]["appointment"]["singular"] == "Reservación"

    # Aislamiento: la otra empresa conserva los valores por defecto.
    rb = c.get("/api/v1/suite/terminology/agenda", headers=tenants["hb"])
    assert rb.json["terms"]["professional"]["singular"] == "Profesional"

    # null restablece; volver al valor por defecto no deja fila.
    r = c.put("/api/v1/suite/terminology/agenda", json={"terms": {"professional": None}}, headers=tenants["ha"])
    assert r.json["terms"]["professional"]["customized"] is False
    with c.application.app_context():
        rows = db.session.scalars(select(TenantTerminology).where(TenantTerminology.tenant_id == tenants["a"])).all()
        assert {row.term_key for row in rows} == {"appointment"}
        actions = db.session.scalars(select(AuditEvent.action).where(AuditEvent.tenant_id == tenants["a"])).all()
        assert actions.count("suite.terminology.updated") == 3


@pytest.mark.parametrize("payload, error", [
    ({}, "invalid_fields"),
    ({"other": 1}, "invalid_fields"),
    ({"preset": "unknown"}, "invalid_preset"),
    ({"terms": {"unknown": {"singular": "A", "plural": "B"}}}, "unknown_term"),
    ({"terms": {"professional": {"singular": "<b>x</b>", "plural": "y"}}}, "invalid_term"),
    ({"terms": {"professional": {"singular": "{{ x }}", "plural": "y"}}}, "invalid_term"),
    ({"terms": {"professional": {"singular": "A" * 41, "plural": "y"}}}, "invalid_term"),
    ({"terms": {"professional": {"singular": "Barbero"}}}, "invalid_term"),
    ({"terms": {"professional": "Barbero"}}, "invalid_term"),
])
def test_terminology_validation(tenants, payload, error):
    c = tenants["client"]
    with c.application.app_context():
        agenda_ready(tenants["a"])
    r = c.put("/api/v1/suite/terminology/agenda", json=payload, headers=tenants["ha"])
    assert r.status_code == 422
    assert r.json["error"] == error


def test_terminology_needs_settings_permission(tenants):
    c = tenants["client"]
    with c.application.app_context():
        agenda_ready(tenants["a"])
        role = db.session.scalar(select(Role).where(Role.tenant_id == tenants["a"], Role.name == "owner"))
        perm = db.session.scalar(select(Permission).where(Permission.code == "agenda.settings.manage"))
        db.session.delete(db.session.get(RolePermission, (role.id, perm.id)))
        db.session.commit()
    assert c.get("/api/v1/suite/terminology/agenda", headers=tenants["ha"]).status_code == 200
    r = c.put("/api/v1/suite/terminology/agenda", json={"preset": "spa"}, headers=tenants["ha"])
    assert r.status_code == 403 and r.json["error"] == "forbidden"


# ------------------------------------------------------------------------------------------------ permisos


def test_role_templates_and_sync_existing_roles(tenants):
    from app.services.members_service import OWNER_PERMISSIONS, ROLE_TEMPLATES, sync_existing_roles
    assert set(AGENDA_PERMISSIONS) <= set(OWNER_PERMISSIONS)
    assert set(AGENDA_PERMISSIONS) <= set(ROLE_TEMPLATES["admin"])
    assert "agenda.settings.manage" not in ROLE_TEMPLATES["staff"]
    assert "agenda.payments.refund" not in ROLE_TEMPLATES["staff"]
    assert set(ROLE_TEMPLATES["viewer"]) & set(AGENDA_PERMISSIONS) == {"agenda.read"}
    assert not set(ROLE_TEMPLATES["provider"]) & set(AGENDA_PERMISSIONS)

    with tenants["client"].application.app_context():
        # Simula un propietario creado antes de AGENDA-CORE-01 (sin permisos de Agenda).
        role = db.session.scalar(select(Role).where(Role.tenant_id == tenants["b"], Role.name == "owner"))
        agenda_ids = db.session.scalars(select(Permission.id).where(Permission.code.like("agenda.%"))).all()
        for rp in db.session.scalars(select(RolePermission).where(
                RolePermission.role_id == role.id, RolePermission.permission_id.in_(agenda_ids))).all():
            db.session.delete(rp)
        db.session.commit()
        assert sync_existing_roles() >= 2
        assert sync_existing_roles() >= 2  # idempotente
        codes = set(db.session.scalars(select(Permission.code).join(
            RolePermission, RolePermission.permission_id == Permission.id).where(
            RolePermission.role_id == role.id)).all())
        assert set(AGENDA_PERMISSIONS) <= codes
