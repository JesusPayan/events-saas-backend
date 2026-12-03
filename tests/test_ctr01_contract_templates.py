"""CTR-01: plantillas de cláusulas de contrato."""
from datetime import datetime

from app.extensions import db
from app.models.contract_document import ContractDocument
from app.models.contract_signature_request import ContractSignatureRequest
from tests.test_identity import client  # noqa: F401
from tests.test_quote_portal import sent_quote
from tests.test_roles_catalog import audit_actions, owner

API = "/api/v1"
BODY = ("Contrato {{contrato.numero}} entre {{empresa.nombre}} y {{cliente.nombre}} para «{{evento.nombre}}» "
        "el {{evento.fecha}}. Total: {{contrato.total}}.\n{{cotizacion.condiciones}}\nPagos:\n{{calendario_pagos}}")


def accepted_quote(client, h):
    qid = sent_quote(client, h)
    r = client.patch(f"{API}/quotes/{qid}/status", headers=h, json={"status": "accepted"})
    assert r.status_code == 200, r.json
    return qid


def new_template(client, h, **extra):
    r = client.post(f"{API}/contract-templates", headers=h, json={"name": "Estándar", "body": BODY, **extra})
    assert r.status_code == 201, r.json
    return r.json


def test_template_crud_and_validation(client):
    tenant_id, h = owner(client, "ctr1@example.test", "ctr1")
    listing = client.get(f"{API}/contract-templates", headers=h).json
    assert listing["items"] == [] and any(v["key"] == "cliente.nombre" for v in listing["variables"])
    bad = client.post(f"{API}/contract-templates", headers=h, json={"name": "X", "body": "Hola {{cliente.rfc}}"})
    assert bad.status_code == 422 and bad.json == {"error": "unknown_variables", "variables": ["cliente.rfc"]}
    assert client.post(f"{API}/contract-templates", headers=h, json={"name": "X"}).status_code == 422
    assert client.post(f"{API}/contract-templates", headers=h,
                       json={"name": "X", "body": "b", "tenant_id": 1}).status_code == 422

    first = new_template(client, h, is_default=True)
    second = client.post(f"{API}/contract-templates", headers=h,
                         json={"name": "Boda", "body": "Para {{cliente.nombre}}", "is_default": True}).json
    assert client.post(f"{API}/contract-templates", headers=h,
                       json={"name": "Boda", "body": "x"}).json["error"] == "duplicate_name"
    items = {t["name"]: t for t in client.get(f"{API}/contract-templates", headers=h).json["items"]}
    assert items["Boda"]["is_default"] is True and items["Estándar"]["is_default"] is False  # solo una predeterminada

    upd = client.patch(f"{API}/contract-templates/{first['id']}", headers=h, json={"description": "General"})
    assert upd.status_code == 200 and upd.json["description"] == "General"
    archived = client.delete(f"{API}/contract-templates/{second['id']}", headers=h)
    assert archived.json["active"] is False and archived.json["is_default"] is False
    assert [t["name"] for t in client.get(f"{API}/contract-templates", headers=h).json["items"]] == ["Estándar"]
    actions = audit_actions(client, tenant_id)
    assert {"contract_template.created", "contract_template.updated", "contract_template.archived"} <= set(actions)


def test_contract_created_with_template_renders_variables(client):
    tenant_id, h = owner(client, "ctr2@example.test", "ctr2")
    template = new_template(client, h)
    qid = accepted_quote(client, h)
    r = client.post(f"{API}/contracts", headers=h, json={"quote_id": qid, "template_id": template["id"]})
    assert r.status_code == 201, r.json
    terms = r.json["terms_conditions"]
    assert r.json["contract_number"] in terms and "Empresa ctr2" in terms and "Ana López" in terms
    assert "Boda Martínez" in terms and "de diciembre de 2026" in terms and "$35,000.00 MXN" in terms
    assert "Sin calendario de pagos definido." in terms and "{{" not in terms

    # Sin plantillas se conserva el comportamiento anterior (términos de la cotización).
    _, h2 = owner(client, "ctr2b@example.test", "ctr2b")
    qid2 = accepted_quote(client, h2)
    plain = client.post(f"{API}/contracts", headers=h2, json={"quote_id": qid2})
    assert plain.status_code == 201 and plain.json["terms_conditions"] is None
    # Plantilla de otra empresa: no existe para esta.
    qid3 = accepted_quote(client, h2)
    other = client.post(f"{API}/contracts", headers=h2, json={"quote_id": qid3, "template_id": template["id"]})
    assert other.status_code == 404 and other.json["error"] == "contract_template_not_found"
    assert client.post(f"{API}/contracts", headers=h2, json={"quote_id": qid3, "foo": 1}).status_code == 400


def test_default_template_applies_automatically(client):
    _, h = owner(client, "ctr3@example.test", "ctr3")
    new_template(client, h, is_default=True)
    qid = accepted_quote(client, h)
    r = client.post(f"{API}/contracts", headers=h, json={"quote_id": qid})
    assert r.status_code == 201 and r.json["terms_conditions"].startswith("Contrato ")


def test_apply_and_preview_on_draft_contract(client):
    tenant_id, h = owner(client, "ctr4@example.test", "ctr4")
    qid = accepted_quote(client, h)
    contract = client.post(f"{API}/contracts", headers=h, json={"quote_id": qid}).json
    template = new_template(client, h)
    # Con calendario de pagos, la variable lo incluye.
    client.put(f"{API}/contracts/{contract['id']}/payment-schedule", headers=h, json={"installments": [
        {"label": "Anticipo", "due_date": "2026-12-20", "amount": "10000"}]})
    pv = client.get(f"{API}/contract-templates/{template['id']}/preview?contract_id={contract['id']}", headers=h)
    assert pv.status_code == 200 and "- Anticipo: $10,000.00 MXN, a más tardar el 20 de diciembre de 2026" \
        in pv.json["terms_conditions"]

    url = f"{API}/contracts/{contract['id']}/terms"
    r = client.put(url, headers=h, json={"template_id": template["id"]})
    assert r.status_code == 200 and r.json["requires_new_document"] is False and "Anticipo" in r.json["terms_conditions"]
    manual = client.put(url, headers=h, json={"terms_conditions": "  Texto acordado.  "})
    assert manual.json["terms_conditions"] == "Texto acordado."
    assert client.put(url, headers=h, json={"template_id": template["id"], "terms_conditions": "x"}).status_code == 422
    assert client.get(f"{API}/contracts/{contract['id']}", headers=h).json["terms_conditions"] == "Texto acordado."
    assert "contract.terms_updated" in audit_actions(client, tenant_id)

    # Con un documento final se avisa que hay que generar una nueva versión.
    user_id = client.get(f"{API}/auth/me", headers={"Authorization": h["Authorization"]}).json["id"]
    with client.application.app_context():
        db.session.add(ContractDocument(id=900001, tenant_id=tenant_id, contract_id=contract["id"], version=1,
                                        storage_key="k", sha256="a" * 64, byte_size=10, is_final=True,
                                        created_by=user_id))
        db.session.commit()
    again = client.put(url, headers=h, json={"terms_conditions": "Texto acordado v2."})
    assert again.status_code == 200 and again.json["requires_new_document"] is True

    # Con una invitación de firma ya no se pueden cambiar los términos.
    with client.application.app_context():
        db.session.add(ContractSignatureRequest(
            id=900001, tenant_id=tenant_id, contract_id=contract["id"], document_id=900001, signer_role="client",
            signer_name="Ana", signer_email="a@x.test", token_hash="h" * 64, status="revoked",
            expires_at=datetime(2030, 1, 1), created_by=user_id))
        db.session.commit()
    r = client.put(url, headers=h, json={"terms_conditions": "Otro"})
    assert r.status_code == 409 and r.json["error"] == "contract_has_signature_requests"


def test_tenant_isolation(client):
    _, h_a = owner(client, "ctr5a@example.test", "ctr5a")
    template = new_template(client, h_a)
    qid = accepted_quote(client, h_a)
    contract = client.post(f"{API}/contracts", headers=h_a, json={"quote_id": qid}).json
    _, h_b = owner(client, "ctr5b@example.test", "ctr5b")
    assert client.get(f"{API}/contract-templates/{template['id']}", headers=h_b).status_code == 404
    assert client.patch(f"{API}/contract-templates/{template['id']}", headers=h_b,
                        json={"name": "x"}).status_code == 404
    assert client.put(f"{API}/contracts/{contract['id']}/terms", headers=h_b,
                      json={"terms_conditions": "x"}).status_code == 404
    assert client.get(f"{API}/contract-templates/{template['id']}/preview?contract_id={contract['id']}",
                      headers=h_b).status_code == 404
