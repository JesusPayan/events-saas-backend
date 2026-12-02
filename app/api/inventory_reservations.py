
from datetime import datetime, timedelta, timezone

from flask import Blueprint, request, jsonify, g
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.event import Event
from app.models.inventory_item import InventoryItem
from app.models.inventory_reservation import InventoryReservation
from app.security import tenant_permission
from app.services.api_idempotency import (
    acquire_idempotency,
    complete_idempotency,
)
from app.services.inventory_reservation_audit import (
    audit_reservation,
)

from app.services.inventory_reservations import (
    HOLD_MAX_MINUTES,
    HOLD_MIN_MINUTES,
    HOLD_STATUS,
    get_availability,
    utc_now,
)

from app.services.inventory_movements import (
    get_movement_summary
)


bp = Blueprint("inventory_reservations", __name__)


# ==================================================
# UTILIDADES
# ==================================================

def parse_datetime(value):
    if not isinstance(value, str):
        return None

    try:
        parsed = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

        if parsed.tzinfo is None:
            return None

        return parsed.astimezone(
            timezone.utc
        ).replace(tzinfo=None)

    except ValueError:
        return None


# ==================================================
# DISPONIBILIDAD
# ==================================================

@bp.get("/inventory/availability")
@tenant_permission("inventory.read")
def availability():

    try:
        item_id = int(
            request.args.get("item_id", "")
        )
    except (TypeError, ValueError):
        return jsonify(error="invalid_item_id"), 400

    if item_id <= 0:
        return jsonify(error="invalid_item_id"), 400

    starts_at = parse_datetime(
        request.args.get("starts_at")
    )

    ends_at = parse_datetime(
        request.args.get("ends_at")
    )

    if (
        starts_at is None
        or ends_at is None
        or ends_at <= starts_at
    ):
        return jsonify(
            error="invalid_date_range"
        ), 400

    result = get_availability(
        g.tenant_id,
        item_id,
        starts_at,
        ends_at
    )

    if result is None:
        return jsonify(
            error="item_not_found"
        ), 404

    return jsonify(result), 200


# ==================================================
# LISTAR RESERVACIONES
# ==================================================

@bp.get("/events/<int:event_id>/reservations")
@tenant_permission("inventory.read")
def list_reservations(event_id):

    event = db.session.scalar(
        select(Event).where(
            Event.id == event_id,
            Event.tenant_id == g.tenant_id
        )
    )

    if event is None:
        return jsonify(
            error="event_not_found"
        ), 404

    reservations = db.session.scalars(
        select(InventoryReservation).where(
            InventoryReservation.event_id == event_id,
            InventoryReservation.tenant_id == g.tenant_id
        )
    ).all()

    return jsonify([
        reservation.to_dict()
        for reservation in reservations
    ]), 200


# ==================================================
# UTILIDADES DE IDEMPOTENCIA
# ==================================================

def idempotency_error_response(result):
    if result.error == "invalid_idempotency_key":
        status = 400
    elif result.error == "idempotency_retry_required":
        status = 503
    else:
        status = 409
    db.session.rollback()
    return jsonify(error=result.error), status


# ==================================================
# CREAR / ACTUALIZAR RESERVACIÓN
# ==================================================

@bp.post("/events/<int:event_id>/reservations")
@tenant_permission("inventory.create")
def create_reservation(event_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="invalid_json"), 400

    item_id = data.get("inventory_item_id")
    quantity = data.get("quantity")
    if (
        type(item_id) is not int
        or type(quantity) is not int
        or item_id <= 0
        or quantity <= 0
    ):
        return jsonify(error="invalid_payload"), 400

    # INV-ADV-02: apartado temporal opcional (minutos). Sin el campo, la reserva queda confirmada.
    hold_minutes = data.get("hold_minutes")
    if hold_minutes is not None and (
        type(hold_minutes) is not int
        or not HOLD_MIN_MINUTES <= hold_minutes <= HOLD_MAX_MINUTES
    ):
        return jsonify(
            error="invalid_hold_minutes",
            min=HOLD_MIN_MINUTES,
            max=HOLD_MAX_MINUTES,
        ), 400

    try:
        idempotency = acquire_idempotency(
            tenant_id=g.tenant_id,
            operation="reservation.upsert",
            resource=f"event:{event_id}:item:{item_id}",
            payload={
                "event_id": event_id,
                "inventory_item_id": item_id,
                "quantity": quantity,
                **({"hold_minutes": hold_minutes} if hold_minutes is not None else {}),
            },
        )
        if idempotency.error:
            return idempotency_error_response(idempotency)
        if idempotency.replay_status is not None:
            body = idempotency.replay_body
            status = idempotency.replay_status
            db.session.rollback()
            return jsonify(body), status

        # Bloquear el artículo antes de consultar disponibilidad.
        item = db.session.scalar(
            select(InventoryItem)
            .where(
                InventoryItem.id == item_id,
                InventoryItem.tenant_id == g.tenant_id,
            )
            .with_for_update()
        )
        if item is None:
            db.session.rollback()
            return jsonify(error="item_not_found"), 404
        if not item.is_active:
            db.session.rollback()
            return jsonify(error="item_inactive"), 409

        event = db.session.scalar(
            select(Event).where(
                Event.id == event_id,
                Event.tenant_id == g.tenant_id,
            )
        )
        if event is None:
            db.session.rollback()
            return jsonify(error="event_not_found"), 404
        if event.status in ("cancelled", "completed"):
            db.session.rollback()
            return jsonify(error="event_not_reservable"), 409

        existing = db.session.scalar(
            select(InventoryReservation)
            .where(
                InventoryReservation.tenant_id == g.tenant_id,
                InventoryReservation.event_id == event_id,
                InventoryReservation.inventory_item_id == item_id,
            )
            .with_for_update()
        )

        availability = get_availability(
            g.tenant_id,
            item_id,
            event.starts_at,
            event.ends_at,
            exclude_event_id=event_id,
        )
        if availability is None:
            db.session.rollback()
            return jsonify(error="item_not_found"), 404
        if quantity > availability["quantity_available"]:
            db.session.rollback()
            return jsonify(
                error="insufficient_inventory",
                available=availability["quantity_available"],
                requested=quantity,
            ), 409

        previous_quantity = existing.quantity if existing is not None else None
        previous_status = existing.status if existing is not None else None

        # Un apartado no puede rebajar una reserva ya confirmada.
        if hold_minutes is not None and previous_status == "reserved":
            db.session.rollback()
            return jsonify(error="reservation_already_confirmed"), 409
        new_status = HOLD_STATUS if hold_minutes is not None else "reserved"
        expires_at = (
            utc_now() + timedelta(minutes=hold_minutes)
            if hold_minutes is not None else None
        )

        if existing is not None:
            summary = get_movement_summary(g.tenant_id, existing.id)
            dispatched = summary["quantity_dispatched"]
            returned = summary["quantity_returned"]
            outstanding = summary["quantity_administrative_outstanding"]

            if quantity < dispatched:
                db.session.rollback()
                return jsonify(
                    error="quantity_below_dispatched",
                    quantity_dispatched=dispatched,
                    quantity_requested=quantity,
                ), 409

            if (
                existing.status in ("cancelled", "expired")
                and (dispatched > 0 or returned > 0 or outstanding > 0)
            ):
                db.session.rollback()
                return jsonify(error="reservation_has_movements"), 409

            existing.quantity = quantity
            existing.status = new_status
            existing.expires_at = expires_at
            reservation = existing
            status_code = 200
        else:
            reservation = InventoryReservation(
                tenant_id=g.tenant_id,
                event_id=event_id,
                inventory_item_id=item_id,
                quantity=quantity,
                status=new_status,
                expires_at=expires_at,
            )
            db.session.add(reservation)
            status_code = 201

        # Obtener el ID de la reserva antes de crear su auditoría.
        db.session.flush()
        body = reservation.to_dict()

        changed = (
            existing is None
            or previous_quantity != reservation.quantity
            or previous_status != reservation.status
        )
        if changed:
            action = (
                ("held" if new_status == HOLD_STATUS else "created") if existing is None
                else "held" if new_status == HOLD_STATUS
                else "hold_confirmed" if previous_status == HOLD_STATUS
                else "reactivated" if previous_status in ("cancelled", "expired")
                else "updated"
            )
            audit_reservation(
                tenant_id=g.tenant_id,
                reservation_id=reservation.id,
                action=action,
                changed_by=g.user.id,
                previous_quantity=previous_quantity,
                new_quantity=reservation.quantity,
                previous_status=previous_status,
                new_status=reservation.status,
            )

        complete_idempotency(idempotency.record, status_code, body)
        # Reserva, auditoría y respuesta idempotente: un solo COMMIT.
        db.session.commit()
        return jsonify(body), status_code

    except IntegrityError:
        db.session.rollback()
        return jsonify(
            error="reservation_conflict",
            message=(
                "No fue posible guardar la reservación "
                "debido a un conflicto de integridad."
            ),
        ), 409
    except Exception:
        db.session.rollback()
        raise


# ==================================================
# CANCELAR RESERVACIÓN
# ==================================================

@bp.patch(
    "/events/<int:event_id>/reservations/"
    "<int:reservation_id>/cancel"
)
@tenant_permission("inventory.update")
def cancel_reservation(event_id, reservation_id):
    try:
        idempotency = acquire_idempotency(
            tenant_id=g.tenant_id,
            operation="reservation.cancel",
            resource=f"event:{event_id}:reservation:{reservation_id}",
            payload={
                "event_id": event_id,
                "reservation_id": reservation_id,
            },
        )
        if idempotency.error:
            return idempotency_error_response(idempotency)
        if idempotency.replay_status is not None:
            body = idempotency.replay_body
            status = idempotency.replay_status
            db.session.rollback()
            return jsonify(body), status

        reservation = db.session.scalar(
            select(InventoryReservation).where(
                InventoryReservation.id == reservation_id,
                InventoryReservation.event_id == event_id,
                InventoryReservation.tenant_id == g.tenant_id,
            )
        )
        if reservation is None:
            db.session.rollback()
            return jsonify(error="reservation_not_found"), 404

        item = db.session.scalar(
            select(InventoryItem)
            .where(
                InventoryItem.id == reservation.inventory_item_id,
                InventoryItem.tenant_id == g.tenant_id,
            )
            .with_for_update()
        )
        if item is None:
            db.session.rollback()
            return jsonify(error="item_not_found"), 404

        reservation = db.session.scalar(
            select(InventoryReservation)
            .where(
                InventoryReservation.id == reservation_id,
                InventoryReservation.event_id == event_id,
                InventoryReservation.tenant_id == g.tenant_id,
                InventoryReservation.inventory_item_id == item.id,
            )
            .with_for_update()
        )
        if reservation is None:
            db.session.rollback()
            return jsonify(error="reservation_not_found"), 404
        if reservation.status == "cancelled":
            db.session.rollback()
            return jsonify(error="already_cancelled"), 409

        summary = get_movement_summary(g.tenant_id, reservation.id)
        outstanding = summary["quantity_outstanding"]
        if outstanding > 0:
            db.session.rollback()
            return jsonify(
                error="pending_returns",
                message=(
                    "No es posible cancelar la reservación "
                    "porque existen artículos pendientes de devolución."
                ),
                quantity_outstanding=outstanding,
            ), 409

        previous_quantity = reservation.quantity
        previous_status = reservation.status
        reservation.status = "cancelled"
        db.session.flush()
        body = reservation.to_dict()

        audit_reservation(
            tenant_id=g.tenant_id,
            reservation_id=reservation.id,
            action="cancelled",
            changed_by=g.user.id,
            previous_quantity=previous_quantity,
            new_quantity=reservation.quantity,
            previous_status=previous_status,
            new_status=reservation.status,
        )
        complete_idempotency(idempotency.record, 200, body)
        db.session.commit()
        return jsonify(body), 200

    except Exception:
        db.session.rollback()
        raise


# ==================================================
# CONFIRMAR APARTADO TEMPORAL (INV-ADV-02)
# ==================================================

@bp.patch(
    "/events/<int:event_id>/reservations/"
    "<int:reservation_id>/confirm"
)
@tenant_permission("inventory.create")
def confirm_hold(event_id, reservation_id):
    try:
        idempotency = acquire_idempotency(
            tenant_id=g.tenant_id,
            operation="reservation.confirm",
            resource=f"event:{event_id}:reservation:{reservation_id}",
            payload={"event_id": event_id, "reservation_id": reservation_id},
        )
        if idempotency.error:
            return idempotency_error_response(idempotency)
        if idempotency.replay_status is not None:
            body = idempotency.replay_body
            status = idempotency.replay_status
            db.session.rollback()
            return jsonify(body), status

        reservation = db.session.scalar(
            select(InventoryReservation).where(
                InventoryReservation.id == reservation_id,
                InventoryReservation.event_id == event_id,
                InventoryReservation.tenant_id == g.tenant_id,
            )
        )
        if reservation is None:
            db.session.rollback()
            return jsonify(error="reservation_not_found"), 404

        # Mismo orden de bloqueo que al reservar: primero el artículo.
        item = db.session.scalar(
            select(InventoryItem).where(
                InventoryItem.id == reservation.inventory_item_id,
                InventoryItem.tenant_id == g.tenant_id,
            ).with_for_update()
        )
        reservation = db.session.scalar(
            select(InventoryReservation).where(
                InventoryReservation.id == reservation_id,
                InventoryReservation.tenant_id == g.tenant_id,
            ).with_for_update()
        )
        if reservation.status != HOLD_STATUS:
            db.session.rollback()
            return jsonify(error="reservation_not_held", status=reservation.status), 409
        if reservation.expires_at is None or reservation.expires_at <= utc_now():
            db.session.rollback()
            return jsonify(error="hold_expired"), 409

        event = db.session.scalar(
            select(Event).where(Event.id == event_id, Event.tenant_id == g.tenant_id)
        )
        if event is None or event.status in ("cancelled", "completed"):
            db.session.rollback()
            return jsonify(error="event_not_reservable"), 409
        if not item.is_active:
            db.session.rollback()
            return jsonify(error="item_inactive"), 409

        availability = get_availability(
            g.tenant_id, item.id, event.starts_at, event.ends_at, exclude_event_id=event_id,
        )
        if reservation.quantity > availability["quantity_available"]:
            db.session.rollback()
            return jsonify(
                error="insufficient_inventory",
                available=availability["quantity_available"],
                requested=reservation.quantity,
            ), 409

        reservation.status = "reserved"
        reservation.expires_at = None
        db.session.flush()
        body = reservation.to_dict()
        audit_reservation(
            tenant_id=g.tenant_id,
            reservation_id=reservation.id,
            action="hold_confirmed",
            changed_by=g.user.id,
            previous_quantity=reservation.quantity,
            new_quantity=reservation.quantity,
            previous_status=HOLD_STATUS,
            new_status="reserved",
        )
        complete_idempotency(idempotency.record, 200, body)
        db.session.commit()
        return jsonify(body), 200

    except Exception:
        db.session.rollback()
        raise
