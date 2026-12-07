"""AGENDA-BOOKING-01: API del motor de disponibilidad y de las reglas de reserva de EasiAcc Agenda.

Solo consultas y configuración: no crea citas ni aparta horarios (eso llega en S5).
"""
from flask import Blueprint, g, jsonify, request

from app.extensions import db
from app.security import tenant_permission
from app.services import agenda_availability_service as availability
from app.services.branch_service import BranchError
from app.services.suite_service import require_app

bp = Blueprint("agenda_availability", __name__)


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


def _bool_arg(name, default):
    raw = request.args.get(name)
    if raw in (None, ""):
        return default
    if raw in ("1", "true"):
        return True
    if raw in ("0", "false"):
        return False
    raise BranchError("invalid_boolean", field=name)


@bp.get("/agenda/availability")
@tenant_permission("agenda.read")
@require_app("agenda")
def get_availability():
    try:
        raw_days = request.args.get("days", "1")
        if not raw_days.isdigit():
            raise BranchError("invalid_days", max=availability.MAX_AVAILABILITY_DAYS)
        result = availability.availability(
            g.tenant_id, branch_id=request.args.get("branch_id"), service_id=request.args.get("service_id"),
            variant_id=request.args.get("variant_id"), professional_id=request.args.get("professional_id"),
            date_from=request.args.get("from") or None, days=int(raw_days),
            apply_policy=_bool_arg("apply_policy", True), online_only=_bool_arg("online_only", False))
        return jsonify(result), 200
    except BranchError as exc:
        return _error(exc)


@bp.get("/agenda/settings/booking")
@tenant_permission("agenda.read")
@require_app("agenda")
def get_booking_settings():
    return jsonify(availability.get_settings(g.tenant_id)), 200


@bp.put("/agenda/settings/booking")
@tenant_permission("agenda.settings.manage")
@require_app("agenda")
def put_booking_settings():
    try:
        return jsonify(availability.save_settings(g.tenant_id, g.user.id, request.get_json(silent=True))), 200
    except BranchError as exc:
        return _error(exc)
