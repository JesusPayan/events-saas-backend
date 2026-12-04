"""AGENDA-CALENDAR-01: API del calendario de EasiAcc Agenda (vista, bloqueos y walk-ins).

Mover una cita en el calendario (arrastrar y soltar) usa ``POST /agenda/appointments/{id}/reschedule``.
Crear bloqueos y walk-ins corre en ``READ COMMITTED`` con los mismos bloqueos ordenados que las reservas.
"""
from flask import Blueprint, g, jsonify, request
from sqlalchemy.exc import OperationalError

from app.extensions import db
from app.security import tenant_permission
from app.services import agenda_booking_service as booking
from app.services import agenda_calendar_service as calendar
from app.services.api_idempotency import acquire_idempotency, complete_idempotency
from app.services.branch_service import BranchError
from app.services.suite_service import require_app

bp = Blueprint("agenda_calendar", __name__)


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


def _busy():
    db.session.rollback()
    return jsonify(error="booking_busy_retry"), 409


def _flag(name):
    raw = (request.args.get(name) or "").lower()
    if raw in ("", "false", "0"):
        return False
    if raw in ("true", "1"):
        return True
    raise BranchError("invalid_boolean", field=name)


@bp.get("/agenda/calendar")
@tenant_permission("agenda.read")
@require_app("agenda")
def calendar_view():
    try:
        return jsonify(calendar.calendar_view(
            g.tenant_id, branch_id=request.args.get("branch_id"), date_from=request.args.get("from") or None,
            date_to=request.args.get("to") or None, include_canceled=_flag("include_canceled"))), 200
    except BranchError as exc:
        return _error(exc)


@bp.get("/agenda/blocks")
@tenant_permission("agenda.read")
@require_app("agenda")
def list_blocks():
    try:
        return jsonify(calendar.list_blocks(g.tenant_id, branch_id=request.args.get("branch_id"),
                                            date_from=request.args.get("from") or None,
                                            date_to=request.args.get("to") or None)), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/blocks")
@tenant_permission("agenda.update")
@require_app("agenda")
def create_block():
    body = request.get_json(silent=True)
    actor_id = g.user.id
    booking.begin_read_committed()
    try:
        block, tz = calendar.create_block(g.tenant_id, actor_id, body)
        payload = calendar.serialize_block(block, tz)
        db.session.commit()
    except BranchError as exc:
        return _error(exc)
    except OperationalError:
        return _busy()
    return jsonify(payload), 201


@bp.delete("/agenda/blocks/<int:block_id>")
@tenant_permission("agenda.update")
@require_app("agenda")
def delete_block(block_id):
    actor_id = g.user.id
    try:
        calendar.delete_block(g.tenant_id, actor_id, block_id)
        db.session.commit()
    except BranchError as exc:
        return _error(exc)
    return "", 204


@bp.post("/agenda/appointments/walk-in")
@tenant_permission("agenda.create")
@require_app("agenda")
def create_walk_in():
    body = request.get_json(silent=True)
    actor_id = g.user.id
    booking.begin_read_committed()
    idem = acquire_idempotency(g.tenant_id, "agenda.appointment.walk_in", "agenda_appointments", body)
    if idem.error:
        db.session.rollback()
        return jsonify(error=idem.error), 409 if idem.error != "invalid_idempotency_key" else 400
    if idem.replay_status is not None:
        db.session.rollback()
        return jsonify(idem.replay_body), idem.replay_status
    try:
        appointment = booking.create_walk_in(g.tenant_id, actor_id, body)
        payload = booking.serialize_appointment(appointment, detail=True)
        complete_idempotency(idem.record, 201, payload)
        db.session.commit()
    except BranchError as exc:
        return _error(exc)
    except OperationalError:
        return _busy()
    return jsonify(payload), 201
