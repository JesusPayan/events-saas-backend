"""INV-ADV-01: API de paquetes de inventario y su reserva por evento."""
from flask import Blueprint, g, jsonify, request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.event import Event
from app.security import tenant_permission
from app.services import inventory_bundles as svc
from app.services.api_idempotency import acquire_idempotency, complete_idempotency
from app.api.inventory_reservations import idempotency_error_response, parse_datetime

bp = Blueprint("inventory_bundles", __name__)


def _error(exc: svc.BundleError):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


@bp.get("/inventory/bundles")
@tenant_permission("inventory.read")
def list_bundles():
    include_inactive = request.args.get("include_inactive") in ("1", "true")
    return jsonify(items=svc.list_bundles(g.tenant_id, include_inactive=include_inactive,
                                          search=request.args.get("search"))), 200


@bp.post("/inventory/bundles")
@tenant_permission("inventory.create")
def create_bundle():
    try:
        return jsonify(svc.create_bundle(g.tenant_id, request.get_json(silent=True))), 201
    except svc.BundleError as exc:
        return _error(exc)
    except IntegrityError:
        db.session.rollback()
        return jsonify(error="duplicate_code"), 409


@bp.get("/inventory/bundles/<int:bundle_id>")
@tenant_permission("inventory.read")
def get_bundle(bundle_id):
    bundle = svc.get_bundle(g.tenant_id, bundle_id)
    if bundle is None:
        return jsonify(error="bundle_not_found"), 404
    return jsonify(svc.serialize(g.tenant_id, bundle)), 200


@bp.patch("/inventory/bundles/<int:bundle_id>")
@tenant_permission("inventory.update")
def update_bundle(bundle_id):
    try:
        return jsonify(svc.update_bundle(g.tenant_id, bundle_id, request.get_json(silent=True))), 200
    except svc.BundleError as exc:
        return _error(exc)
    except IntegrityError:
        db.session.rollback()
        return jsonify(error="duplicate_code"), 409


@bp.get("/inventory/bundles/<int:bundle_id>/availability")
@tenant_permission("inventory.read")
def bundle_availability(bundle_id):
    bundle = svc.get_bundle(g.tenant_id, bundle_id)
    if bundle is None:
        return jsonify(error="bundle_not_found"), 404
    exclude = None
    if request.args.get("event_id"):
        try:
            event_id = int(request.args["event_id"])
        except ValueError:
            return jsonify(error="invalid_event_id"), 400
        event = db.session.scalar(select(Event).where(Event.id == event_id, Event.tenant_id == g.tenant_id))
        if event is None:
            return jsonify(error="event_not_found"), 404
        starts_at, ends_at, exclude = event.starts_at, event.ends_at, event.id
    else:
        starts_at = parse_datetime(request.args.get("starts_at"))
        ends_at = parse_datetime(request.args.get("ends_at"))
    if starts_at is None or ends_at is None or ends_at <= starts_at:
        return jsonify(error="invalid_date_range"), 400
    result = svc.bundle_availability(g.tenant_id, bundle, starts_at, ends_at, exclude_event_id=exclude)
    db.session.rollback()  # libera los bloqueos de lectura
    return jsonify(result), 200


@bp.get("/events/<int:event_id>/bundle-reservations")
@tenant_permission("inventory.read")
def list_event_bundles(event_id):
    if db.session.scalar(select(Event.id).where(Event.id == event_id, Event.tenant_id == g.tenant_id)) is None:
        return jsonify(error="event_not_found"), 404
    return jsonify(items=svc.list_event_bundle_reservations(g.tenant_id, event_id)), 200


def _set(event_id, bundle_id, quantity, operation):
    try:
        idempotency = acquire_idempotency(
            tenant_id=g.tenant_id, operation=operation,
            resource=f"event:{event_id}:bundle:{bundle_id}",
            payload={"event_id": event_id, "bundle_id": bundle_id, "quantity": quantity})
        if idempotency.error:
            return idempotency_error_response(idempotency)
        if idempotency.replay_status is not None:
            body, status = idempotency.replay_body, idempotency.replay_status
            db.session.rollback()
            return jsonify(body), status
        body, status = svc.set_bundle_reservation(g.tenant_id, event_id, bundle_id, quantity, g.user.id)
        complete_idempotency(idempotency.record, status, body)
        db.session.commit()
        return jsonify(body), status
    except svc.BundleError as exc:
        return _error(exc)
    except IntegrityError:
        db.session.rollback()
        return jsonify(error="reservation_conflict"), 409
    except Exception:
        db.session.rollback()
        raise


@bp.post("/events/<int:event_id>/bundle-reservations")
@tenant_permission("inventory.create")
def reserve_bundle(event_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="invalid_json"), 400
    bundle_id, quantity = data.get("bundle_id"), data.get("quantity")
    if type(bundle_id) is not int or bundle_id <= 0 or type(quantity) is not int or quantity <= 0:
        return jsonify(error="invalid_payload"), 400
    return _set(event_id, bundle_id, quantity, "bundle_reservation.upsert")


@bp.patch("/events/<int:event_id>/bundle-reservations/<int:bundle_id>/cancel")
@tenant_permission("inventory.update")
def cancel_bundle(event_id, bundle_id):
    return _set(event_id, bundle_id, 0, "bundle_reservation.cancel")
