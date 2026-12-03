"""CTR-01: plantillas de cláusulas de contrato y aplicación a contratos en borrador."""
from flask import Blueprint, g, jsonify, request

from app.extensions import db
from app.security import tenant_permission
from app.services import contract_template_service as svc

bp = Blueprint("contract_templates", __name__)


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


@bp.get("/contract-templates")
@tenant_permission("contracts.read")
def list_templates():
    include = request.args.get("include_inactive") in ("1", "true")
    return jsonify(items=[svc.serialize(t) for t in svc.list_templates(g.tenant_id, include)],
                   variables=[{"key": k, "description": v} for k, v in svc.VARIABLES.items()]), 200


@bp.post("/contract-templates")
@tenant_permission("contracts.update")
def create_template():
    try:
        return jsonify(svc.serialize(svc.create_template(g.tenant_id, g.user.id, request.get_json(silent=True)))), 201
    except svc.TemplateError as exc:
        return _error(exc)


@bp.get("/contract-templates/<int:template_id>")
@tenant_permission("contracts.read")
def get_template(template_id):
    try:
        return jsonify(svc.serialize(svc.get_template(g.tenant_id, template_id))), 200
    except svc.TemplateError as exc:
        return _error(exc)


@bp.patch("/contract-templates/<int:template_id>")
@tenant_permission("contracts.update")
def update_template(template_id):
    try:
        return jsonify(svc.serialize(svc.update_template(g.tenant_id, template_id, g.user.id,
                                                         request.get_json(silent=True)))), 200
    except svc.TemplateError as exc:
        return _error(exc)


@bp.delete("/contract-templates/<int:template_id>")
@tenant_permission("contracts.update")
def archive_template(template_id):
    try:
        return jsonify(svc.serialize(svc.delete_template(g.tenant_id, template_id, g.user.id))), 200
    except svc.TemplateError as exc:
        return _error(exc)


@bp.get("/contract-templates/<int:template_id>/preview")
@tenant_permission("contracts.read")
def preview(template_id):
    raw = request.args.get("contract_id", "")
    if not raw.isdigit():
        return jsonify(error="invalid_contract_id"), 422
    try:
        return jsonify(svc.preview(g.tenant_id, template_id, int(raw))), 200
    except svc.TemplateError as exc:
        return _error(exc)


@bp.put("/contracts/<int:contract_id>/terms")
@tenant_permission("contracts.update")
def set_terms(contract_id):
    try:
        return jsonify(svc.apply_to_contract(g.tenant_id, contract_id, g.user.id, request.get_json(silent=True))), 200
    except svc.TemplateError as exc:
        return _error(exc)
