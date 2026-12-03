"""PAY-03: recordatorios internos de plazos de pago (por vencer y vencidos)."""
from sqlalchemy import select

from app.extensions import db
from app.models import Tenant
from app.models.payment_schedule import ContractPaymentInstallment
from app.models.website import TenantNotification
from app.services.payment_schedule_service import queue_payment_reminders
from tests.test_identity import client  # noqa: F401
from tests.test_fin01_finance import pay
from tests.test_pay02_payment_schedule import day, save, setup


def notes(client, tenant_id):
    with client.application.app_context():
        rows = db.session.scalars(select(TenantNotification).where(TenantNotification.tenant_id == tenant_id)
                                  .order_by(TenantNotification.id)).all()
        return [(n.kind, n.title, n.body, n.link) for n in rows]


def run(client):
    with client.application.app_context():
        return queue_payment_reminders()


def test_due_and_overdue_reminders_are_idempotent(client):
    tenant_id, h, user_id, contract_id, today = setup(client, "rem1")
    save(client, h, contract_id, [
        {"label": "Pagado", "due_date": day(today, -10), "amount": "1000"},
        {"label": "Anticipo", "due_date": day(today, -1), "amount": "2000"},
        {"label": "Segundo", "due_date": day(today, 2), "amount": "3000"},
        {"label": "Lejano", "due_date": day(today, 20), "amount": "1000"},
    ])
    pay(client, tenant_id, contract_id, user_id, "1000.00")  # cubre el primer plazo

    assert run(client) == 2
    got = notes(client, tenant_id)
    assert [n[0] for n in got] == ["payment.installment_overdue", "payment.installment_due"]
    assert "Anticipo" in got[0][1] and "(1 día)" in got[0][2] and "$2,000.00 MXN" in got[0][2]
    assert "Segundo" in got[1][1] and got[1][3] == f"/contracts/{contract_id}/payments"
    # Repetir la tarea no duplica avisos.
    assert run(client) == 0


def test_overdue_repeats_weekly_and_rescheduling_notifies_again(client):
    tenant_id, h, _, contract_id, today = setup(client, "rem2")
    save(client, h, contract_id, [{"label": "Anticipo", "due_date": day(today, -1), "amount": "500"}])
    assert run(client) == 1
    # Una semana después sigue vencido: nuevo aviso.
    with client.application.app_context():
        inst = db.session.scalar(select(ContractPaymentInstallment).where(
            ContractPaymentInstallment.contract_id == contract_id))
        inst.due_date = today.fromordinal(today.toordinal() - 8)
        db.session.commit()
    assert run(client) == 1
    # Reprogramado a pasado mañana: aviso «por vencer».
    save(client, h, contract_id, [{"label": "Anticipo", "due_date": day(today, 2), "amount": "500"}])
    assert run(client) == 1
    assert notes(client, tenant_id)[-1][0] == "payment.installment_due"


def test_paid_closed_or_inactive_are_skipped(client):
    tenant_id, h, user_id, contract_id, today = setup(client, "rem3")
    save(client, h, contract_id, [{"label": "A", "due_date": day(today, -1), "amount": "500"}])
    pay(client, tenant_id, contract_id, user_id, "500.00")
    assert run(client) == 0
    other_tenant, h2, _, other_contract, _ = setup(client, "rem3b")
    save(client, h2, other_contract, [{"label": "B", "due_date": day(today, 1), "amount": "500"}])
    with client.application.app_context():
        db.session.get(Tenant, other_tenant).status = "suspended"
        db.session.commit()
    assert run(client) == 0
    assert notes(client, other_tenant) == []


def test_cli_command(client):
    tenant_id, h, _, contract_id, today = setup(client, "rem4")
    save(client, h, contract_id, [{"label": "A", "due_date": day(today, 0), "amount": "500"}])
    result = client.application.test_cli_runner().invoke(args=["payments", "reminders"])
    assert result.exit_code == 0 and "Recordatorios de pago creados: 1" in result.output
    assert "Vence hoy" in notes(client, tenant_id)[0][2]
