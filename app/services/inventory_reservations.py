
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_, select, func

from app.extensions import db
from app.models.event import Event
from app.models.inventory_item import InventoryItem
from app.models.inventory_reservation import InventoryReservation


BLOCKING_STATUSES = ("reserved",)
# INV-ADV-02: un apartado temporal bloquea existencias solo mientras no vence.
HOLD_STATUS = "held"
HOLD_MIN_MINUTES = 15
HOLD_MAX_MINUTES = 7 * 24 * 60
MAX_BUFFER_MINUTES = 7 * 24 * 60


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def blocking_condition(now=None):
    """Reservas confirmadas o apartados vigentes."""
    now = now or utc_now()
    return or_(
        InventoryReservation.status.in_(BLOCKING_STATUSES),
        and_(InventoryReservation.status == HOLD_STATUS, InventoryReservation.expires_at > now),
    )


def validate_date_range(starts_at, ends_at):
    if starts_at is None or ends_at is None:
        raise ValueError("date_range_required")

    if ends_at <= starts_at:
        raise ValueError("invalid_date_range")

def get_reserved_quantity(
    tenant_id,
    item_id,
    starts_at,
    ends_at,
    exclude_event_id=None,
    buffer_minutes=0,
    exclude_reservation_id=None,
):
    """
    Calcula las unidades reservadas mediante una
    lectura actual con bloqueo en MySQL/InnoDB.

    Debe ejecutarse dentro de la misma transacción
    que mantiene bloqueado InventoryItem.

    INV-ADV-02: el artículo está ocupado de (inicio − preparación) a (fin + limpieza) en
    cada evento, así que dos eventos chocan si sus horarios quedan a menos de
    preparación + limpieza (``buffer_minutes``) uno del otro.
    """

    validate_date_range(starts_at, ends_at)
    gap = timedelta(minutes=max(int(buffer_minutes or 0), 0))

    query = (
        select(InventoryReservation.quantity)
        .join(
            Event,
            Event.id == InventoryReservation.event_id,
        )
        .where(
            InventoryReservation.tenant_id == tenant_id,
            Event.tenant_id == tenant_id,
            InventoryReservation.inventory_item_id == item_id,
            blocking_condition(),
            Event.status != "cancelled",
            Event.starts_at < ends_at + gap,
            Event.ends_at > starts_at - gap,
        )
    )

    if exclude_reservation_id is not None:
        query = query.where(
            InventoryReservation.id != exclude_reservation_id
        )

    if exclude_event_id is not None:
        query = query.where(
            InventoryReservation.event_id != exclude_event_id
        )

    quantities = db.session.scalars(
        query.with_for_update()
    ).all()

    return sum(
        int(quantity)
        for quantity in quantities
    )

def get_availability(
    tenant_id,
    item_id,
    starts_at,
    ends_at,
    exclude_event_id=None,
    exclude_reservation_id=None,
):
    validate_date_range(starts_at, ends_at)

    item = db.session.scalar(
        select(InventoryItem).where(
            InventoryItem.id == item_id,
            InventoryItem.tenant_id == tenant_id
        )
    )

    if item is None:
        return None

    reserved = get_reserved_quantity(
        tenant_id=tenant_id,
        item_id=item_id,
        starts_at=starts_at,
        ends_at=ends_at,
        exclude_event_id=exclude_event_id,
        buffer_minutes=item_buffer_minutes(item),
        exclude_reservation_id=exclude_reservation_id,
    )

    total = int(item.quantity_total or 0)
    unavailable = int(item.quantity_unavailable or 0)

    # Inventario utilizable físicamente.
    rentable = max(total - unavailable, 0)

    # Disponibilidad para el periodo solicitado.
    available = max(rentable - reserved, 0)

    return {
        "inventory_item_id": item.id,
        "sku": item.sku,
        "name": item.name,
        "is_active": item.is_active,
        "quantity_total": total,
        "quantity_unavailable": unavailable,
        "quantity_rentable": rentable,
        "quantity_reserved": reserved,
        "quantity_available": available,
        "inventory_shortage": max(reserved - rentable, 0),
        "prep_minutes": int(item.prep_minutes or 0),
        "cleanup_minutes": int(item.cleanup_minutes or 0),
    }


def item_buffer_minutes(item):
    return int(item.prep_minutes or 0) + int(item.cleanup_minutes or 0)


def expire_holds(now=None):
    """Marca como ``expired`` los apartados cuyo plazo terminó (tarea programada).

    Es solo limpieza: un apartado vencido deja de bloquear existencias en cuanto vence,
    aunque esta tarea no se haya ejecutado. Devuelve cuántos apartados se marcaron.
    """
    now = now or utc_now()
    rows = db.session.scalars(
        select(InventoryReservation).where(
            InventoryReservation.status == HOLD_STATUS,
            InventoryReservation.expires_at <= now,
        ).with_for_update(skip_locked=True)
    ).all()
    for reservation in rows:
        reservation.status = "expired"
    db.session.commit()
    return len(rows)
