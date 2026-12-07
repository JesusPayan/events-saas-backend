"""AGENDA-COMMISSIONS-01: API de comisiones de profesionales de EasiAcc Agenda (panel).

Todo exige ``agenda.commissions.manage`` (son datos de pago del personal).
"""
from flask import Blueprint, g, jsonify, request

from app.extensions import db
from app.security import tenant_permission
from app.services import agenda_commission_service as commissions
from app.services.branch_service import BranchError
from app.services.suite_service import require_app

bp = Blueprint("agenda_commissions", __name__)
PERM = "agenda.commissions.manage"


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


def _write(fn, code=200):
    try:
        payload = fn()
        db.session.commit()
        return jsonify(payload), code
    except BranchError as exc:
        return _error(exc)


@bp.get("/agenda/commission-rules")
@tenant_permission(PERM)
@require_app("agenda")
def list_rules():
    return jsonify(commissions.list_rules(g.tenant_id)), 200


@bp.post("/agenda/commission-rules")
@tenant_permission(PERM)
@require_app("agenda")
def create_rule():
    return _write(lambda: commissions.serialize_rule(
        commissions.create_rule(g.tenant_id, g.user.id, request.get_json(silent=True))), 201)


@bp.patch("/agenda/commission-rules/<int:rule_id>")
@tenant_permission(PERM)
@require_app("agenda")
def update_rule(rule_id):
    return _write(lambda: commissions.serialize_rule(
        commissions.update_rule(g.tenant_id, g.user.id, rule_id, request.get_json(silent=True))))


@bp.get("/agenda/commissions")
@tenant_permission(PERM)
@require_app("agenda")
def list_commissions():
    try:
        return jsonify(commissions.list_commissions(
            g.tenant_id, status=request.args.get("status") or "pending", professional_id=_int_arg("professional_id"),
            date_from=request.args.get("from") or None, date_to=request.args.get("to") or None)), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/commissions/sync")
@tenant_permission(PERM)
@require_app("agenda")
def sync_commissions():
    return _write(lambda: commissions.sync(g.tenant_id, g.user.id, request.get_json(silent=True)))


@bp.get("/agenda/commission-settlements")
@tenant_permission(PERM)
@require_app("agenda")
def list_settlements():
    try:
        return jsonify(commissions.list_settlements(g.tenant_id, professional_id=_int_arg("professional_id"))), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/commission-settlements")
@tenant_permission(PERM)
@require_app("agenda")
def create_settlement():
    return _write(lambda: commissions.serialize_settlement(
        commissions.settle(g.tenant_id, g.user.id, request.get_json(silent=True))), 201)


@bp.get("/agenda/commission-settlements/<int:settlement_id>")
@tenant_permission(PERM)
@require_app("agenda")
def get_settlement(settlement_id):
    try:
        return jsonify(commissions.get_settlement(g.tenant_id, settlement_id)), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/commission-settlements/<int:settlement_id>/void")
@tenant_permission(PERM)
@require_app("agenda")
def void_settlement(settlement_id):
    return _write(lambda: commissions.serialize_settlement(
        commissions.void_settlement(g.tenant_id, g.user.id, settlement_id, request.get_json(silent=True))))
