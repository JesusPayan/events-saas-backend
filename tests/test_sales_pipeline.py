"""SALES-ADV-01: pipeline de ventas (Kanban) sobre solicitudes web y oportunidades manuales."""
from tests.test_identity import client  # noqa: F401
from tests.test_roles_catalog import new_event, owner
from tests.test_web01_website import app_client, send, setup_site  # noqa: F401

API = "/api/v1"


def col(board, stage):
    return next(c for c in board["columns"] if c["stage"] == stage)


def test_pipeline_groups_web_and_manual_opportunities_with_values(app_client):
    c = app_client
    tenant_id, h, slug, _ = setup_site(c)
    assert send(c, slug, budget="20000").status_code == 201        # solicitud web con presupuesto

    r = c.post(f"{API}/sales/opportunities", headers=h, json={
        "full_name": "Carlos Ruiz", "phone": "669 555 0000", "title": "XV años Ruiz",
        "estimated_value": "50000", "probability": 40, "source": "whatsapp", "stage": "contacted"})
    assert r.status_code == 201, r.json
    manual = r.json
    assert manual["origin"] == "manual" and manual["status"] == "contacted" and manual["probability"] == 40
    assert manual["folio"].startswith("OPP-")

    board = c.get(f"{API}/sales/pipeline", headers=h).json
    assert [x["stage"] for x in board["columns"]] == ["new", "pending_contact", "contacted", "analysis",
                                                      "quote_sent", "negotiation", "won", "lost"]
    web_card = col(board, "new")["cards"][0]
    assert web_card["origin"] == "web" and web_card["value"] == "20000.00" and web_card["value_source"] == "budget"
    assert web_card["probability"] == 10 and web_card["probability_is_default"] is True
    assert web_card["weighted_value"] == "2000.00"
    manual_card = col(board, "contacted")["cards"][0]
    assert manual_card["value_source"] == "estimated" and manual_card["weighted_value"] == "20000.00"
    assert board["totals"]["open_count"] == 2 and board["totals"]["open_value"] == "70000.00"
    assert board["totals"]["open_weighted_value"] == "22000.00" and board["totals"]["win_rate"] is None

    # Mover de etapa: perder exige motivo; ganar suma a ganadas.
    r = c.patch(f"{API}/sales/opportunities/{manual['id']}", headers=h, json={"status": "lost"})
    assert r.status_code == 422 and r.json["error"] == "lost_reason_required"
    r = c.patch(f"{API}/sales/opportunities/{manual['id']}", headers=h, json={"status": "won", "estimated_value": "48000"})
    assert r.status_code == 200 and r.json["status"] == "won" and r.json["estimated_value"] == "48000.00"
    r = c.patch(f"{API}/sales/opportunities/{web_card['id']}", headers=h,
                json={"status": "lost", "lost_reason": "Eligió otra fecha"})
    assert r.status_code == 200
    totals = c.get(f"{API}/sales/pipeline", headers=h).json["totals"]
    assert totals["won_count"] == 1 and totals["won_value"] == "48000.00" and totals["win_rate"] == 50.0
    # La bitácora de la oportunidad registra los cambios (vista de solicitudes de WEB-01).
    detail = c.get(f"{API}/website/quote-requests/{manual['id']}", headers=h)
    assert detail.status_code == 200, detail.json
    assert any(a["kind"] == "status" for a in detail.json["request"]["activities"])


def test_quote_value_is_used_and_validation(client):
    _, h = owner(client, "sp1@example.test", "salespipe1")
    cl, ev = new_event(client, h)
    q = client.post(f"{API}/quotes", headers=h, json={"client_id": cl, "event_id": ev, "items": [
        {"item_type": "custom", "description": "Banquete", "quantity": "1", "unit_price": "12500"}]}).json["id"]
    opp = client.post(f"{API}/sales/opportunities", headers=h, json={"full_name": "Ana López"}).json
    assert opp["origin"] == "manual" and opp["status"] == "new"
    from app.extensions import db
    from app.models.website import WebQuoteRequest
    with client.application.app_context():
        row = db.session.get(WebQuoteRequest, opp["id"])
        row.quote_id = q
        db.session.commit()
    card = col(client.get(f"{API}/sales/pipeline", headers=h).json, "new")["cards"][0]
    assert card["value"] == "12500.00" and card["value_source"] == "quote"

    bad = [{"full_name": "A"}, {"full_name": "Ana", "probability": 120}, {"full_name": "Ana", "estimated_value": "-1"},
           {"full_name": "Ana", "stage": "won"}, {"full_name": "Ana", "source": "tiktok"}, {"full_name": "Ana", "x": 1}]
    for body in bad:
        assert client.post(f"{API}/sales/opportunities", headers=h, json=body).status_code in (400, 422), body
    assert client.patch(f"{API}/sales/opportunities/{opp['id']}", headers=h, json={"status": "cancelled"}).status_code == 422


def test_pipeline_is_isolated_and_requires_quote_permissions(client):
    _, h = owner(client, "sp2@example.test", "salespipe2")
    _, hb = owner(client, "sp3@example.test", "salespipe3")
    opp = client.post(f"{API}/sales/opportunities", headers=h, json={"full_name": "Ana López"}).json
    assert client.get(f"{API}/sales/pipeline", headers=hb).json["totals"]["open_count"] == 0
    assert client.patch(f"{API}/sales/opportunities/{opp['id']}", headers=hb, json={"probability": 50}).status_code == 404
    assert client.get(f"{API}/sales/pipeline", headers={"Authorization": hb["Authorization"]}).status_code in (400, 401, 403)
