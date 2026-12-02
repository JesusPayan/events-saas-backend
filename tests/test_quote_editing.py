"""SALES-ADV-02: edición con versiones, duplicado y plantillas de cotización."""
from tests.test_identity import client  # noqa: F401
from tests.test_roles_catalog import new_event, owner

API = "/api/v1"


def items(*prices):
    return [{"item_type": "custom", "description": f"Concepto {i}", "quantity": "1", "unit_price": p}
            for i, p in enumerate(prices, 1)]


def make_quote(c, h, cl, ev, prices=("1000",)):
    r = c.post(f"{API}/quotes", headers=h, json={"client_id": cl, "event_id": ev, "items": items(*prices),
                                                "notes": "Original"})
    assert r.status_code == 201, r.json
    return r.json["id"]


def test_edit_keeps_previous_version_and_recalculates(client):
    _, h = owner(client, "qe1@example.test", "quoteedit1")
    cl, ev = new_event(client, h)
    q = make_quote(client, h, cl, ev, ("1000", "500"))
    assert client.patch(f"{API}/quotes/{q}/status", headers=h, json={"status": "sent"}).status_code == 200

    r = client.put(f"{API}/quotes/{q}", headers=h, json={"items": items("2000"), "notes": "Ajustada",
                                                        "change_note": "El cliente quitó un servicio"})
    assert r.status_code == 200, r.json
    assert r.json["total"] == "2000.00" and len(r.json["items"]) == 1 and r.json["saved_version"] == 1
    assert r.json["status"] == "sent" and r.json["notes"] == "Ajustada"

    # Segunda edición: solo notas; conserva partidas.
    r = client.put(f"{API}/quotes/{q}", headers=h, json={"notes": "Otra vez"})
    assert r.status_code == 200 and r.json["saved_version"] == 2 and r.json["total"] == "2000.00"

    versions = client.get(f"{API}/quotes/{q}/versions", headers=h).json["items"]
    assert [v["version_number"] for v in versions] == [2, 1]
    v1 = client.get(f"{API}/quotes/{q}/versions/1", headers=h).json["snapshot"]
    assert v1["total"] == "1500.00" and len(v1["items"]) == 2 and v1["notes"] == "Original"
    assert client.get(f"{API}/quotes/{q}/versions/9", headers=h).status_code == 404

    # No se cambia cliente ni evento; no se editan aceptadas.
    assert client.put(f"{API}/quotes/{q}", headers=h, json={"event_id": ev}).status_code == 400
    assert client.patch(f"{API}/quotes/{q}/status", headers=h, json={"status": "accepted"}).status_code == 200
    r = client.put(f"{API}/quotes/{q}", headers=h, json={"notes": "x"})
    assert r.status_code == 409 and r.json["details"]["quote"] == "not_editable"
    # Validación igual que al crear.
    q2 = make_quote(client, h, cl, ev)
    assert client.put(f"{API}/quotes/{q2}", headers=h, json={"items": []}).status_code == 400


def test_duplicate_and_templates(client):
    _, h = owner(client, "qe2@example.test", "quoteedit2")
    cl, ev = new_event(client, h)
    cl2, ev2 = new_event(client, h, starts="2027-01-10T18:00:00-06:00", ends="2027-01-11T01:00:00-06:00")
    q = make_quote(client, h, cl, ev, ("1000", "250.50"))
    client.patch(f"{API}/quotes/{q}/status", headers=h, json={"status": "sent"})
    client.patch(f"{API}/quotes/{q}/status", headers=h, json={"status": "rejected"})

    d = client.post(f"{API}/quotes/{q}/duplicate", headers=h, json={"client_id": cl2, "event_id": ev2})
    assert d.status_code == 201, d.json
    assert d.json["status"] == "draft" and d.json["event_id"] == ev2 and d.json["total"] == "1250.50"
    assert d.json["id"] != q and d.json["quote_number"] != client.get(f"{API}/quotes/{q}", headers=h).json["quote_number"]
    # Evento de otro cliente: rechazado.
    assert client.post(f"{API}/quotes/{q}/duplicate", headers=h, json={"event_id": ev2}).status_code == 404

    t = client.post(f"{API}/quotes/{q}/save-as-template", headers=h, json={"name": "Boda estándar"})
    assert t.status_code == 201 and t.json["item_count"] == 2 and t.json["notes"] == "Original"
    assert client.post(f"{API}/quotes/{q}/save-as-template", headers=h, json={"name": "Boda estándar"}).status_code == 409
    tid = t.json["id"]
    # Usar la plantilla = crear una cotización con sus partidas.
    tpl = client.get(f"{API}/quote-templates/{tid}", headers=h).json
    r = client.post(f"{API}/quotes", headers=h, json={"client_id": cl2, "event_id": ev2, "items": tpl["items"]})
    assert r.status_code == 201 and r.json["total"] == "1250.50"
    assert client.patch(f"{API}/quote-templates/{tid}", headers=h, json={"is_active": False}).status_code == 200
    assert client.get(f"{API}/quote-templates", headers=h).json["items"] == []
    assert len(client.get(f"{API}/quote-templates?include_inactive=1", headers=h).json["items"]) == 1
    assert client.post(f"{API}/quote-templates", headers=h, json={"name": "X", "items": []}).status_code == 400


def test_editing_is_isolated_between_companies(client):
    _, h = owner(client, "qe3@example.test", "quoteedit3")
    _, hb = owner(client, "qe4@example.test", "quoteedit4")
    cl, ev = new_event(client, h)
    q = make_quote(client, h, cl, ev)
    t = client.post(f"{API}/quote-templates", headers=h, json={"name": "Privada", "items": items("1")}).json["id"]
    assert client.put(f"{API}/quotes/{q}", headers=hb, json={"notes": "x"}).status_code == 404
    assert client.get(f"{API}/quotes/{q}/versions", headers=hb).status_code == 404
    assert client.post(f"{API}/quotes/{q}/duplicate", headers=hb, json={}).status_code == 404
    assert client.get(f"{API}/quote-templates/{t}", headers=hb).status_code == 404
    assert client.get(f"{API}/quote-templates", headers=hb).json["items"] == []


def test_duplicate_preserves_inventory_kit_and_pending_lines(client):
    _, h = owner(client, "qe5@example.test", "quoteedit5")
    cl, ev = new_event(client, h)
    mesa = client.post(f"{API}/inventory/items", headers=h, json={"sku": "QE-MESA", "name": "Mesa", "quantity_total": 5}).json["id"]
    kit = client.post(f"{API}/inventory/bundles", headers=h, json={"code": "QE-KIT", "name": "Kit", "rental_price": "300",
                      "components": [{"inventory_item_id": mesa, "quantity": 1}]}).json["id"]
    r = client.post(f"{API}/quotes", headers=h, json={"client_id": cl, "event_id": ev, "items": [
        {"item_type": "inventory", "inventory_item_id": mesa, "description": "Mesa", "quantity": "2", "unit_price": "100"},
        {"bundle_id": kit, "quantity": 1},
        {"item_type": "service", "description": "Show", "quantity": "1", "price_pending": True}]})
    assert r.status_code == 201, r.json
    d = client.post(f"{API}/quotes/{r.json['id']}/duplicate", headers=h, json={})
    assert d.status_code == 201, d.json
    lines = {i["description"]: i for i in d.json["items"]}
    assert lines["Mesa"]["inventory_item_id"] == mesa and lines["Mesa"]["quantity"] == "2.00"
    assert lines["Kit"]["bundle_id"] == kit and lines["Kit"]["unit_price"] == "300.00"
    assert lines["Show"]["price_status"] == "pending"
    assert d.json["total"] == r.json["total"]
