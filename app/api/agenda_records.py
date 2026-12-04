"""AGENDA-CALENDAR-02: citas recurrentes, perfil de cliente y exportación iCalendar de EasiAcc Agenda.

Crear una serie corre en ``READ COMMITTED`` con los mismos bloqueos ordenados que una reserva (ver
``agenda_booking_service``) y acepta ``Idempotency-Key``. Las descargas ``.ics`` requieren sesión (no hay feed público).
"""
from flask import Blueprint, Response, g, jsonify, request
from sqlalchemy.exc import OperationalError

from app.extensions import db
from app.security import tenant_permission
from app.services import agenda_booking_service as booking
from app.services import agenda_clients_service as clients
from app.services import agenda_ics_service as ics
from app.services import agenda_series_service as series_service
from app.services.api_idempotency import acquire_idempotency, complete_idempotency
from app.services.branch_service import BranchError
from app.services.suite_service import require_app

bp = Blueprint("agenda_records", __name__)


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


def _busy():
    db.session.rollback()
    return jsonify(error="booking_busy_retry"), 409


def _int_arg(name, required=False):
    raw = request.args.get(name)
    if raw in (None, ""):
        if required:
            raise BranchError("required_field", field=name)
        return None
    if not raw.isdigit():
        raise BranchError("invalid_id", field=name)
    return int(raw)


def _calendar(body, filename):
    response = Response(body, mimetype="text/calendar")
    response.headers["Content-Type"] = "text/calendar; charset=utf-8"
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.headers["Cache-Control"] = "no-store"
    return response


# ------------------------------------------------------------------------------------------- series

@bp.post("/agenda/appointments/recurring/preview")
@tenant_permission("agenda.create")
@require_app("agenda")
def preview_series():
    try:
        result = series_service.preview(g.tenant_id, request.get_json(silent=True))
        db.session.rollback()
        return jsonify(result), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/appointments/recurring")
@tenant_permission("agenda.create")
@require_app("agenda")
def create_series():
    body = request.get_json(silent=True)
    actor_id = g.user.id
    booking.begin_read_committed()
    idem = acquire_idempotency(g.tenant_id, "agenda.appointment.series", "agenda_appointment_series", body)
    if idem.error:
        db.session.rollback()
        return jsonify(error=idem.error), 409 if idem.error != "invalid_idempotency_key" else 400
    if idem.replay_status is not None:
        db.session.rollback()
        return jsonify(idem.replay_body), idem.replay_status
    try:
        series, created, skipped = series_service.create_series(g.tenant_id, actor_id, body)
        payload = series_service.serialize_series(series, created, skipped=skipped)
        complete_idempotency(idem.record, 201, payload)
        db.session.commit()
    except BranchError as exc:
        return _error(exc)
    except OperationalError:
        return _busy()
    return jsonify(payload), 201


@bp.get("/agenda/series/<int:series_id>")
@tenant_permission("agenda.read")
@require_app("agenda")
def get_series(series_id):
    try:
        series = series_service.get_series(g.tenant_id, series_id)
        return jsonify(series_service.serialize_series(
            series, series_service.series_appointments(g.tenant_id, series.id))), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/series/<int:series_id>/cancel")
@tenant_permission("agenda.cancel")
@require_app("agenda")
def cancel_series(series_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or set(body) - {"reason"}:
        return jsonify(error="invalid_fields"), 422
    try:
        series, appointments, canceled = series_service.cancel_series(g.tenant_id, series_id, g.user.id,
                                                                      body.get("reason"))
        payload = series_service.serialize_series(series, appointments)
        payload["canceled_ids"] = canceled
        db.session.commit()
        return jsonify(payload), 200
    except BranchError as exc:
        return _error(exc)
    except OperationalError:
        return _busy()


# ------------------------------------------------------------------------------------------- clientes

@bp.get("/agenda/clients/<int:client_id>")
@tenant_permission("agenda.customers.read")
@require_app("agenda")
def client_profile(client_id):
    try:
        return jsonify(clients.profile(g.tenant_id, client_id)), 200
    except BranchError as exc:
        return _error(exc)


@bp.patch("/agenda/clients/<int:client_id>")
@tenant_permission("agenda.customers.manage")
@require_app("agenda")
def update_client(client_id):
    try:
        clients.update_client(g.tenant_id, g.user.id, client_id, request.get_json(silent=True))
        db.session.commit()
        return jsonify(clients.profile(g.tenant_id, client_id)), 200
    except BranchError as exc:
        return _error(exc)


# ------------------------------------------------------------------------------------------- iCalendar

@bp.get("/agenda/appointments/<int:appointment_id>/ics")
@tenant_permission("agenda.read")
@require_app("agenda")
def appointment_ics(appointment_id):
    try:
        return _calendar(ics.appointment_ics(g.tenant_id, appointment_id), f"cita-{appointment_id}.ics")
    except BranchError as exc:
        return _error(exc)


@bp.get("/agenda/calendar.ics")
@tenant_permission("agenda.read")
@require_app("agenda")
def calendar_ics():
    try:
        raw = (request.args.get("include_canceled") or "").lower()
        if raw not in ("", "true", "false", "1", "0"):
            raise BranchError("invalid_boolean", field="include_canceled")
        body, branch = ics.range_ics(
            g.tenant_id, branch_id=_int_arg("branch_id", required=True), date_from=request.args.get("from"),
            date_to=request.args.get("to"), professional_id=_int_arg("professional_id"),
            include_canceled=raw in ("true", "1"))
        return _calendar(body, f"agenda-{branch.slug}-{request.args.get('from')}.ics")
    except BranchError as exc:
        return _error(exc)
