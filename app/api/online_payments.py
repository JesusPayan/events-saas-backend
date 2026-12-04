"""PAY-01: conexión de Mercado Pago por empresa, enlaces de pago de contratos y notificaciones."""
import logging
import re
from urllib.parse import urlencode

from flask import Blueprint, current_app, g, jsonify, redirect, request

from app.extensions import db, limiter
from app.security import tenant_permission
from app.services import online_payment_service as svc

logger = logging.getLogger(__name__)

bp = Blueprint("online_payments", __name__)

_PUBLIC_ID = re.compile(r"^[a-f0-9]{32}$")
_PAYMENT_ID = re.compile(r"^[0-9]{1,30}$")


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code), exc.status


@bp.get("/payments/mercadopago/connection")
@tenant_permission("contracts.read")
def connection():
    return jsonify(svc.connection_status(g.tenant_id)), 200


@bp.post("/payments/mercadopago/connection/authorize")
@tenant_permission("billing.manage")
def authorize():
    try:
        return jsonify(svc.start_authorization(g.tenant_id, g.user.id)), 201
    except svc.OnlinePaymentError as exc:
        return _error(exc)


@bp.delete("/payments/mercadopago/connection")
@tenant_permission("billing.manage")
def disconnect():
    try:
        return jsonify(svc.disconnect(g.tenant_id, g.user.id)), 200
    except svc.OnlinePaymentError as exc:
        return _error(exc)


@bp.get("/payments/mercadopago/oauth/callback")
@limiter.limit(lambda: current_app.config.get("RATELIMIT_PAYMENT_OAUTH", "30 per hour"))
def oauth_callback():
    """Retorno del navegador desde Mercado Pago. Siempre redirige a la configuración de la aplicación."""
    base = f"{(current_app.config.get('FRONTEND_PUBLIC_URL') or '').rstrip('/')}/settings/payments"
    if request.args.get("error"):
        return redirect(f"{base}?{urlencode({'mp': 'error', 'reason': 'authorization_denied'})}", 302)
    try:
        svc.complete_authorization(request.args.get("state"), request.args.get("code"))
    except svc.OnlinePaymentError as exc:
        db.session.rollback()
        return redirect(f"{base}?{urlencode({'mp': 'error', 'reason': exc.code})}", 302)
    return redirect(f"{base}?mp=connected", 302)


@bp.get("/contracts/<int:contract_id>/payment-links")
@tenant_permission("contracts.read")
def list_links(contract_id):
    try:
        links = svc.list_links(g.tenant_id, contract_id)
        return jsonify(items=[svc.serialize_link(link) for link in links],
                       summary=svc.balance_summary(g.tenant_id, contract_id),
                       online_payments=svc.connection_status(g.tenant_id)), 200
    except svc.OnlinePaymentError as exc:
        return _error(exc)


@bp.post("/contracts/<int:contract_id>/payment-links")
@tenant_permission("contracts.update")
def create_link(contract_id):
    try:
        link = svc.create_link(g.tenant_id, contract_id, g.user.id, request.get_json(silent=True))
        return jsonify(svc.serialize_link(link)), 201
    except svc.OnlinePaymentError as exc:
        return _error(exc)


@bp.post("/contracts/<int:contract_id>/payment-links/<int:link_id>/cancel")
@tenant_permission("contracts.update")
def cancel_link(contract_id, link_id):
    try:
        return jsonify(svc.serialize_link(svc.cancel_link(g.tenant_id, contract_id, link_id, g.user.id))), 200
    except svc.OnlinePaymentError as exc:
        return _error(exc)


@bp.post("/contracts/<int:contract_id>/payment-links/<int:link_id>/sync")
@tenant_permission("contracts.update")
def sync_link(contract_id, link_id):
    try:
        return jsonify(svc.serialize_link(svc.sync_link(g.tenant_id, contract_id, link_id))), 200
    except svc.OnlinePaymentError as exc:
        return _error(exc)


@bp.post("/payments/mercadopago/webhook/<public_id>")
@limiter.limit(lambda: current_app.config.get("RATELIMIT_PAYMENT_WEBHOOK", "120 per minute"))
def webhook(public_id):
    if not _PUBLIC_ID.fullmatch(public_id or ""):
        return jsonify(error="payment_link_not_found"), 404
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    data = body.get("data") if isinstance(body.get("data"), dict) else {}
    kind = request.args.get("type") or request.args.get("topic") or body.get("type") or body.get("topic")
    payment_id = str(request.args.get("data.id") or request.args.get("id") or data.get("id") or "")
    if kind != "payment":
        return jsonify(accepted=True, ignored=True), 200
    if not _PAYMENT_ID.fullmatch(payment_id):
        return jsonify(error="invalid_resource_id"), 400
    try:
        result = svc.process_notification(public_id, payment_id, request.headers.get("x-signature"),
                                          request.headers.get("x-request-id"))
    except svc.OnlinePaymentError as exc:
        db.session.rollback()
        if exc.status >= 500 or exc.code == "payment_connection_invalid":
            logger.warning("Notificación de pago no procesada: %s", exc.code)
            return jsonify(error="provider_temporarily_unavailable"), 503
        return jsonify(error=exc.code), exc.status
    return jsonify(accepted=True, result=result), 200
