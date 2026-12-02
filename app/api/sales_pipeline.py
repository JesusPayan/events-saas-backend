"""SALES-ADV-01: API del pipeline de ventas (Kanban). Módulo COMMERCIAL_QUOTES."""
from flask import Blueprint, g, jsonify, request

from app.extensions import db
from app.models.website import WebLead
from app.security import tenant_permission
from app.services import sales_pipeline_service as svc
from app.services import website_crm_service as crm
from app.services.website_service import WebsiteError

bp = Blueprint("sales_pipeline", __name__)


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


def _card(req):
    lead = db.session.get(WebLead, req.lead_id)
    return crm.request_dict(req, lead)


@bp.get("/sales/pipeline")
@tenant_permission("quotes.read")
def pipeline():
    args = {k: request.args.get(k) for k in ("assigned", "source", "origin", "search")}
    args["user_id"] = g.user.id
    return jsonify(svc.pipeline(g.tenant_id, args)), 200


@bp.get("/sales/assignees")
@tenant_permission("quotes.read")
def assignees():
    return jsonify(items=svc.assignees(g.tenant_id)), 200


@bp.post("/sales/opportunities")
@tenant_permission("quotes.create")
def create_opportunity():
    try:
        req = svc.create_opportunity(g.tenant_id, g.user.id, request.get_json(silent=True))
        db.session.commit()
    except WebsiteError as exc:
        return _error(exc)
    return jsonify(_card(req)), 201


@bp.patch("/sales/opportunities/<int:request_id>")
@tenant_permission("quotes.create")
def update_opportunity(request_id):
    try:
        req = svc.update_opportunity(g.tenant_id, g.user.id, request_id, request.get_json(silent=True))
        db.session.commit()
    except WebsiteError as exc:
        return _error(exc)
    return jsonify(_card(req)), 200
