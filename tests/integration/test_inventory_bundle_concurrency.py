"""INV-ADV-01: dos solicitudes simultáneas no sobrevenden los componentes de un paquete (MySQL + API real)."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import requests
from sqlalchemy import select

from app.extensions import db
from app.models.inventory_bundle import InventoryBundle, InventoryBundleItem
from app.models.inventory_item import InventoryItem
from app.models.inventory_reservation import InventoryReservation
from tests.integration.test_inventory_reservation_concurrency import reservation_scenario  # noqa: F401


def test_bundle_components_not_oversold_under_concurrency(reservation_scenario, flask_app):
    s = reservation_scenario
    suffix = uuid4().hex[:10]
    with flask_app.app_context():
        try:
            # El artículo del escenario tiene 1 unidad; se agrega otro con 2 y un paquete que usa 1 + 2.
            extra = InventoryItem(tenant_id=s["tenant_id"], sku=f"TEST-BUN-{suffix}", name="Silla paquete",
                                  item_type="product", quantity_total=2, quantity_unavailable=0, unit="piece",
                                  is_active=True)
            db.session.add(extra)
            db.session.flush()
            bundle = InventoryBundle(tenant_id=s["tenant_id"], code=f"PKG-{suffix}", name="Paquete concurrencia")
            db.session.add(bundle)
            db.session.flush()
            db.session.add_all([
                InventoryBundleItem(tenant_id=s["tenant_id"], bundle_id=bundle.id,
                                    inventory_item_id=s["item_id"], quantity=1),
                InventoryBundleItem(tenant_id=s["tenant_id"], bundle_id=bundle.id,
                                    inventory_item_id=extra.id, quantity=2),
            ])
            db.session.commit()
            bundle_id, extra_id = bundle.id, extra.id
        finally:
            db.session.remove()

    barrier = Barrier(2)

    def reserve(event_id):
        barrier.wait(timeout=10)
        r = requests.post(f"{s['base_url']}/events/{event_id}/bundle-reservations", headers=s["headers"],
                          json={"bundle_id": bundle_id, "quantity": 1}, timeout=45)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, r.text[:300]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, s["event_ids"]))

    assert sorted(code for code, _ in results) == [201, 409], results
    rejected = next(body for code, body in results if code == 409)
    assert rejected["error"] == "insufficient_inventory", rejected

    with flask_app.app_context():
        try:
            rows = db.session.scalars(select(InventoryReservation).where(
                InventoryReservation.tenant_id == s["tenant_id"],
                InventoryReservation.inventory_item_id.in_([s["item_id"], extra_id]),
                InventoryReservation.status == "reserved")).all()
            totals = {}
            for row in rows:
                totals[row.inventory_item_id] = totals.get(row.inventory_item_id, 0) + row.quantity
            # Todo o nada: un solo evento tiene ambos componentes.
            assert totals == {s["item_id"]: 1, extra_id: 2}, totals
            assert len({row.event_id for row in rows}) == 1
        finally:
            db.session.remove()
