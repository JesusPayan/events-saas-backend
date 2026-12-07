"""AGENDA-QA-01: `flask e2e grant-agenda` (preparación de E2E) solo corre en la base de pruebas aislada."""
from sqlalchemy import func, select

from app.cli_e2e import E2E_PLAN_CODE, grant_agenda
from app.extensions import db
from app.models.billing import BillingPlan, TenantSubscription
from tests.test_agenda_core01_suite import apps_by_code
from tests.test_billing_api import tenants  # noqa: F401  (fixture)
from tests.test_identity import client  # noqa: F401  (fixture)


def test_cli_refuses_outside_isolated_test_database(client, monkeypatch):
    runner = client.application.test_cli_runner()
    for env in ("development", "production", ""):
        monkeypatch.setenv("FLASK_ENV", env)
        r = runner.invoke(args=["e2e", "grant-agenda", "1"])
        assert r.exit_code != 0 and "FLASK_ENV=test" in r.output
    # Con FLASK_ENV=test pero sin MySQL `crm_events_test` (aquí SQLite) también se niega.
    monkeypatch.setenv("FLASK_ENV", "test")
    r = runner.invoke(args=["e2e", "grant-agenda", "1"])
    assert r.exit_code != 0 and "MySQL" in r.output
    with client.application.app_context():
        assert db.session.scalar(select(func.count()).select_from(TenantSubscription)) == 0


def test_grant_agenda_is_idempotent_scoped_and_hidden_from_catalog(tenants):
    c = tenants["client"]
    with c.application.app_context():
        grant_agenda(tenants["a"])
        grant_agenda(tenants["a"])
        plan = db.session.scalar(select(BillingPlan).where(BillingPlan.code == E2E_PLAN_CODE))
        assert plan.active is False
        assert db.session.scalar(select(func.count()).select_from(TenantSubscription)
                                 .where(TenantSubscription.tenant_id == tenants["a"])) == 1
    assert apps_by_code(c, tenants["ha"])["agenda"]["access"]["allowed"] is True
    assert apps_by_code(c, tenants["hb"])["agenda"]["access"]["allowed"] is False
    assert E2E_PLAN_CODE not in c.get("/api/v1/billing/plans", headers=tenants["ha"]).get_data(as_text=True)
