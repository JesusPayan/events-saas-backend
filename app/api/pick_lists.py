"""LOG-ADV-01: listas de preparación y de carga por evento."""
from flask import Blueprint, Response, g, jsonify, request

from app.security import tenant_permission
from app.services import pick_list_service as svc

bp = Blueprint("pick_lists", __name__)


@bp.get("/events/<int:event_id>/pick-list")
@tenant_permission("inventory.read")
def pick_list(event_id):
    try:
        return jsonify(svc.build_pick_list(g.tenant_id, event_id)), 200
    except svc.PickListError as exc:
        return jsonify(error=exc.code), exc.status


@bp.get("/events/<int:event_id>/pick-list.pdf")
@tenant_permission("inventory.read")
def pick_list_pdf(event_id):
    kind = request.args.get("kind", "preparation")
    if kind not in svc.KINDS:
        return jsonify(error="invalid_kind"), 400
    try:
        data = svc.build_pick_list(g.tenant_id, event_id)
        pdf = svc.generate_pick_list_pdf(data, kind)
    except svc.PickListError as exc:
        return jsonify(error=exc.code), exc.status
    name = "preparacion" if kind == "preparation" else "carga"
    return Response(pdf, mimetype="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{name}-evento-{event_id}.pdf"',
        "Cache-Control": "no-store"})
