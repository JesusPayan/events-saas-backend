"""AGENDA-BOOKING-02: API de citas de EasiAcc Agenda (reservar, consultar, cambiar estado, cancelar, reprogramar).

Crear y reprogramar corren en una transacción ``READ COMMITTED`` con bloqueos ordenados (ver
``agenda_booking_service``). ``POST /agenda/appointments`` acepta ``Idempotency-Key``.
"""
from flask import Blueprint, g, jsonify, request
from sqlalchemy.exc import OperationalError

from app.extensions import db
from app.security import tenant_permission
from app.services import agenda_booking_service as booking
from app.services.api_idempotency import acquire_idempotency, complete_idempotency
from app.services.branch_service import BranchError
from app.services.suite_service import require_app

bp = Blueprint("agenda_appointments", __name__)


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


def _busy():
    # Espera de bloqueo agotada o interbloqueo detectado por MySQL: nada se guardó; se puede reintentar.
    db.session.rollback()
    return jsonify(error="booking_busy_retry"), 409


def _int_arg(name):
    raw = request.args.get(name)
    if raw in (None, ""):
        return None
    if not raw.isdigit():
        raise BranchError("invalid_id", field=name)
    return int(raw)


@bp.get("/agenda/appointments")
@tenant_permission("agenda.read")
@require_app("agenda")
def list_appointments():
    try:
        statuses = [s for s in (request.args.get("status") or "").split(",") if s]
        return jsonify(booking.list_appointments(
            g.tenant_id, date_from=request.args.get("from") or None, date_to=request.args.get("to") or None,
            branch_id=_int_arg("branch_id"), professional_id=_int_arg("professional_id"),
            client_id=_int_arg("client_id"), service_id=_int_arg("service_id"), statuses=statuses,
            q=request.args.get("q"))), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/appointments")
@tenant_permission("agenda.create")
@require_app("agenda")
def create_appointment():
    body = request.get_json(silent=True)
    actor_id = g.user.id
    booking.begin_read_committed()
    idem = acquire_idempotency(g.tenant_id, "agenda.appointment.create", "agenda_appointments", body)
    if idem.error:
        db.session.rollback()
        return jsonify(error=idem.error), 409 if idem.error != "invalid_idempotency_key" else 400
    if idem.replay_status is not None:
        db.session.rollback()
        return jsonify(idem.replay_body), idem.replay_status
    try:
        appointment = booking.create_appointment(g.tenant_id, actor_id, body)
        payload = booking.serialize_appointment(appointment, detail=True)
        complete_idempotency(idem.record, 201, payload)
        db.session.commit()
    except BranchError as exc:
        return _error(exc)
    except OperationalError:
        return _busy()
    return jsonify(payload), 201


@bp.get("/agenda/appointments/<int:appointment_id>")
@tenant_permission("agenda.read")
@require_app("agenda")
def get_appointment(appointment_id):
    try:
        return jsonify(booking.serialize_appointment(booking.get_appointment(g.tenant_id, appointment_id),
                                                     detail=True)), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/appointments/<int:appointment_id>/status")
@tenant_permission("agenda.update")
@require_app("agenda")
def change_status(appointment_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or set(body) - {"status", "reason"}:
        return jsonify(error="invalid_fields"), 422
    if body.get("status") == "canceled":
        return jsonify(error="use_cancel_endpoint"), 422
    try:
        appointment = booking.change_status(g.tenant_id, appointment_id, g.user.id, body.get("status"),
                                            reason=body.get("reason"))
        payload = booking.serialize_appointment(appointment, detail=True)
        db.session.commit()
        return jsonify(payload), 200
    except BranchError as exc:
        return _error(exc)
    except OperationalError:
        return _busy()


@bp.post("/agenda/appointments/<int:appointment_id>/cancel")
@tenant_permission("agenda.cancel")
@require_app("agenda")
def cancel(appointment_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or set(body) - {"reason"}:
        return jsonify(error="invalid_fields"), 422
    try:
        appointment = booking.change_status(g.tenant_id, appointment_id, g.user.id, "canceled",
                                            reason=body.get("reason"))
        payload = booking.serialize_appointment(appointment, detail=True)
        db.session.commit()
        return jsonify(payload), 200
    except BranchError as exc:
        return _error(exc)
    except OperationalError:
        return _busy()


@bp.post("/agenda/appointments/<int:appointment_id>/reschedule")
@tenant_permission("agenda.reschedule")
@require_app("agenda")
def reschedule(appointment_id):
    body = request.get_json(silent=True)
    actor_id = g.user.id
    booking.begin_read_committed()
    try:
        appointment = booking.reschedule(g.tenant_id, appointment_id, actor_id, body)
        payload = booking.serialize_appointment(appointment, detail=True)
        db.session.commit()
        return jsonify(payload), 200
    except BranchError as exc:
        return _error(exc)
    except OperationalError:
        return _busy()


@bp.get("/agenda/clients")
@tenant_permission("agenda.customers.read")
@require_app("agenda")
def search_clients():
    return jsonify(items=booking.search_clients(g.tenant_id, request.args.get("q"))), 200
