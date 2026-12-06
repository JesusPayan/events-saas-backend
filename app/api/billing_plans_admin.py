"""AGENDA-BILLING-01: planes (Events y Agenda) y facturas CFDI desde el panel de plataforma.

Planes: ``platform.plans.manage`` (dueño). Facturas: ``platform.billing.operate``. Nunca son permisos de empresa.
"""
from flask import Blueprint, g, jsonify, request

from app.api.billing_admin import operator_only, plans_manager_only
from app.services.billing import cfdi_service, plan_admin_service
from app.services.billing.plan_admin_service import PlanAdminError

bp = Blueprint('billing_plans_admin', __name__)


def _error(exc):
    body = {'error': exc.code}
    if getattr(exc, 'field', None):
        body['field'] = exc.field
    return jsonify(body), exc.status


@bp.get('/billing/admin/plans')
@plans_manager_only
def list_plans():
    try:
        items = plan_admin_service.list_plans(request.args.get('product') or None)
    except PlanAdminError as exc:
        return _error(exc)
    return jsonify(items=items, features=plan_admin_service.feature_catalog()), 200


@bp.post('/billing/admin/plans')
@plans_manager_only
def create_plan():
    try:
        plan = plan_admin_service.create_plan(request.get_json(silent=True), g.user.id)
    except PlanAdminError as exc:
        return _error(exc)
    return jsonify(plan=plan_admin_service.serialize(plan)), 201


@bp.patch('/billing/admin/plans/<int:plan_id>')
@plans_manager_only
def update_plan(plan_id):
    try:
        plan = plan_admin_service.update_plan(plan_id, request.get_json(silent=True), g.user.id)
    except PlanAdminError as exc:
        return _error(exc)
    return jsonify(plan=plan_admin_service.serialize(plan)), 200


@bp.put('/billing/admin/plans/<int:plan_id>/entitlements')
@plans_manager_only
def set_entitlements(plan_id):
    try:
        plan, changed = plan_admin_service.set_entitlements(plan_id, request.get_json(silent=True), g.user.id)
    except PlanAdminError as exc:
        return _error(exc)
    return jsonify(plan=plan_admin_service.serialize(plan), changed=changed), 200


@bp.post('/billing/admin/plans/<int:plan_id>/prices')
@plans_manager_only
def add_price(plan_id):
    try:
        plan_admin_service.add_first_price(plan_id, request.get_json(silent=True), g.user.id)
        plan = plan_admin_service.get_plan(plan_id)
    except PlanAdminError as exc:
        return _error(exc)
    return jsonify(plan=plan_admin_service.serialize(plan)), 201


# ------------------------------------------------------------------
# CFDI-01: facturas de los cobros de EasiAcc
# ------------------------------------------------------------------
@bp.get('/billing/admin/invoices')
@operator_only
def list_invoices():
    try:
        page = max(1, int(request.args.get('page', 1)))
        size = min(100, max(1, int(request.args.get('page_size', 25))))
        tenant_id = request.args.get('tenant_id')
        tenant_id = int(tenant_id) if tenant_id else None
    except (TypeError, ValueError):
        return jsonify(error='invalid_number'), 422
    try:
        total, rows = cfdi_service.list_invoices(tenant_id=tenant_id, status=request.args.get('status') or None,
                                                 page=page, page_size=size)
    except cfdi_service.CfdiError as exc:
        return _error(exc)
    return jsonify(total=total, page=page, page_size=size, status=cfdi_service.status(),
                   items=[cfdi_service.serialize_invoice(i, admin=True) for i in rows]), 200


@bp.post('/billing/admin/invoices/<int:invoice_id>/retry')
@operator_only
def retry_invoice(invoice_id):
    try:
        invoice = cfdi_service.retry(invoice_id, g.user.id)
    except cfdi_service.CfdiError as exc:
        return _error(exc)
    return jsonify(invoice=cfdi_service.serialize_invoice(invoice, admin=True)), 200
