"""AGENDA-PAYMENTS-01: cobros de citas (anticipos en línea, pagos manuales, reembolsos y conciliación).

Panel (con sesión, ``X-Tenant-ID``, app Agenda):
- ``GET /agenda/appointments/<id>/payments`` (``agenda.read``): resumen, cobros, reembolsos y enlaces.
- ``POST /agenda/appointments/<id>/payments`` (``agenda.payments.manage``): cobro manual.
- ``POST /agenda/appointments/<id>/payments/<pid>/cancel`` (``agenda.payments.manage``): anula un registro manual.
- ``POST /agenda/appointments/<id>/payments/<pid>/refund`` (``agenda.payments.refund``): reembolso total o parcial.
- ``POST /agenda/payment-links/<id>/sync`` (``agenda.payments.manage``): revisa el enlace en Mercado Pago.
- ``GET /agenda/payments`` (``agenda.reports.read``): cobros por fecha de pago (corte de caja).

Público: ``POST /payments/mercadopago/webhook/agenda/<public_id>`` (notificación; el pago se consulta en la API).
"""
import logging
import re

from flask import Blueprint, current_app, g, jsonify, request

from app.extensions import db, limiter
from app.security import tenant_permission
from app.services import agenda_payment_service as svc
from app.services.branch_service import BranchError
from app.services.suite_service import require_app

logger = logging.getLogger(__name__)

bp = Blueprint("agenda_payments", __name__)

_PUBLIC_ID = re.compile(r"^[a-f0-9]{32}$")
_PAYMENT_ID = re.compile(r"^[0-9]{1,30}$")


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


def _body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


@bp.get("/agenda/appointments/<int:appointment_id>/payments")
@tenant_permission("agenda.read")
@require_app("agenda")
def list_payments(appointment_id):
    try:
        return jsonify(svc.list_payments(g.tenant_id, appointment_id)), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/appointments/<int:appointment_id>/payments")
@tenant_permission("agenda.payments.manage")
@require_app("agenda")
def record_payment(appointment_id):
    try:
        payment = svc.record_payment(g.tenant_id, g.user.id, appointment_id, _body())
        data = svc.serialize_payment(payment)
        db.session.commit()
    except BranchError as exc:
        return _error(exc)
    return jsonify(data), 201


@bp.post("/agenda/appointments/<int:appointment_id>/payments/<int:payment_id>/cancel")
@tenant_permission("agenda.payments.manage")
@require_app("agenda")
def cancel_payment(appointment_id, payment_id):
    try:
        payment = svc.cancel_payment(g.tenant_id, g.user.id, appointment_id, payment_id, _body())
        data = svc.serialize_payment(payment)
        db.session.commit()
    except BranchError as exc:
        return _error(exc)
    return jsonify(data), 200


@bp.post("/agenda/appointments/<int:appointment_id>/payments/<int:payment_id>/refund")
@tenant_permission("agenda.payments.refund")
@require_app("agenda")
def refund_payment(appointment_id, payment_id):
    try:
        payment = svc.refund(g.tenant_id, g.user.id, appointment_id, payment_id, _body())
        return jsonify(svc.serialize_payment(payment)), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/agenda/payment-links/<int:link_id>/sync")
@tenant_permission("agenda.payments.manage")
@require_app("agenda")
def sync_link(link_id):
    try:
        return jsonify(svc.serialize_link(svc.sync_link(g.tenant_id, link_id))), 200
    except BranchError as exc:
        return _error(exc)


@bp.get("/agenda/payments")
@tenant_permission("agenda.reports.read")
@require_app("agenda")
def payments_report():
    args = request.args
    try:
        branch_id = int(args["branch_id"]) if args.get("branch_id") else None
    except ValueError:
        return jsonify(error="invalid_number", field="branch_id"), 400
    try:
        return jsonify(svc.report(g.tenant_id, date_from=args.get("from") or None, date_to=args.get("to") or None,
                                  branch_id=branch_id, method=args.get("method") or None)), 200
    except BranchError as exc:
        return _error(exc)


@bp.post("/payments/mercadopago/webhook/agenda/<public_id>")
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
    except BranchError as exc:
        db.session.rollback()
        if exc.status >= 500 or exc.code == "payment_connection_invalid":
            logger.warning("Notificación de anticipo no procesada: %s", exc.code)
            return jsonify(error="provider_temporarily_unavailable"), 503
        return jsonify(error=exc.code), exc.status
    return jsonify(accepted=True, result=result), 200
