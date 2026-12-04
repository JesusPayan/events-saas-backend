"""AGENDA-CORE-02: API de sucursales, horarios, excepciones y recursos de EasiAcc Agenda.

Cada ruta exige el permiso ``agenda.*`` (``tenant_permission``) y acceso a la app Agenda (``require_app``).
``branches`` es una entidad Core; hoy solo la expone Agenda.
"""
from flask import Blueprint, g, jsonify, request

from app.extensions import db
from app.security import tenant_permission
from app.services import branch_service as svc
from app.services.suite_service import require_app

bp = Blueprint("agenda_branches", __name__)


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


def _flag(name):
    return request.args.get(name) in ("1", "true")


def _int_arg(name):
    raw = request.args.get(name)
    if raw is None or raw == "":
        return None
    if not raw.isdigit():
        raise svc.BranchError(f"invalid_{name}")
    return int(raw)


# ------------------------------------------------------------------------------------------------ sucursales

@bp.get("/agenda/branches")
@tenant_permission("agenda.read")
@require_app("agenda")
def list_branches():
    items = svc.list_branches(g.tenant_id, _flag("include_inactive"))
    return jsonify(items=[svc.serialize_branch(b) for b in items]), 200


@bp.post("/agenda/branches")
@tenant_permission("agenda.branches.manage")
@require_app("agenda")
def create_branch():
    try:
        branch = svc.create_branch(g.tenant_id, g.user.id, request.get_json(silent=True))
        return jsonify(svc.serialize_branch(branch, include_schedule=True)), 201
    except svc.BranchError as exc:
        return _error(exc)


@bp.get("/agenda/branches/<int:branch_id>")
@tenant_permission("agenda.read")
@require_app("agenda")
def get_branch(branch_id):
    try:
        return jsonify(svc.serialize_branch(svc.get_branch(g.tenant_id, branch_id), include_schedule=True)), 200
    except svc.BranchError as exc:
        return _error(exc)


@bp.patch("/agenda/branches/<int:branch_id>")
@tenant_permission("agenda.branches.manage")
@require_app("agenda")
def update_branch(branch_id):
    try:
        branch = svc.update_branch(g.tenant_id, branch_id, g.user.id, request.get_json(silent=True))
        return jsonify(svc.serialize_branch(branch, include_schedule=True)), 200
    except svc.BranchError as exc:
        return _error(exc)


@bp.put("/agenda/branches/<int:branch_id>/schedule")
@tenant_permission("agenda.branches.manage")
@require_app("agenda")
def set_schedule(branch_id):
    try:
        return jsonify(intervals=svc.set_schedule(g.tenant_id, branch_id, g.user.id,
                                                  request.get_json(silent=True))), 200
    except svc.BranchError as exc:
        return _error(exc)


@bp.get("/agenda/branches/<int:branch_id>/hours")
@tenant_permission("agenda.read")
@require_app("agenda")
def effective_hours(branch_id):
    try:
        days = _int_arg("days")
        return jsonify(svc.effective_hours(g.tenant_id, branch_id, request.args.get("from"),
                                           14 if days is None else days)), 200
    except svc.BranchError as exc:
        return _error(exc)


# ------------------------------------------------------------------------------------------------ excepciones

@bp.get("/agenda/branches/<int:branch_id>/exceptions")
@tenant_permission("agenda.read")
@require_app("agenda")
def list_exceptions(branch_id):
    try:
        rows = svc.list_exceptions(g.tenant_id, branch_id, request.args.get("from"), request.args.get("to"))
        return jsonify(items=[svc.serialize_exception(r) for r in rows]), 200
    except svc.BranchError as exc:
        return _error(exc)


@bp.post("/agenda/branches/<int:branch_id>/exceptions")
@tenant_permission("agenda.branches.manage")
@require_app("agenda")
def create_exception(branch_id):
    try:
        row = svc.create_exception(g.tenant_id, branch_id, g.user.id, request.get_json(silent=True))
        return jsonify(svc.serialize_exception(row)), 201
    except svc.BranchError as exc:
        return _error(exc)


@bp.delete("/agenda/branches/<int:branch_id>/exceptions/<int:exception_id>")
@tenant_permission("agenda.branches.manage")
@require_app("agenda")
def delete_exception(branch_id, exception_id):
    try:
        svc.delete_exception(g.tenant_id, branch_id, exception_id, g.user.id)
        return "", 204
    except svc.BranchError as exc:
        return _error(exc)


# ------------------------------------------------------------------------------------------------ recursos

@bp.get("/agenda/resources")
@tenant_permission("agenda.read")
@require_app("agenda")
def list_resources():
    try:
        rows = svc.list_resources(g.tenant_id, _int_arg("branch_id"), _flag("include_inactive"))
        return jsonify(items=[svc.serialize_resource(r) for r in rows], types=list(svc.RESOURCE_TYPES)), 200
    except svc.BranchError as exc:
        return _error(exc)


@bp.post("/agenda/resources")
@tenant_permission("agenda.resources.manage")
@require_app("agenda")
def create_resource():
    try:
        return jsonify(svc.serialize_resource(svc.create_resource(g.tenant_id, g.user.id,
                                                                  request.get_json(silent=True)))), 201
    except svc.BranchError as exc:
        return _error(exc)


@bp.get("/agenda/resources/<int:resource_id>")
@tenant_permission("agenda.read")
@require_app("agenda")
def get_resource(resource_id):
    try:
        return jsonify(svc.serialize_resource(svc.get_resource(g.tenant_id, resource_id))), 200
    except svc.BranchError as exc:
        return _error(exc)


@bp.patch("/agenda/resources/<int:resource_id>")
@tenant_permission("agenda.resources.manage")
@require_app("agenda")
def update_resource(resource_id):
    try:
        return jsonify(svc.serialize_resource(svc.update_resource(g.tenant_id, resource_id, g.user.id,
                                                                  request.get_json(silent=True)))), 200
    except svc.BranchError as exc:
        return _error(exc)
