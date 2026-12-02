"""INV-ADV-01: paquetes de inventario (kits) con reserva de componentes.

Reglas:
- Un paquete no tiene existencias propias; su disponibilidad es la del componente más escaso:
  ``min(disponible_del_componente // cantidad_en_el_paquete)``.
- Reservar N paquetes suma ``N × cantidad`` a la reserva de cada componente del evento (una fila
  por artículo, como siempre) en una sola transacción. Si un componente no alcanza, no se reserva
  nada. Los artículos se bloquean en orden de id para evitar interbloqueos entre solicitudes.
- Reducir o cancelar la reserva del paquete resta lo mismo, sin bajar de lo ya despachado.
- Mientras un paquete tenga reservas activas no se pueden cambiar sus componentes.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from sqlalchemy import select

from app.extensions import db
from app.models.event import Event
from app.models.inventory_bundle import InventoryBundle, InventoryBundleItem, InventoryBundleReservation
from app.models.inventory_item import InventoryItem
from app.models.inventory_reservation import InventoryReservation
from app.services.inventory_movements import get_movement_summary
from app.services.inventory_reservation_audit import audit_reservation
from app.services.inventory_reservations import HOLD_STATUS, get_availability

MAX_COMPONENTS = 50
MAX_COMPONENT_QUANTITY = 10000
MAX_BUNDLE_QUANTITY = 10000


class BundleError(Exception):
    def __init__(self, code, status=409, **extra):
        super().__init__(code)
        self.code, self.status, self.extra = code, status, extra


# ---------------------------------------------------------------- validación

def validate_bundle(data, *, partial=False):
    if not isinstance(data, dict):
        raise BundleError("invalid_json", 400)
    allowed = {"code", "name", "description", "rental_price", "is_active", "components"}
    unknown = set(data) - allowed
    errors = {field: "unknown_field" for field in unknown}
    cleaned = {}
    for field, limit in (("code", 60), ("name", 180)):
        if field in data:
            value = data[field]
            if not isinstance(value, str) or not value.strip():
                errors[field] = "required"
            elif len(value.strip()) > limit:
                errors[field] = "too_long"
            else:
                cleaned[field] = value.strip()
        elif not partial:
            errors[field] = "required"
    if "description" in data:
        value = data["description"]
        if value is not None and (not isinstance(value, str) or len(value) > 5000):
            errors["description"] = "invalid"
        else:
            cleaned["description"] = value.strip() if isinstance(value, str) else None
    if "rental_price" in data:
        value = data["rental_price"]
        if value is None:
            cleaned["rental_price"] = None
        else:
            try:
                if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                    raise ValueError()
                amount = Decimal(str(value))
                if not amount.is_finite() or amount < 0 or amount > Decimal("9999999999.99") \
                        or amount.as_tuple().exponent < -2:
                    raise ValueError()
                cleaned["rental_price"] = amount
            except (InvalidOperation, ValueError):
                errors["rental_price"] = "invalid_price"
    if "is_active" in data:
        if not isinstance(data["is_active"], bool):
            errors["is_active"] = "invalid"
        else:
            cleaned["is_active"] = data["is_active"]
    if "components" in data:
        comps = data["components"]
        if not isinstance(comps, list) or not comps or len(comps) > MAX_COMPONENTS:
            errors["components"] = "invalid_components"
        else:
            seen, parsed = set(), []
            for i, comp in enumerate(comps):
                item_id = comp.get("inventory_item_id") if isinstance(comp, dict) else None
                qty = comp.get("quantity") if isinstance(comp, dict) else None
                if type(item_id) is not int or item_id <= 0 or type(qty) is not int \
                        or not 0 < qty <= MAX_COMPONENT_QUANTITY:
                    errors[f"components[{i}]"] = "invalid_component"
                elif item_id in seen:
                    errors[f"components[{i}]"] = "duplicate_item"
                else:
                    seen.add(item_id)
                    parsed.append((item_id, qty))
            cleaned["components"] = parsed
    elif not partial:
        errors["components"] = "required"
    if errors:
        raise BundleError("validation_error", 400, details=errors)
    return cleaned


# ---------------------------------------------------------------- consultas

def get_bundle(tenant_id, bundle_id):
    return db.session.scalar(select(InventoryBundle).where(
        InventoryBundle.id == bundle_id, InventoryBundle.tenant_id == tenant_id))


def components_of(tenant_id, bundle_id):
    return db.session.execute(
        select(InventoryBundleItem, InventoryItem)
        .join(InventoryItem, (InventoryItem.id == InventoryBundleItem.inventory_item_id)
              & (InventoryItem.tenant_id == InventoryBundleItem.tenant_id))
        .where(InventoryBundleItem.tenant_id == tenant_id, InventoryBundleItem.bundle_id == bundle_id)
        .order_by(InventoryItem.id)).all()


def serialize(tenant_id, bundle):
    comps = [{"inventory_item_id": item.id, "sku": item.sku, "name": item.name, "quantity": link.quantity,
              "is_active": item.is_active} for link, item in components_of(tenant_id, bundle.id)]
    return bundle.to_dict(components=comps)


def list_bundles(tenant_id, *, include_inactive=False, search=None):
    query = select(InventoryBundle).where(InventoryBundle.tenant_id == tenant_id)
    if not include_inactive:
        query = query.where(InventoryBundle.is_active.is_(True))
    if search:
        like = f"%{search.strip()[:100]}%"
        query = query.where(InventoryBundle.name.ilike(like) | InventoryBundle.code.ilike(like))
    return [serialize(tenant_id, b) for b in db.session.scalars(query.order_by(InventoryBundle.name)).all()]


def _active_reservations(tenant_id, bundle_id):
    return db.session.scalar(select(db.func.count(InventoryBundleReservation.id)).where(
        InventoryBundleReservation.tenant_id == tenant_id, InventoryBundleReservation.bundle_id == bundle_id,
        InventoryBundleReservation.status == "reserved")) or 0


def _check_items(tenant_id, components):
    ids = [item_id for item_id, _ in components]
    found = set(db.session.scalars(select(InventoryItem.id).where(
        InventoryItem.tenant_id == tenant_id, InventoryItem.id.in_(ids))).all())
    missing = [i for i in ids if i not in found]
    if missing:
        raise BundleError("item_not_found", 404, inventory_item_ids=missing)


def _set_components(tenant_id, bundle, components):
    db.session.query(InventoryBundleItem).filter(
        InventoryBundleItem.tenant_id == tenant_id, InventoryBundleItem.bundle_id == bundle.id
    ).delete(synchronize_session=False)
    db.session.flush()
    for item_id, qty in components:
        db.session.add(InventoryBundleItem(tenant_id=tenant_id, bundle_id=bundle.id,
                                           inventory_item_id=item_id, quantity=qty))


def create_bundle(tenant_id, data):
    cleaned = validate_bundle(data)
    _check_items(tenant_id, cleaned["components"])
    if db.session.scalar(select(InventoryBundle.id).where(
            InventoryBundle.tenant_id == tenant_id, InventoryBundle.code == cleaned["code"])):
        raise BundleError("duplicate_code", 409)
    components = cleaned.pop("components")
    bundle = InventoryBundle(tenant_id=tenant_id, **cleaned)
    db.session.add(bundle)
    db.session.flush()
    _set_components(tenant_id, bundle, components)
    db.session.commit()
    return serialize(tenant_id, bundle)


def update_bundle(tenant_id, bundle_id, data):
    bundle = get_bundle(tenant_id, bundle_id)
    if bundle is None:
        raise BundleError("bundle_not_found", 404)
    cleaned = validate_bundle(data, partial=True)
    if "code" in cleaned and cleaned["code"] != bundle.code and db.session.scalar(select(InventoryBundle.id).where(
            InventoryBundle.tenant_id == tenant_id, InventoryBundle.code == cleaned["code"])):
        raise BundleError("duplicate_code", 409)
    components = cleaned.pop("components", None)
    if components is not None:
        current = sorted((link.inventory_item_id, link.quantity) for link, _ in components_of(tenant_id, bundle.id))
        if sorted(components) != current:
            # Liberar después restaría componentes distintos a los reservados.
            if _active_reservations(tenant_id, bundle.id):
                raise BundleError("bundle_in_use", 409)
            _check_items(tenant_id, components)
            _set_components(tenant_id, bundle, components)
    for field, value in cleaned.items():
        setattr(bundle, field, value)
    db.session.commit()
    return serialize(tenant_id, bundle)


def bundle_availability(tenant_id, bundle, starts_at, ends_at, *, exclude_event_id=None):
    """Paquetes que caben en el periodo.

    Con ``exclude_event_id`` (consulta para un evento) ``bundles_available`` es el total que puede
    tener ese evento, ya contando los paquetes que tiene reservados: a lo disponible fuera del evento
    se le restan las reservas sueltas del mismo artículo en el evento (lo que no aportó el paquete).
    """
    reserved_here, own = {}, 0
    if exclude_event_id is not None:
        record = db.session.scalar(select(InventoryBundleReservation).where(
            InventoryBundleReservation.tenant_id == tenant_id,
            InventoryBundleReservation.event_id == exclude_event_id,
            InventoryBundleReservation.bundle_id == bundle.id))
        own = record.quantity if record is not None and record.status == "reserved" else 0
        for row in db.session.scalars(select(InventoryReservation).where(
                InventoryReservation.tenant_id == tenant_id, InventoryReservation.event_id == exclude_event_id,
                InventoryReservation.status.in_(("reserved", HOLD_STATUS)))).all():
            reserved_here[row.inventory_item_id] = row.quantity
    rows, max_bundles = [], None
    for link, item in components_of(tenant_id, bundle.id):
        avail = get_availability(tenant_id, item.id, starts_at, ends_at, exclude_event_id=exclude_event_id)
        loose = max(reserved_here.get(item.id, 0) - own * link.quantity, 0)
        fits = max(avail["quantity_available"] - loose, 0) // link.quantity if item.is_active else 0
        max_bundles = fits if max_bundles is None else min(max_bundles, fits)
        rows.append({"inventory_item_id": item.id, "sku": item.sku, "name": item.name,
                     "quantity_per_bundle": link.quantity, "quantity_available": avail["quantity_available"],
                     "is_active": item.is_active, "bundles_possible": fits,
                     "prep_minutes": avail["prep_minutes"], "cleanup_minutes": avail["cleanup_minutes"]})
    return {"bundle_id": bundle.id, "code": bundle.code, "name": bundle.name, "is_active": bundle.is_active,
            "bundles_available": (max_bundles or 0) if bundle.is_active else 0,
            "bundles_reserved_in_event": own, "components": rows}


def list_event_bundle_reservations(tenant_id, event_id):
    rows = db.session.execute(select(InventoryBundleReservation, InventoryBundle).join(
        InventoryBundle, (InventoryBundle.id == InventoryBundleReservation.bundle_id)
        & (InventoryBundle.tenant_id == InventoryBundleReservation.tenant_id)).where(
        InventoryBundleReservation.tenant_id == tenant_id, InventoryBundleReservation.event_id == event_id)
        .order_by(InventoryBundle.name)).all()
    return [{**r.to_dict(), "bundle_code": b.code, "bundle_name": b.name} for r, b in rows]


# ---------------------------------------------------------------- reserva

def set_bundle_reservation(tenant_id, event_id, bundle_id, quantity, user_id):
    """Fija en ``quantity`` los paquetes reservados del evento (0 = liberar). Sin commit."""
    if type(quantity) is not int or not 0 <= quantity <= MAX_BUNDLE_QUANTITY:
        raise BundleError("invalid_quantity", 400)
    event = db.session.scalar(select(Event).where(Event.id == event_id, Event.tenant_id == tenant_id))
    if event is None:
        raise BundleError("event_not_found", 404)
    bundle = get_bundle(tenant_id, bundle_id)
    if bundle is None:
        raise BundleError("bundle_not_found", 404)

    links = db.session.scalars(select(InventoryBundleItem).where(
        InventoryBundleItem.tenant_id == tenant_id, InventoryBundleItem.bundle_id == bundle.id)
        .order_by(InventoryBundleItem.inventory_item_id)).all()
    # Bloqueo en orden de id: misma secuencia que cualquier otra reserva del artículo.
    items = {}
    for link in links:
        items[link.inventory_item_id] = db.session.scalar(select(InventoryItem).where(
            InventoryItem.id == link.inventory_item_id, InventoryItem.tenant_id == tenant_id).with_for_update())

    record = db.session.scalar(select(InventoryBundleReservation).where(
        InventoryBundleReservation.tenant_id == tenant_id, InventoryBundleReservation.event_id == event_id,
        InventoryBundleReservation.bundle_id == bundle.id).with_for_update())
    previous = record.quantity if record is not None and record.status == "reserved" else 0
    delta = quantity - previous
    if delta == 0:
        if record is None:
            raise BundleError("bundle_not_reserved", 409)
        return record.to_dict(), 200
    if delta > 0:
        if event.status in ("cancelled", "completed"):
            raise BundleError("event_not_reservable", 409)
        if not bundle.is_active:
            raise BundleError("bundle_inactive", 409)

    rows = {}
    for link in links:
        item = items[link.inventory_item_id]
        row = db.session.scalar(select(InventoryReservation).where(
            InventoryReservation.tenant_id == tenant_id, InventoryReservation.event_id == event_id,
            InventoryReservation.inventory_item_id == item.id).with_for_update())
        if row is not None and row.status == HOLD_STATUS:
            # Confirmar o cancelar el apartado primero; mezclarlos haría ambiguo su vencimiento.
            raise BundleError("component_on_hold", 409, inventory_item_id=item.id)
        current = row.quantity if row is not None and row.status == "reserved" else 0
        target = max(current + link.quantity * delta, 0)
        if delta > 0:
            if not item.is_active:
                raise BundleError("item_inactive", 409, inventory_item_id=item.id)
            avail = get_availability(tenant_id, item.id, event.starts_at, event.ends_at,
                                     exclude_event_id=event_id)
            if target > avail["quantity_available"]:
                raise BundleError("insufficient_inventory", 409, inventory_item_id=item.id, sku=item.sku,
                                  available=avail["quantity_available"], requested=target)
        elif row is not None and row.status == "reserved":
            summary = get_movement_summary(tenant_id, row.id)
            if target < summary["quantity_dispatched"] or (target == 0 and summary["quantity_outstanding"] > 0):
                raise BundleError("quantity_below_dispatched", 409, inventory_item_id=item.id,
                                  quantity_dispatched=summary["quantity_dispatched"])
        rows[item.id] = (row, current, target)

    for item_id, (row, current, target) in rows.items():
        if row is None and target == 0:
            continue
        previous_status = row.status if row is not None else None
        if row is None:
            row = InventoryReservation(tenant_id=tenant_id, event_id=event_id, inventory_item_id=item_id,
                                       quantity=target, status="reserved")
            db.session.add(row)
            action = "created"
        elif target == 0:
            row.status = "cancelled"
            action = "cancelled"
        else:
            action = "reactivated" if previous_status in ("cancelled", "expired") else "updated"
            row.quantity, row.status, row.expires_at = target, "reserved", None
        db.session.flush()
        audit_reservation(tenant_id=tenant_id, reservation_id=row.id, action=f"bundle_{action}"[:30],
                          changed_by=user_id, previous_quantity=current if previous_status else None,
                          new_quantity=row.quantity, previous_status=previous_status, new_status=row.status)

    status_code = 200
    if record is None:
        record = InventoryBundleReservation(tenant_id=tenant_id, event_id=event_id, bundle_id=bundle.id,
                                            quantity=quantity, created_by=user_id)
        db.session.add(record)
        status_code = 201
    record.quantity = quantity
    record.status = "reserved" if quantity > 0 else "cancelled"
    db.session.flush()
    return record.to_dict(), status_code
