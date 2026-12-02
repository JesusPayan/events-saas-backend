"""LOG-ADV-01: listas de preparación y de carga por evento."""
from tests.test_identity import client  # noqa: F401
from tests.test_roles_catalog import new_event, owner

API = "/api/v1"


def setup(c, h):
    cat = c.post(f"{API}/inventory/categories", headers=h, json={"name": "Mobiliario"}).json["id"]
    mesa = c.post(f"{API}/inventory/items", headers=h, json={
        "sku": "PL-MESA", "name": "Mesa redonda", "quantity_total": 10, "category_id": cat, "prep_minutes": 180}).json["id"]
    silla = c.post(f"{API}/inventory/items", headers=h, json={
        "sku": "PL-SILLA", "name": "Silla Tiffany", "quantity_total": 100, "category_id": cat}).json["id"]
    lona = c.post(f"{API}/inventory/items", headers=h, json={"sku": "PL-LONA", "name": "Lona", "quantity_total": 3}).json["id"]
    kit = c.post(f"{API}/inventory/bundles", headers=h, json={"code": "PL-KIT", "name": "Mesa con 10 sillas", "components": [
        {"inventory_item_id": mesa, "quantity": 1}, {"inventory_item_id": silla, "quantity": 10}]}).json["id"]
    return mesa, silla, lona, kit


def test_pick_list_groups_reservations_kits_holds_and_dispatches(client):
    _, h = owner(client, "pl1@example.test", "picklist1")
    mesa, silla, lona, kit = setup(client, h)
    _, ev = new_event(client, h)
    assert client.post(f"{API}/events/{ev}/bundle-reservations", headers=h,
                       json={"bundle_id": kit, "quantity": 3}).status_code == 201
    r = client.post(f"{API}/events/{ev}/reservations", headers=h, json={"inventory_item_id": silla, "quantity": 35})
    assert r.status_code == 200, r.json
    silla_res = r.json["id"]
    assert client.post(f"{API}/events/{ev}/reservations", headers=h,
                       json={"inventory_item_id": lona, "quantity": 2, "hold_minutes": 60}).status_code == 201
    d = client.post(f"{API}/inventory/movements/dispatch", headers=h,
                    json={"reservation_id": silla_res, "quantity": 20})
    assert d.status_code in (200, 201), d.json

    r = client.get(f"{API}/events/{ev}/pick-list", headers=h)
    assert r.status_code == 200, r.json
    data = r.json
    by_sku = {i["sku"]: i for i in data["items"]}
    assert by_sku["PL-MESA"]["quantity"] == 3 and by_sku["PL-MESA"]["from_kits"] == 3
    assert by_sku["PL-MESA"]["category"] == "Mobiliario"
    assert by_sku["PL-SILLA"]["quantity"] == 35 and by_sku["PL-SILLA"]["from_kits"] == 30
    assert by_sku["PL-SILLA"]["quantity_dispatched"] == 20 and by_sku["PL-SILLA"]["quantity_to_load"] == 15
    assert by_sku["PL-LONA"]["is_hold"] is True and by_sku["PL-LONA"]["category"] == "Sin categoría"
    # Categorías ordenadas; «Sin categoría» al final.
    assert [i["sku"] for i in data["items"]][-1] == "PL-LONA"
    assert data["kits"] == [{"bundle_id": kit, "code": "PL-KIT", "name": "Mesa con 10 sillas", "quantity": 3}]
    assert data["prepare_from"] is not None  # 3 h de preparación de las mesas
    assert data["totals"] == {"lines": 3, "units": 40, "to_load": 18, "holds": 1}

    for kind in ("preparation", "loading"):
        pdf = client.get(f"{API}/events/{ev}/pick-list.pdf?kind={kind}", headers=h)
        assert pdf.status_code == 200 and pdf.mimetype == "application/pdf"
        assert pdf.data[:4] == b"%PDF" and "attachment" in pdf.headers["Content-Disposition"]
    assert client.get(f"{API}/events/{ev}/pick-list.pdf?kind=otro", headers=h).status_code == 400


def test_pick_list_is_isolated_and_requires_inventory_read(client):
    _, h = owner(client, "pl2@example.test", "picklist2")
    _, hb = owner(client, "pl3@example.test", "picklist3")
    _, ev = new_event(client, h)
    assert client.get(f"{API}/events/{ev}/pick-list", headers=hb).status_code == 404
    assert client.get(f"{API}/events/{ev}/pick-list.pdf", headers=hb).status_code == 404
    empty = client.get(f"{API}/events/{ev}/pick-list", headers=h).json
    assert empty["items"] == [] and empty["totals"]["lines"] == 0
    assert client.get(f"{API}/events/{ev}/pick-list.pdf", headers=h).status_code == 200
