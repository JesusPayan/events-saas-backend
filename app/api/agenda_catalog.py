"""AGENDA-CATALOG-01: API de servicios (categorías, variantes, sucursales, recursos) y profesionales de Agenda.

Cada ruta exige su permiso ``agenda.*`` (``tenant_permission``) y acceso a la app Agenda (``require_app``).
"""
from flask import Blueprint, g, jsonify, request

from app.extensions import db
from app.security import tenant_permission
from app.services import agenda_catalog_service as catalog
from app.services import agenda_professional_service as pros
from app.services.branch_service import BranchError
from app.services.suite_service import require_app

bp = Blueprint("agenda_catalog", __name__)


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


def _flag(name):
    return request.args.get(name) in ("1", "true")


def _int_arg(name):
    raw = request.args.get(name)
    if raw in (None, ""):
        return None
    if not raw.isdigit():
        raise BranchError(f"invalid_{name}")
    return int(raw)


def _body():
    return request.get_json(silent=True)


# ------------------------------------------------------------------------------------------------ categorías

@bp.get("/agenda/service-categories")
@tenant_permission("agenda.read")
@require_app("agenda")
def list_categories():
    return jsonify(items=catalog.list_categories(g.tenant_id)), 200


@bp.post("/agenda/service-categories")
@tenant_permission("agenda.services.manage")
@require_app("agenda")
def create_category():
    try:
        return jsonify(catalog.save_category(g.tenant_id, g.user.id, _body())), 201
    except BranchError as exc:
        return _error(exc)


@bp.patch("/agenda/service-categories/<int:category_id>")
@tenant_permission("agenda.services.manage")
@require_app("agenda")
def update_category(category_id):
    try:
        return jsonify(catalog.save_category(g.tenant_id, g.user.id, _body(), category_id)), 200
    except BranchError as exc:
        return _error(exc)


@bp.delete("/agenda/service-categories/<int:category_id>")
@tenant_permission("agenda.services.manage")
@require_app("agenda")
def delete_category(category_id):
    try:
        catalog.delete_category(g.tenant_id, g.user.id, category_id)
        return "", 204
    except BranchError as exc:
        return _error(exc)


# ------------------------------------------------------------------------------------------------ servicios

@bp.get("/agenda/services")
@tenant_permission("agenda.read")
@require_app("agenda")
def list_services():
    try:
        rows = catalog.list_services(g.tenant_id, include_inactive=_flag("include_inactive"),
                                     branch_id=_int_arg("branch_id"), category_id=_int_arg("category_id"))
        return jsonify(items=[catalog.serialize_service(s, detail=False) for s in rows]), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/services")
@tenant_permission("agenda.services.manage")
@require_app("agenda")
def create_service():
    try:
        return jsonify(catalog.serialize_service(catalog.save_service(g.tenant_id, g.user.id, _body()))), 201
    except BranchError as exc:
        return _error(exc)


@bp.get("/agenda/services/<int:service_id>")
@tenant_permission("agenda.read")
@require_app("agenda")
def get_service(service_id):
    try:
        service = catalog.get_service(g.tenant_id, service_id)
        data = catalog.serialize_service(service)
        data["professional_ids"] = catalog.professional_service_ids(g.tenant_id, service.id)
        return jsonify(data), 200
    except BranchError as exc:
        return _error(exc)


@bp.patch("/agenda/services/<int:service_id>")
@tenant_permission("agenda.services.manage")
@require_app("agenda")
def update_service(service_id):
    try:
        return jsonify(catalog.serialize_service(
            catalog.save_service(g.tenant_id, g.user.id, _body(), service_id))), 200
    except BranchError as exc:
        return _error(exc)


# ------------------------------------------------------------------------------------------------ profesionales

@bp.get("/agenda/professionals")
@tenant_permission("agenda.read")
@require_app("agenda")
def list_professionals():
    try:
        rows = pros.list_professionals(g.tenant_id, include_inactive=_flag("include_inactive"),
                                       branch_id=_int_arg("branch_id"), service_id=_int_arg("service_id"))
        return jsonify(items=[pros.serialize_professional(p, detail=False) for p in rows]), 200
    except BranchError as exc:
        return _error(exc)


@bp.get("/agenda/professionals/linkable-members")
@tenant_permission("agenda.professionals.manage")
@require_app("agenda")
def linkable_members():
    return jsonify(items=pros.linkable_members(g.tenant_id)), 200


@bp.post("/agenda/professionals")
@tenant_permission("agenda.professionals.manage")
@require_app("agenda")
def create_professional():
    try:
        return jsonify(pros.serialize_professional(pros.save_professional(g.tenant_id, g.user.id, _body()))), 201
    except BranchError as exc:
        return _error(exc)


@bp.get("/agenda/professionals/<int:professional_id>")
@tenant_permission("agenda.read")
@require_app("agenda")
def get_professional(professional_id):
    try:
        return jsonify(pros.serialize_professional(pros.get_professional(g.tenant_id, professional_id))), 200
    except BranchError as exc:
        return _error(exc)


@bp.patch("/agenda/professionals/<int:professional_id>")
@tenant_permission("agenda.professionals.manage")
@require_app("agenda")
def update_professional(professional_id):
    try:
        return jsonify(pros.serialize_professional(
            pros.save_professional(g.tenant_id, g.user.id, _body(), professional_id))), 200
    except BranchError as exc:
        return _error(exc)


@bp.put("/agenda/professionals/<int:professional_id>/schedule")
@tenant_permission("agenda.professionals.manage")
@require_app("agenda")
def set_professional_schedule(professional_id):
    try:
        return jsonify(intervals=pros.set_schedule(g.tenant_id, professional_id, g.user.id, _body())), 200
    except BranchError as exc:
        return _error(exc)


@bp.get("/agenda/professionals/<int:professional_id>/time-off")
@tenant_permission("agenda.read")
@require_app("agenda")
def list_time_off(professional_id):
    try:
        rows = pros.list_time_off(g.tenant_id, professional_id, request.args.get("from"))
        return jsonify(items=[pros.serialize_time_off(r) for r in rows]), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/professionals/<int:professional_id>/time-off")
@tenant_permission("agenda.professionals.manage")
@require_app("agenda")
def create_time_off(professional_id):
    try:
        return jsonify(pros.serialize_time_off(pros.create_time_off(g.tenant_id, professional_id, g.user.id,
                                                                    _body()))), 201
    except BranchError as exc:
        return _error(exc)


@bp.delete("/agenda/professionals/<int:professional_id>/time-off/<int:time_off_id>")
@tenant_permission("agenda.professionals.manage")
@require_app("agenda")
def delete_time_off(professional_id, time_off_id):
    try:
        pros.delete_time_off(g.tenant_id, professional_id, time_off_id, g.user.id)
        return "", 204
    except BranchError as exc:
        return _error(exc)


@bp.get("/agenda/professionals/<int:professional_id>/hours")
@tenant_permission("agenda.read")
@require_app("agenda")
def professional_hours(professional_id):
    try:
        branch_id = _int_arg("branch_id")
        if branch_id is None:
            raise BranchError("branch_id_required")
        days = _int_arg("days")
        return jsonify(pros.effective_hours(g.tenant_id, professional_id, branch_id, request.args.get("from"),
                                            14 if days is None else days)), 200
    except BranchError as exc:
        return _error(exc)
