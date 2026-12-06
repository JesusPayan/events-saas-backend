from app.services.billing.guards import require_entitlement
from flask import Blueprint, jsonify, g
from app.security import tenant_permission
from app.services.billing.catalog_service import list_active_plans
from app.services.billing.subscription_service import get_tenant_subscription
from app.services.billing.usage_service import get_tenant_usage

bp = Blueprint('billing', __name__)


@bp.get('/billing/plans')
@tenant_permission('tenant.read')
def plans():
    return jsonify(items=list_active_plans()), 200


@bp.get('/billing/subscription')
@tenant_permission('tenant.read')
def subscription():
    return jsonify(get_tenant_subscription(g.tenant_id)), 200


@bp.get('/billing/usage')
@tenant_permission('tenant.read')
def usage():
    return jsonify(get_tenant_usage(g.tenant_id)), 200


@bp.get('/billing/entitlements/<string:feature_code>')
@tenant_permission('tenant.read')
def entitlement_status(feature_code):
    from app.services.billing.entitlements_service import entitlement
    return jsonify(feature_code=feature_code, **entitlement(g.tenant_id, feature_code)), 200


# ------------------------------------------------------------------
# CFDI-01 (AGENDA-BILLING-01): datos fiscales de la empresa y sus facturas
# ------------------------------------------------------------------
def _cfdi_error(exc):
    body = {'error': exc.code}
    if exc.field:
        body['field'] = exc.field
    return jsonify(body), exc.status


@bp.get('/billing/fiscal-profile')
@tenant_permission('billing.manage')
def fiscal_profile():
    from app.services.billing import cfdi_service, sat_catalogs
    return jsonify(profile=cfdi_service.serialize_profile(cfdi_service.get_profile(g.tenant_id)),
                   invoicing_enabled=cfdi_service.enabled(), catalogs=sat_catalogs.catalog()), 200


@bp.put('/billing/fiscal-profile')
@tenant_permission('billing.manage')
def fiscal_profile_save():
    from flask import request
    from app.services.billing import cfdi_service
    try:
        profile, changed = cfdi_service.save_profile(g.tenant_id, request.get_json(silent=True), g.user.id)
    except cfdi_service.CfdiError as exc:
        return _cfdi_error(exc)
    return jsonify(profile=cfdi_service.serialize_profile(profile), changed=changed), 200


@bp.get('/billing/invoices')
@tenant_permission('billing.manage')
def invoices():
    from flask import request
    from app.services.billing import cfdi_service
    try:
        page = max(1, int(request.args.get('page', 1)))
        size = min(100, max(1, int(request.args.get('page_size', 25))))
    except (TypeError, ValueError):
        return jsonify(error='invalid_number'), 422
    try:
        total, rows = cfdi_service.list_invoices(tenant_id=g.tenant_id, status=request.args.get('status') or None,
                                                 page=page, page_size=size)
    except cfdi_service.CfdiError as exc:
        return _cfdi_error(exc)
    return jsonify(total=total, page=page, page_size=size,
                   items=[cfdi_service.serialize_invoice(i) for i in rows]), 200
