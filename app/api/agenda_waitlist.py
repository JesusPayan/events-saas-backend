"""AGENDA-WAITLIST-01: API de la lista de espera de EasiAcc Agenda (panel)."""
from flask import Blueprint, g, jsonify, request
from sqlalchemy.exc import OperationalError

from app.extensions import db
from app.security import tenant_permission
from app.services import agenda_booking_service as booking
from app.services import agenda_waitlist_service as waitlist
from app.services.api_idempotency import acquire_idempotency, complete_idempotency
from app.services.branch_service import BranchError
from app.services.suite_service import require_app

bp = Blueprint("agenda_waitlist", __name__)


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


def _int_arg(name):
    raw = request.args.get(name)
    if raw in (None, ""):
        return None
    if not raw.isdigit():
        raise BranchError("invalid_id", field=name)
    return int(raw)


def _body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


@bp.get("/agenda/waitlist")
@tenant_permission("agenda.read")
@require_app("agenda")
def list_entries():
    try:
        return jsonify(waitlist.list_entries(
            g.tenant_id, status=request.args.get("status") or None, branch_id=_int_arg("branch_id"),
            service_id=_int_arg("service_id"), client_id=_int_arg("client_id"), q=request.args.get("q"))), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/waitlist")
@tenant_permission("agenda.create")
@require_app("agenda")
def create_entry():
    try:
        entry = waitlist.create(g.tenant_id, g.user.id, request.get_json(silent=True))
        payload = waitlist.serialize(entry)
        db.session.commit()
        return jsonify(payload), 201
    except BranchError as exc:
        return _error(exc)


@bp.get("/agenda/waitlist/<int:entry_id>")
@tenant_permission("agenda.read")
@require_app("agenda")
def get_entry(entry_id):
    try:
        return jsonify(waitlist.serialize(waitlist.get_entry(g.tenant_id, entry_id))), 200
    except BranchError as exc:
        return _error(exc)


@bp.patch("/agenda/waitlist/<int:entry_id>")
@tenant_permission("agenda.update")
@require_app("agenda")
def update_entry(entry_id):
    try:
        entry = waitlist.update(g.tenant_id, g.user.id, entry_id, request.get_json(silent=True))
        payload = waitlist.serialize(entry)
        db.session.commit()
        return jsonify(payload), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/waitlist/<int:entry_id>/contacted")
@tenant_permission("agenda.update")
@require_app("agenda")
def contacted(entry_id):
    body = _body()
    if body is None or body:
        return jsonify(error="invalid_fields"), 422
    try:
        entry = waitlist.mark_contacted(g.tenant_id, g.user.id, entry_id)
        payload = waitlist.serialize(entry)
        db.session.commit()
        return jsonify(payload), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/waitlist/<int:entry_id>/cancel")
@tenant_permission("agenda.update")
@require_app("agenda")
def cancel(entry_id):
    body = _body()
    if body is None or set(body) - {"reason"}:
        return jsonify(error="invalid_fields"), 422
    try:
        entry = waitlist.cancel(g.tenant_id, g.user.id, entry_id, body.get("reason"))
        payload = waitlist.serialize(entry)
        db.session.commit()
        return jsonify(payload), 200
    except BranchError as exc:
        return _error(exc)


@bp.get("/agenda/waitlist/<int:entry_id>/matches")
@tenant_permission("agenda.read")
@require_app("agenda")
def matches(entry_id):
    try:
        return jsonify(waitlist.matches(g.tenant_id, entry_id, date_from=request.args.get("from") or None)), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/waitlist/<int:entry_id>/book")
@tenant_permission("agenda.create")
@require_app("agenda")
def book(entry_id):
    body = request.get_json(silent=True)
    actor_id = g.user.id
    booking.begin_read_committed()
    idem = acquire_idempotency(g.tenant_id, "agenda.waitlist.book", f"agenda_waitlist_entries/{entry_id}", body)
    if idem.error:
        db.session.rollback()
        return jsonify(error=idem.error), 409 if idem.error != "invalid_idempotency_key" else 400
    if idem.replay_status is not None:
        db.session.rollback()
        return jsonify(idem.replay_body), idem.replay_status
    try:
        entry, appointment = waitlist.book(g.tenant_id, actor_id, entry_id, body)
        payload = {"entry": waitlist.serialize(entry),
                   "appointment": booking.serialize_appointment(appointment, detail=True)}
        complete_idempotency(idem.record, 201, payload)
        db.session.commit()
    except BranchError as exc:
        return _error(exc)
    except OperationalError:
        db.session.rollback()
        return jsonify(error="booking_busy_retry"), 409
    return jsonify(payload), 201


@bp.get("/agenda/appointments/<int:appointment_id>/waitlist-candidates")
@tenant_permission("agenda.read")
@require_app("agenda")
def candidates(appointment_id):
    try:
        return jsonify(waitlist.candidates(g.tenant_id, appointment_id)), 200
    except BranchError as exc:
        return _error(exc)
