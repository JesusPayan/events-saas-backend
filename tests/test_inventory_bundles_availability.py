"""INV-ADV-01 + INV-ADV-02: paquetes con reserva de componentes, tiempos de preparación/limpieza y apartados."""
from datetime import datetime, timedelta, timezone

import pytest

from app.extensions import db
from app.models.inventory_reservation import InventoryReservation
from app.services.inventory_reservations import expire_holds
from tests.test_identity import client  # noqa: F401
from tests.test_client_isolation import tenants, create_customer  # noqa: F401
from tests.test_inventory_isolation import create_item

API = "/api/v1"


def event(c, h, customer_id, name, start, end):
    r = c.post(f"{API}/events", headers=h, json={"client_id": customer_id, "name": name, "event_type": "wedding",
                                                "starts_at": start, "ends_at": end, "estimated_guests": 50})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["id"]


def item(c, h, sku, total, **extra):
    r = c.post(f"{API}/inventory/items", headers=h, json={"sku": sku, "name": sku, "item_type": "product",
                                                         "quantity_total": total, "unit": "piece", **extra})
    assert r.status_code == 201, r.get_json()
    return r.get_json()


def reserved(event_id, item_id):
    row = db.session.query(InventoryReservation).filter_by(event_id=event_id, inventory_item_id=item_id).one_or_none()
    return (row.quantity, row.status) if row else None


@pytest.fixture
def data(tenants):
    c, h = tenants["client"], tenants["headers_a"]
    customer = create_customer(c, h, "Paquetes")["id"]
    mesa = item(c, h, "MESA", 10)
    silla = item(c, h, "SILLA", 100)
    e1 = event(c, h, customer, "Boda 1", "2027-05-01T16:00:00Z", "2027-05-01T22:00:00Z")
    e2 = event(c, h, customer, "Boda 2", "2027-05-01T18:00:00Z", "2027-05-01T23:00:00Z")
    return {**tenants, "c": c, "h": h, "customer": customer, "mesa": mesa, "silla": silla, "e1": e1, "e2": e2}


def make_bundle(d, code="MESA-10", mesa=1, silla=10):
    r = d["c"].post(f"{API}/inventory/bundles", headers=d["h"], json={
        "code": code, "name": "Mesa con 10 sillas", "rental_price": "450.00",
        "components": [{"inventory_item_id": d["mesa"]["id"], "quantity": mesa},
                       {"inventory_item_id": d["silla"]["id"], "quantity": silla}]})
    assert r.status_code == 201, r.get_json()
    return r.get_json()


def test_bundle_reserves_components_without_overselling(data):
    d = data
    c, h = d["c"], d["h"]
    b = make_bundle(d)
    assert [x["quantity"] for x in b["components"]] == [1, 10]

    av = c.get(f"{API}/inventory/bundles/{b['id']}/availability", headers=h, query_string={"event_id": d["e1"]})
    assert av.status_code == 200 and av.get_json()["bundles_available"] == 10

    r = c.post(f"{API}/events/{d['e1']}/bundle-reservations", headers=h, json={"bundle_id": b["id"], "quantity": 6})
    assert r.status_code == 201, r.get_json()
    assert reserved(d["e1"], d["mesa"]["id"]) == (6, "reserved")
    assert reserved(d["e1"], d["silla"]["id"]) == (60, "reserved")

    # Otro evento que se cruza: quedan 4 mesas y 40 sillas; 5 paquetes no caben y no se reserva nada.
    r = c.post(f"{API}/events/{d['e2']}/bundle-reservations", headers=h, json={"bundle_id": b["id"], "quantity": 5})
    assert r.status_code == 409 and r.get_json()["error"] == "insufficient_inventory", r.get_json()
    assert reserved(d["e2"], d["mesa"]["id"]) is None and reserved(d["e2"], d["silla"]["id"]) is None
    assert c.get(f"{API}/inventory/bundles/{b['id']}/availability", headers=h,
                 query_string={"event_id": d["e2"]}).get_json()["bundles_available"] == 4

    # Una reserva suelta del mismo artículo se suma a la del paquete.
    r = c.post(f"{API}/events/{d['e1']}/reservations", headers=h,
               json={"inventory_item_id": d["silla"]["id"], "quantity": 65})
    assert r.status_code == 200, r.get_json()
    # Para el evento: 10 mesas − 0 sueltas = 10; sillas: 100 − 5 sueltas = 95 → 9 paquetes en total.
    av = c.get(f"{API}/inventory/bundles/{b['id']}/availability", headers=h,
               query_string={"event_id": d["e1"]}).get_json()
    assert av["bundles_available"] == 9 and av["bundles_reserved_in_event"] == 6, av
    # Reducir el paquete a 2 resta 4 mesas y 40 sillas.
    r = c.post(f"{API}/events/{d['e1']}/bundle-reservations", headers=h, json={"bundle_id": b["id"], "quantity": 2})
    assert r.status_code == 200, r.get_json()
    assert reserved(d["e1"], d["mesa"]["id"]) == (2, "reserved")
    assert reserved(d["e1"], d["silla"]["id"]) == (25, "reserved")

    # Con reservas activas no se pueden cambiar los componentes; sí el nombre.
    r = c.patch(f"{API}/inventory/bundles/{b['id']}", headers=h, json={
        "components": [{"inventory_item_id": d["mesa"]["id"], "quantity": 2}]})
    assert r.status_code == 409 and r.get_json()["error"] == "bundle_in_use"
    assert c.patch(f"{API}/inventory/bundles/{b['id']}", headers=h, json={"name": "Mesa redonda"}).status_code == 200

    lst = c.get(f"{API}/events/{d['e1']}/bundle-reservations", headers=h).get_json()["items"]
    assert lst[0]["quantity"] == 2 and lst[0]["bundle_name"] == "Mesa redonda"

    # Cancelar el paquete libera solo lo que aportó.
    r = c.patch(f"{API}/events/{d['e1']}/bundle-reservations/{b['id']}/cancel", headers=h)
    assert r.status_code == 200 and r.get_json()["status"] == "cancelled", r.get_json()
    assert reserved(d["e1"], d["mesa"]["id"]) == (2, "cancelled")
    assert reserved(d["e1"], d["silla"]["id"]) == (5, "reserved")
    assert c.patch(f"{API}/events/{d['e1']}/bundle-reservations/{b['id']}/cancel", headers=h).status_code == 200


def test_bundle_validation_and_isolation(data):
    d = data
    c, h, hb = d["c"], d["h"], d["headers_b"]
    assert c.post(f"{API}/inventory/bundles", headers=h, json={"code": "X", "name": "X", "components": []}).status_code == 400
    dup = c.post(f"{API}/inventory/bundles", headers=h, json={"code": "X", "name": "X", "components": [
        {"inventory_item_id": d["mesa"]["id"], "quantity": 1}, {"inventory_item_id": d["mesa"]["id"], "quantity": 2}]})
    assert dup.status_code == 400 and "components[1]" in dup.get_json()["details"]
    b = make_bundle(d)
    assert c.post(f"{API}/inventory/bundles", headers=h, json={"code": "MESA-10", "name": "Otra", "components": [
        {"inventory_item_id": d["mesa"]["id"], "quantity": 1}]}).status_code == 409
    # Otra empresa no ve el paquete ni puede usar artículos ajenos.
    assert c.get(f"{API}/inventory/bundles/{b['id']}", headers=hb).status_code == 404
    assert c.get(f"{API}/inventory/bundles", headers=hb).get_json()["items"] == []
    r = c.post(f"{API}/inventory/bundles", headers=hb, json={"code": "B", "name": "B", "components": [
        {"inventory_item_id": d["mesa"]["id"], "quantity": 1}]})
    assert r.status_code == 404 and r.get_json()["error"] == "item_not_found"
    assert c.post(f"{API}/events/{d['e1']}/bundle-reservations", headers=hb,
                  json={"bundle_id": b["id"], "quantity": 1}).status_code == 404
    # Paquete inactivo no se reserva.
    c.patch(f"{API}/inventory/bundles/{b['id']}", headers=h, json={"is_active": False})
    r = c.post(f"{API}/events/{d['e1']}/bundle-reservations", headers=h, json={"bundle_id": b["id"], "quantity": 1})
    assert r.status_code == 409 and r.get_json()["error"] == "bundle_inactive"
    assert c.get(f"{API}/inventory/bundles", headers=h).get_json()["items"] == []
    assert len(c.get(f"{API}/inventory/bundles?include_inactive=1", headers=h).get_json()["items"]) == 1


def test_prep_and_cleanup_times_block_back_to_back_events(data):
    d = data
    c, h = d["c"], d["h"]
    carpa = item(c, h, "CARPA", 1, prep_minutes=120, cleanup_minutes=60)
    assert carpa["prep_minutes"] == 120 and carpa["cleanup_minutes"] == 60
    assert c.post(f"{API}/inventory/items", headers=h, json={"sku": "BAD", "name": "BAD", "quantity_total": 1,
                                                             "prep_minutes": -1}).status_code == 400
    morning = event(c, h, d["customer"], "Mañana", "2027-06-01T10:00:00Z", "2027-06-01T14:00:00Z")
    afternoon = event(c, h, d["customer"], "Tarde", "2027-06-01T16:00:00Z", "2027-06-01T20:00:00Z")
    night = event(c, h, d["customer"], "Noche", "2027-06-01T17:01:00Z", "2027-06-01T23:00:00Z")
    assert c.post(f"{API}/events/{morning}/reservations", headers=h,
                  json={"inventory_item_id": carpa["id"], "quantity": 1}).status_code == 201
    # 2 h entre eventos < 3 h (preparación + limpieza): la carpa sigue ocupada.
    r = c.post(f"{API}/events/{afternoon}/reservations", headers=h,
               json={"inventory_item_id": carpa["id"], "quantity": 1})
    assert r.status_code == 409 and r.get_json()["error"] == "insufficient_inventory"
    # 3 h y 1 min después sí cabe.
    assert c.post(f"{API}/events/{night}/reservations", headers=h,
                  json={"inventory_item_id": carpa["id"], "quantity": 1}).status_code == 201
    # Sin tiempos capturados el comportamiento no cambia (artículos existentes).
    lona = item(c, h, "LONA", 1)
    assert c.post(f"{API}/events/{morning}/reservations", headers=h,
                  json={"inventory_item_id": lona["id"], "quantity": 1}).status_code == 201
    assert c.post(f"{API}/events/{afternoon}/reservations", headers=h,
                  json={"inventory_item_id": lona["id"], "quantity": 1}).status_code == 201
    av = c.get(f"{API}/inventory/availability", headers=h, query_string={
        "item_id": carpa["id"], "starts_at": "2027-06-01T15:00:00Z", "ends_at": "2027-06-01T16:00:00Z"}).get_json()
    assert av["quantity_available"] == 0 and av["prep_minutes"] == 120


def test_temporary_hold_blocks_until_it_expires_and_can_be_confirmed(data):
    d = data
    c, h = d["c"], d["h"]
    mesa = d["mesa"]["id"]
    assert c.post(f"{API}/events/{d['e1']}/reservations", headers=h,
                  json={"inventory_item_id": mesa, "quantity": 8, "hold_minutes": 5}).status_code == 400
    r = c.post(f"{API}/events/{d['e1']}/reservations", headers=h,
               json={"inventory_item_id": mesa, "quantity": 8, "hold_minutes": 60})
    assert r.status_code == 201 and r.get_json()["status"] == "held" and r.get_json()["expires_at"], r.get_json()
    hold_id = r.get_json()["id"]
    # El apartado vigente bloquea a otro evento.
    r = c.post(f"{API}/events/{d['e2']}/reservations", headers=h, json={"inventory_item_id": mesa, "quantity": 3})
    assert r.status_code == 409 and r.get_json()["available"] == 2
    # Un apartado no se despacha ni se mezcla con paquetes.
    b = make_bundle(d)
    r = c.post(f"{API}/events/{d['e1']}/bundle-reservations", headers=h, json={"bundle_id": b["id"], "quantity": 1})
    assert r.status_code == 409 and r.get_json()["error"] == "component_on_hold"
    # Confirmar lo vuelve reserva normal.
    r = c.patch(f"{API}/events/{d['e1']}/reservations/{hold_id}/confirm", headers=h)
    assert r.status_code == 200 and r.get_json()["status"] == "reserved" and r.get_json()["expires_at"] is None
    assert c.patch(f"{API}/events/{d['e1']}/reservations/{hold_id}/confirm", headers=h).status_code in (200, 409)
    # Ya confirmada, no se puede volver apartado.
    r = c.post(f"{API}/events/{d['e1']}/reservations", headers=h,
               json={"inventory_item_id": mesa, "quantity": 8, "hold_minutes": 30})
    assert r.status_code == 409 and r.get_json()["error"] == "reservation_already_confirmed"

    # Un apartado vencido deja de bloquear aunque la tarea de limpieza no haya corrido.
    silla = d["silla"]["id"]
    r = c.post(f"{API}/events/{d['e2']}/reservations", headers=h,
               json={"inventory_item_id": silla, "quantity": 100, "hold_minutes": 30})
    held = r.get_json()["id"]
    row = db.session.get(InventoryReservation, held)
    row.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
    db.session.commit()
    r = c.post(f"{API}/events/{d['e1']}/reservations", headers=h, json={"inventory_item_id": silla, "quantity": 100})
    assert r.status_code == 201, r.get_json()
    r = c.patch(f"{API}/events/{d['e2']}/reservations/{held}/confirm", headers=h)
    assert r.status_code == 409 and r.get_json()["error"] == "hold_expired"
    assert expire_holds() == 1
    assert db.session.get(InventoryReservation, held).status == "expired"
