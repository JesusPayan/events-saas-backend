"""AGENDA-QA-01: preparación de datos para las pruebas E2E de Agenda (solo base de pruebas aislada).

Activar Agenda exige una suscripción y la bandera `suite.agenda`, que solo se crean desde la plataforma. Las pruebas E2E
(Playwright) llaman a este comando para la empresa que acaban de registrar. Se niega a correr fuera de
`FLASK_ENV=test` con la base `crm_events_test`: nunca toca desarrollo ni producción.
"""
import os
from datetime import timedelta

import click
from flask.cli import AppGroup
from sqlalchemy import select, text

E2E_PLAN_CODE = "e2e-agenda"
E2E_DATABASE = "crm_events_test"


class UnsafeEnvironment(click.ClickException):
    pass


def ensure_isolated_test_database():
    from app.extensions import db
    if os.getenv("FLASK_ENV", "").lower() != "test":
        raise UnsafeEnvironment("Solo disponible con FLASK_ENV=test.")
    if db.engine.dialect.name != "mysql":
        raise UnsafeEnvironment("Solo disponible con la base MySQL de pruebas.")
    database = db.session.execute(text("SELECT DATABASE()")).scalar()
    if database != E2E_DATABASE:
        raise UnsafeEnvironment(f"Solo disponible con la base {E2E_DATABASE}.")


def grant_agenda(tenant_id):
    """Bandera encendida y suscripción de prueba (sin cobro) de Agenda para la empresa. Idempotente."""
    from app.extensions import db
    from app.models.billing import BillingPlan, BillingPlanEntitlement, BillingPlanPrice, TenantSubscription
    from app.models.modules import FeatureFlag
    from app.models.tenant import Tenant
    from app.models.billing import utc_now

    if db.session.get(Tenant, tenant_id) is None:
        raise click.ClickException(f"No existe la empresa {tenant_id}.")
    flag = db.session.get(FeatureFlag, "suite.agenda")
    if flag is None:
        db.session.add(FeatureFlag(code="suite.agenda", enabled=True))
    else:
        flag.enabled = True
    plan = db.session.scalar(select(BillingPlan).where(BillingPlan.code == E2E_PLAN_CODE))
    if plan is None:
        # Plan inactivo: no aparece en el catálogo; solo lo usan las empresas de las pruebas E2E.
        plan = BillingPlan(code=E2E_PLAN_CODE, name="E2E Agenda (pruebas)", product_code="agenda", active=False)
        db.session.add(plan)
        db.session.flush()
        db.session.add(BillingPlanPrice(plan_id=plan.id, currency="MXN", billing_interval="month", amount=0))
        db.session.add(BillingPlanEntitlement(plan_id=plan.id, feature_code="agenda.access", limit_value=None))
        db.session.flush()
    price = db.session.scalar(select(BillingPlanPrice).where(BillingPlanPrice.plan_id == plan.id))
    existing = db.session.scalar(select(TenantSubscription).where(
        TenantSubscription.tenant_id == tenant_id, TenantSubscription.product_code == "agenda"))
    if existing is None:
        now = utc_now()
        db.session.add(TenantSubscription(
            tenant_id=tenant_id, plan_price_id=price.id, product_code="agenda", status="trialing",
            current_period_start=now - timedelta(days=1), current_period_end=now + timedelta(days=30),
            trial_ends_at=now + timedelta(days=30)))
    db.session.commit()


def register_e2e_cli(app):
    group = AppGroup("e2e", help="Datos para pruebas E2E (solo FLASK_ENV=test con crm_events_test).")

    @group.command("grant-agenda")
    @click.argument("tenant_id", type=int)
    def grant_agenda_command(tenant_id):
        """Activa Agenda (bandera + suscripción de prueba sin cobro) para una empresa de la base de pruebas."""
        ensure_isolated_test_database()
        grant_agenda(tenant_id)
        click.echo(f"Agenda activa para la empresa {tenant_id}.")

    app.cli.add_command(group)
