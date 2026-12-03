"""PAY-02: calendario de pagos de contratos."""
from datetime import timedelta

from app.extensions import db
from app.models.contract import Contract
from app.services.payment_schedule_service import tenant_today
from tests.test_fin01_finance import company, make_contract, pay
from tests.test_identity import client  # noqa: F401
from tests.test_roles_catalog import audit_actions

API = "/api/v1"


def setup(client, slug, total="10000.00"):
    tenant_id, h, user_id, client_id, event_id = company(client, f"{slug}@example.test", slug)
    contract_id = make_contract(client, tenant_id, user_id, client_id, event_id, total=total, number=f"C-{slug}")
    with client.application.app_context():
        today = tenant_today(tenant_id)
    return tenant_id, h, user_id, contract_id, today


def day(today, offset):
    return (today + timedelta(days=offset)).isoformat()


def save(client, h, contract_id, items):
    return client.put(f"{API}/contracts/{contract_id}/payment-schedule", headers=h, json={"installments": items})


def test_schedule_statuses_follow_confirmed_payments(client):
    tenant_id, h, user_id, contract_id, today = setup(client, "sch1")
    r = save(client, h, contract_id, [
        {"label": "Anticipo", "due_date": day(today, -5), "amount": "3000"},
        {"label": "Segundo pago", "due_date": day(today, 3), "amount": "3000", "notes": "Antes del montaje"},
        {"due_date": day(today, 30), "amount": "2000"},
    ])
    assert r.status_code == 200, r.json
    items = r.json["items"]
    assert [i["status"] for i in items] == ["overdue", "due_soon", "upcoming"]
    assert items[2]["label"] == "Pago 3" and items[1]["notes"] == "Antes del montaje"
    summary = r.json["summary"]
    assert summary["scheduled_total"] == "8000.00" and summary["unscheduled"] == "2000.00"
    assert summary["overdue_amount"] == "3000.00" and summary["next_due"]["label"] == "Anticipo"
    assert "contract.payment_schedule_updated" in audit_actions(client, tenant_id)

    # 4,000 confirmados: cubre el anticipo y 1,000 del segundo plazo. Los pendientes no cuentan.
    pay(client, tenant_id, contract_id, user_id, "4000.00")
    pay(client, tenant_id, contract_id, user_id, "500.00", confirm=False)
    g = client.get(f"{API}/contracts/{contract_id}/payment-schedule", headers=h).json
    assert [i["status"] for i in g["items"]] == ["paid", "due_soon", "upcoming"]
    assert g["items"][1]["paid_amount"] == "1000.00" and g["items"][1]["pending_amount"] == "2000.00"
    assert g["summary"]["overdue_amount"] == "0.00" and g["summary"]["next_due"]["label"] == "Segundo pago"
    assert g["summary"]["balance"] == "6000.00"

    # Vaciar el calendario.
    cleared = save(client, h, contract_id, [])
    assert cleared.status_code == 200 and cleared.json["items"] == []


def test_schedule_validation(client):
    _, h, _, contract_id, today = setup(client, "sch2", total="5000.00")
    ok = {"label": "A", "due_date": day(today, 1), "amount": "1000"}
    assert save(client, h, contract_id, [{**ok, "amount": "6000"}]).json["error"] == "schedule_exceeds_total"
    assert save(client, h, contract_id, [{**ok, "due_date": day(today, 5)}, ok]).json["error"] == "due_dates_out_of_order"
    assert save(client, h, contract_id, [{**ok, "due_date": "2026-02-30"}]).json["error"] == "invalid_due_date"
    assert save(client, h, contract_id, [{**ok, "amount": "0"}]).json["error"] == "invalid_amount"
    assert save(client, h, contract_id, [{**ok, "tenant_id": 1}]).json["error"] == "invalid_installment"
    assert save(client, h, contract_id, [{**ok, "label": "x" * 121}]).json["error"] == "invalid_label"
    assert save(client, h, contract_id, [ok] * 25).json["error"] == "too_many_installments"
    bad = client.put(f"{API}/contracts/{contract_id}/payment-schedule", headers=h, json={"items": []})
    assert bad.status_code == 422


def test_closed_contracts_are_read_only(client):
    tenant_id, h, _, contract_id, today = setup(client, "sch3")
    assert save(client, h, contract_id, [{"label": "A", "due_date": day(today, 1), "amount": "100"}]).status_code == 200
    with client.application.app_context():
        db.session.get(Contract, contract_id).status = "completed"
        db.session.commit()
    r = save(client, h, contract_id, [])
    assert r.status_code == 409 and r.json["error"] == "contract_not_editable"
    g = client.get(f"{API}/contracts/{contract_id}/payment-schedule", headers=h).json
    assert g["editable"] is False and len(g["items"]) == 1


def test_upcoming_installments_across_contracts(client):
    tenant_id, h, user_id, contract_id, today = setup(client, "sch4")
    save(client, h, contract_id, [
        {"label": "Vencido", "due_date": day(today, -2), "amount": "1000"},
        {"label": "Pronto", "due_date": day(today, 4), "amount": "1000"},
        {"label": "Lejano", "due_date": day(today, 60), "amount": "1000"},
    ])
    with client.application.app_context():
        contract = db.session.get(Contract, contract_id)
        other = make_contract(client, tenant_id, user_id, contract.client_id, contract.event_id, total="2000.00",
                              number="C-sch4-b")
    save(client, h, other, [{"label": "Pagado", "due_date": day(today, 1), "amount": "2000"}])
    pay(client, tenant_id, other, user_id, "2000.00")

    r = client.get(f"{API}/payments/installments/upcoming?days=14", headers=h)
    assert r.status_code == 200, r.json
    labels = [(i["label"], i["status"], i["contract_number"]) for i in r.json["items"]]
    assert labels == [("Vencido", "overdue", "C-sch4"), ("Pronto", "due_soon", "C-sch4")]
    assert client.get(f"{API}/payments/installments/upcoming?days=0", headers=h).status_code == 422
    assert client.get(f"{API}/payments/installments/upcoming?days=abc", headers=h).status_code == 422


def test_tenant_isolation(client):
    _, h_a, _, contract_a, today = setup(client, "sch5a")
    _, h_b, _, _, _ = setup(client, "sch5b")
    assert client.get(f"{API}/contracts/{contract_a}/payment-schedule", headers=h_b).status_code == 404
    assert save(client, h_b, contract_a, []).status_code == 404
    save(client, h_a, contract_a, [{"label": "A", "due_date": day(today, 1), "amount": "100"}])
    assert client.get(f"{API}/payments/installments/upcoming", headers=h_b).json["items"] == []
