"""PAY-02: calendario de pagos de contratos y plazos próximos de la empresa."""
from flask import Blueprint, g, jsonify, request

from app.extensions import db
from app.security import tenant_permission
from app.services import payment_schedule_service as svc

bp = Blueprint("payment_schedules", __name__)


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code), exc.status


@bp.get("/contracts/<int:contract_id>/payment-schedule")
@tenant_permission("contracts.read")
def get_schedule(contract_id):
    try:
        return jsonify(svc.get_schedule(g.tenant_id, contract_id)), 200
    except svc.ScheduleError as exc:
        return _error(exc)


@bp.put("/contracts/<int:contract_id>/payment-schedule")
@tenant_permission("contracts.update")
def save_schedule(contract_id):
    try:
        return jsonify(svc.save_schedule(g.tenant_id, contract_id, g.user.id, request.get_json(silent=True))), 200
    except svc.ScheduleError as exc:
        return _error(exc)


@bp.get("/payments/installments/upcoming")
@tenant_permission("contracts.read")
def upcoming():
    raw = request.args.get("days", "14")
    if not raw.isdigit() or not 1 <= int(raw) <= 90:
        return jsonify(error="invalid_days"), 422
    return jsonify(svc.upcoming(g.tenant_id, int(raw))), 200
