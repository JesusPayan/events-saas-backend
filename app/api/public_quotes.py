"""CUSTOMER-PORTAL-01: API pública de la cotización interactiva (sin sesión).

El token va en el cuerpo de peticiones POST (nunca en la URL), viene del #fragmento del enlace y se compara
por hash. Límite de peticiones por IP.
"""
from flask import Blueprint, Response, current_app, jsonify, request

from app.extensions import db, limiter
from app.services import quote_portal_service as portal

bp = Blueprint("public_quotes", __name__)


def _token():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


@bp.post("/public/quotes/view")
@limiter.limit(lambda: current_app.config.get("RATELIMIT_PUBLIC_QUOTE", "60 per hour"))
def view():
    try:
        body = portal.public_view(_token().get("token"))
        db.session.commit()
    except portal.PortalError as exc:
        return _error(exc)
    return jsonify(body), 200


@bp.post("/public/quotes/pdf")
@limiter.limit(lambda: current_app.config.get("RATELIMIT_PUBLIC_QUOTE", "60 per hour"))
def pdf():
    try:
        quote, data = portal.public_pdf(_token().get("token"))
    except portal.PortalError as exc:
        return _error(exc)
    return Response(data, mimetype="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="cotizacion-{quote.quote_number}.pdf"',
        "Cache-Control": "no-store"})


@bp.post("/public/quotes/accept")
@limiter.limit(lambda: current_app.config.get("RATELIMIT_PUBLIC_QUOTE_RESPONSE", "10 per hour"))
def accept():
    try:
        portal.accept(_token().get("token"), _token())
        db.session.commit()
    except portal.PortalError as exc:
        return _error(exc)
    return jsonify(status="accepted"), 200


@bp.post("/public/quotes/request-changes")
@limiter.limit(lambda: current_app.config.get("RATELIMIT_PUBLIC_QUOTE_RESPONSE", "10 per hour"))
def request_changes():
    try:
        portal.request_changes(_token().get("token"), _token())
        db.session.commit()
    except portal.PortalError as exc:
        return _error(exc)
    return jsonify(status="changes_requested"), 200
