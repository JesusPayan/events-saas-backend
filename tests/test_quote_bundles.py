"""INV-ADV-03: kits de inventario en cotizaciones; aceptar reserva sus componentes."""
from app.extensions import db
from app.models.inventory_reservation import InventoryReservation
from tests.test_identity import client  # noqa: F401
from tests.test_roles_catalog import new_event, owner

API = "/api/v1"


def setup(c, h, mesas=10):
    ids = []
    for sku, total in (("Q-MESA", mesas), ("Q-SILLA", 100)):
        r = c.post(f"{API}/inventory/items", headers=h, json={"sku": sku, "name": sku, "quantity_total": total})
        assert r.status_code == 201, r.json
        ids.append(r.json["id"])
    b = c.post(f"{API}/inventory/bundles", headers=h, json={
        "code": "KIT-MESA", "name": "Mesa con 10 sillas", "rental_price": "450.00",
        "components": [{"inventory_item_id": ids[0], "quantity": 1}, {"inventory_item_id": ids[1], "quantity": 10}]})
    assert b.status_code == 201, b.json
    return ids, b.json["id"]


def quote(c, h, client_id, event_id, items):
    return c.post(f"{API}/quotes", headers=h, json={"client_id": client_id, "event_id": event_id, "items": items})


def accept(c, h, quote_id):
    assert c.patch(f"{API}/quotes/{quote_id}/status", headers=h, json={"status": "sent"}).status_code == 200
    return c.patch(f"{API}/quotes/{quote_id}/status", headers=h, json={"status": "accepted"})


def reserved(event_id, item_id):
    row = db.session.query(InventoryReservation).filter_by(event_id=event_id, inventory_item_id=item_id).one_or_none()
    return row.quantity if row and row.status == "reserved" else 0


def test_quoted_bundle_reserves_components_when_accepted(client):
    _, h = owner(client, "qb1@example.test", "qbundle1")
    (mesa, silla), bundle = setup(client, h)
    cl, ev = new_event(client, h)
    r = quote(client, h, cl, ev, [{"bundle_id": bundle, "quantity": 4},
                                  {"item_type": "custom", "description": "Flete", "quantity": 1, "unit_price": "300"}])
    assert r.status_code == 201, r.json
    q = client.get(f"{API}/quotes/{r.json['id']}", headers=h).json
    line = next(i for i in q["items"] if i["bundle_id"] == bundle)
    # Precio y descripción por defecto del kit; la partida es de tipo custom.
    assert line["item_type"] == "custom" and line["unit_price"] == "450.00" and line["description"] == "Mesa con 10 sillas"
    assert reserved(ev, mesa) == 0  # cotizar no reserva

    a = accept(client, h, r.json["id"])
    assert a.status_code == 200, a.json
    assert reserved(ev, mesa) == 4 and reserved(ev, silla) == 40
    lst = client.get(f"{API}/events/{ev}/bundle-reservations", headers=h).json["items"]
    assert lst[0]["quantity"] == 4

    # Una segunda cotización aceptada para el mismo evento suma.
    r2 = quote(client, h, cl, ev, [{"bundle_id": bundle, "quantity": 2, "unit_price": "400"}])
    assert accept(client, h, r2.json["id"]).status_code == 200
    assert reserved(ev, mesa) == 6 and reserved(ev, silla) == 60


def test_acceptance_is_blocked_when_components_are_short(client):
    _, h = owner(client, "qb2@example.test", "qbundle2")
    (mesa, silla), bundle = setup(client, h, mesas=3)
    cl, ev = new_event(client, h)
    r = quote(client, h, cl, ev, [{"bundle_id": bundle, "quantity": 4}])
    assert r.status_code == 201, r.json  # cotizar sí se permite
    a = accept(client, h, r.json["id"])
    assert a.status_code == 409, a.json
    detail = a.json.get("details") or a.json
    assert "bundle_unavailable" in str(detail) and "insufficient_inventory" in str(detail)
    assert client.get(f"{API}/quotes/{r.json['id']}", headers=h).json["status"] == "sent"
    assert reserved(ev, mesa) == 0 and reserved(ev, silla) == 0  # todo o nada


def test_bundle_line_validation_and_isolation(client):
    _, h = owner(client, "qb3@example.test", "qbundle3")
    _, hb = owner(client, "qb4@example.test", "qbundle4")
    (mesa, _), bundle = setup(client, h)
    cl, ev = new_event(client, h)
    bad = [
        [{"bundle_id": bundle, "quantity": "1.5"}],
        [{"bundle_id": bundle, "quantity": 1, "item_type": "inventory"}],
        [{"bundle_id": bundle, "quantity": 1, "inventory_item_id": mesa}],
    ]
    for items in bad:
        assert quote(client, h, cl, ev, items).status_code == 400, items
    # Otra empresa no puede cotizar kits ajenos.
    clb, evb = new_event(client, hb)
    assert quote(client, hb, clb, evb, [{"bundle_id": bundle, "quantity": 1, "unit_price": "1"}]).status_code == 404
    # Kit inactivo no se cotiza.
    client.patch(f"{API}/inventory/bundles/{bundle}", headers=h, json={"is_active": False})
    assert quote(client, h, cl, ev, [{"bundle_id": bundle, "quantity": 1}]).status_code == 404
