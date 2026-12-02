"""CUSTOMER-PORTAL-01: cotización interactiva por enlace para el cliente final."""
from datetime import date, timedelta

from app.extensions import db
from app.models.quote_share_link import QuoteShareLink
from tests.test_identity import client  # noqa: F401
from tests.test_roles_catalog import new_event, owner

API = "/api/v1"


def sent_quote(c, h, items=None, valid_until=None):
    cl, ev = new_event(c, h)
    body = {"client_id": cl, "event_id": ev, "notes": "Incluye montaje", "items": items or [
        {"item_type": "custom", "description": "Banquete", "quantity": "100", "unit_price": "350"}]}
    if valid_until:
        body["valid_until"] = valid_until
    q = c.post(f"{API}/quotes", headers=h, json=body)
    assert q.status_code == 201, q.json
    assert c.patch(f"{API}/quotes/{q.json['id']}/status", headers=h, json={"status": "sent"}).status_code == 200
    return q.json["id"]


def link_for(c, h, qid):
    r = c.post(f"{API}/quotes/{qid}/share-link", headers=h)
    assert r.status_code == 201, r.json
    url = r.json["url"]
    assert "/cotizacion#token=" in url
    return url.split("#token=", 1)[1]


def test_client_views_and_accepts_quote_online(client):
    _, h = owner(client, "qp1@example.test", "quoteportal1")
    qid = sent_quote(client, h, valid_until=(date.today() + timedelta(days=10)).isoformat())
    token = link_for(client, h, qid)
    # Solo se guarda el hash.
    with client.application.app_context():
        assert db.session.query(QuoteShareLink).filter_by(token_hash=token).count() == 0

    v = client.post(f"{API}/public/quotes/view", json={"token": token})
    assert v.status_code == 200, v.json
    view = v.json
    assert view["total"] == "35000.00" and view["can_accept"] is True and view["company"]
    assert view["items"][0]["description"] == "Banquete" and "cost_unit_price" not in view["items"][0]
    assert view["notes"] == "Incluye montaje"
    pdf = client.post(f"{API}/public/quotes/pdf", json={"token": token})
    assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF"

    # La empresa edita después de que el cliente la abrió: aceptar la versión vieja se rechaza.
    assert client.put(f"{API}/quotes/{qid}", headers=h, json={"notes": "Montaje y desmontaje"}).status_code == 200
    r = client.post(f"{API}/public/quotes/accept", json={"token": token, "full_name": "Ana López",
                                                         "accept_terms": True, "fingerprint": view["fingerprint"]})
    assert r.status_code == 409 and r.json["error"] == "quote_changed"
    fresh = client.post(f"{API}/public/quotes/view", json={"token": token}).json
    assert client.post(f"{API}/public/quotes/accept", json={"token": token, "full_name": "Ana López",
                                                            "fingerprint": fresh["fingerprint"]}).status_code == 422
    r = client.post(f"{API}/public/quotes/accept", json={"token": token, "full_name": "Ana López",
                                                         "accept_terms": True, "fingerprint": fresh["fingerprint"]})
    assert r.status_code == 200, r.json
    detail = client.get(f"{API}/quotes/{qid}", headers=h).json
    assert detail["status"] == "accepted"
    status = client.get(f"{API}/quotes/{qid}/share-link", headers=h).json
    assert status["link"]["response"] == "accepted" and status["link"]["responder_name"] == "Ana López"
    assert status["link"]["view_count"] == 2
    again = client.post(f"{API}/public/quotes/accept", json={"token": token, "full_name": "Ana López",
                                                             "accept_terms": True, "fingerprint": fresh["fingerprint"]})
    assert again.status_code == 409


def test_client_requests_changes_and_company_is_notified(client):
    _, h = owner(client, "qp2@example.test", "quoteportal2")
    qid = sent_quote(client, h)
    token = link_for(client, h, qid)
    r = client.post(f"{API}/public/quotes/request-changes", json={"token": token, "full_name": "Ana López",
                                                                  "message": "¿Pueden cotizar 80 personas?"})
    assert r.status_code == 200, r.json
    link = client.get(f"{API}/quotes/{qid}/share-link", headers=h).json["link"]
    assert link["response"] == "changes_requested" and "80 personas" in link["response_message"]
    notes = client.get(f"{API}/notifications", headers=h)
    assert notes.status_code == 200, notes.json
    assert any("Cambios solicitados" in n["title"] for n in notes.json["items"])
    assert client.get(f"{API}/quotes/{qid}", headers=h).json["status"] == "sent"


def test_link_rules_and_isolation(client):
    _, h = owner(client, "qp3@example.test", "quoteportal3")
    _, hb = owner(client, "qp4@example.test", "quoteportal4")
    cl, ev = new_event(client, h)
    draft = client.post(f"{API}/quotes", headers=h, json={"client_id": cl, "event_id": ev, "items": [
        {"item_type": "custom", "description": "X", "quantity": "1", "unit_price": "1"}]}).json["id"]
    r = client.post(f"{API}/quotes/{draft}/share-link", headers=h)
    assert r.status_code == 409 and r.json["error"] == "quote_not_sent"

    qid = sent_quote(client, h, items=[{"item_type": "service", "description": "Show", "quantity": "1",
                                        "price_pending": True}])
    first = link_for(client, h, qid)
    second = link_for(client, h, qid)  # el nuevo revoca el anterior
    assert client.post(f"{API}/public/quotes/view", json={"token": first}).status_code == 404
    view = client.post(f"{API}/public/quotes/view", json={"token": second}).json
    assert view["has_pending_items"] is True and view["can_accept"] is False
    r = client.post(f"{API}/public/quotes/accept", json={"token": second, "full_name": "Ana López",
                                                         "accept_terms": True, "fingerprint": view["fingerprint"]})
    assert r.status_code == 409 and r.json["error"] == "pending_items"

    assert client.post(f"{API}/quotes/{qid}/share-link/revoke", headers=h).status_code == 200
    assert client.post(f"{API}/public/quotes/view", json={"token": second}).status_code == 404
    for bad in (None, "x", "a" * 200):
        assert client.post(f"{API}/public/quotes/view", json={"token": bad}).status_code == 404
    # Vencido.
    third = link_for(client, h, qid)
    with client.application.app_context():
        row = db.session.query(QuoteShareLink).filter(QuoteShareLink.revoked_at.is_(None)).order_by(QuoteShareLink.id.desc()).first()
        from datetime import datetime
        row.expires_at = datetime(2020, 1, 1)
        db.session.commit()
    assert client.post(f"{API}/public/quotes/view", json={"token": third}).status_code == 410
    # Otra empresa no gestiona enlaces ajenos.
    assert client.post(f"{API}/quotes/{qid}/share-link", headers=hb).status_code == 404
    assert client.get(f"{API}/quotes/{qid}/share-link", headers=hb).status_code == 404


def test_online_acceptance_marks_linked_opportunity_won(client):
    _, h = owner(client, "qp5@example.test", "quoteportal5")
    qid = sent_quote(client, h)
    opp = client.post(f"{API}/sales/opportunities", headers=h, json={"full_name": "Ana López",
                                                                    "stage": "quote_sent"}).json["id"]
    from app.models.website import WebQuoteRequest
    with client.application.app_context():
        db.session.get(WebQuoteRequest, opp).quote_id = qid
        db.session.commit()
    token = link_for(client, h, qid)
    fp = client.post(f"{API}/public/quotes/view", json={"token": token}).json["fingerprint"]
    assert client.post(f"{API}/public/quotes/accept", json={"token": token, "full_name": "Ana López",
                                                            "accept_terms": True, "fingerprint": fp}).status_code == 200
    won = next(c for c in client.get(f"{API}/sales/pipeline", headers=h).json["columns"] if c["stage"] == "won")
    assert [card["id"] for card in won["cards"]] == [opp]
