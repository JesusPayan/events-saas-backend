"""CUSTOMER-PORTAL-01: cotización interactiva para el cliente final.

- La empresa genera un enlace para una cotización enviada; se guarda solo el hash del token y vence con la
  vigencia de la cotización (o a los 30 días si no tiene). Generar uno nuevo revoca el anterior.
- El cliente ve conceptos, cantidades, precios y totales (nunca costos internos ni proveedores de la red),
  descarga el PDF, acepta (con su nombre) o pide cambios.
- Aceptar usa el mismo flujo que la empresa (``change_quote_status``): partidas pendientes, vigencia y kits.
  Si la cotización cambió después de que el cliente la abrió, se rechaza (``quote_changed``).
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, time, timedelta, timezone

from flask import current_app
from sqlalchemy import select

from app.extensions import db
from app.models import Tenant
from app.models.crm import Client
from app.models.event import Event
from app.models.quote import Quote
from app.models.quote_share_link import QuoteShareLink
from app.models.quote_status_history import QuoteStatusHistory
from app.services.quote_validation import QuoteValidationError

DEFAULT_DAYS = 30


class PortalError(Exception):
    def __init__(self, code, status=400, **extra):
        super().__init__(code)
        self.code, self.status, self.extra = code, status, extra


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _fingerprint(quote):
    stamp = quote.updated_at.isoformat() if quote.updated_at else ""
    return hashlib.sha256(f"{quote.id}:{stamp}:{quote.total}:{quote.status}".encode()).hexdigest()[:24]


# ---------------------------------------------------------------- lado de la empresa

def _quote(tenant_id, quote_id):
    quote = db.session.scalar(select(Quote).where(Quote.id == quote_id, Quote.tenant_id == tenant_id))
    if quote is None:
        raise PortalError("quote_not_found", 404)
    return quote


def _active_link(tenant_id, quote_id):
    return db.session.scalar(select(QuoteShareLink).where(
        QuoteShareLink.tenant_id == tenant_id, QuoteShareLink.quote_id == quote_id,
        QuoteShareLink.revoked_at.is_(None)).order_by(QuoteShareLink.id.desc()))


def create_link(tenant_id, quote_id, user_id):
    quote = _quote(tenant_id, quote_id)
    if quote.status != "sent":
        raise PortalError("quote_not_sent", 409, quote_status=quote.status)
    now = utc_now()
    if quote.valid_until is not None:
        if quote.valid_until < now.date():
            raise PortalError("quote_expired", 409)
        expires = datetime.combine(quote.valid_until, time.max)
    else:
        expires = now + timedelta(days=DEFAULT_DAYS)
    for old in db.session.scalars(select(QuoteShareLink).where(
            QuoteShareLink.tenant_id == tenant_id, QuoteShareLink.quote_id == quote_id,
            QuoteShareLink.revoked_at.is_(None))).all():
        old.revoked_at = now
    token = secrets.token_urlsafe(32)
    link = QuoteShareLink(tenant_id=tenant_id, quote_id=quote_id, token_hash=_hash(token), created_by=user_id,
                          created_at=now, expires_at=expires)
    db.session.add(link)
    db.session.add(QuoteStatusHistory(tenant_id=tenant_id, quote_id=quote_id, previous_status=quote.status,
                                      new_status=quote.status, notes="Enlace para el cliente generado",
                                      changed_by=user_id))
    db.session.flush()
    base = (current_app.config.get("FRONTEND_PUBLIC_URL") or "").rstrip("/")
    # El token viaja en el #fragmento: no llega a servidores ni a registros de acceso.
    return link, f"{base}/cotizacion#token={token}"


def link_status(tenant_id, quote_id):
    _quote(tenant_id, quote_id)
    link = _active_link(tenant_id, quote_id)
    if link is None:
        last = db.session.scalar(select(QuoteShareLink).where(
            QuoteShareLink.tenant_id == tenant_id, QuoteShareLink.quote_id == quote_id)
            .order_by(QuoteShareLink.id.desc()))
        return {"active": False, "last": last.to_dict() if last else None}
    return {"active": link.expires_at > utc_now(), "link": link.to_dict()}


def revoke_link(tenant_id, quote_id, user_id):
    link = _active_link(tenant_id, quote_id)
    if link is None:
        raise PortalError("link_not_found", 404)
    link.revoked_at = utc_now()
    db.session.add(QuoteStatusHistory(tenant_id=tenant_id, quote_id=quote_id, previous_status=None,
                                      new_status=_quote(tenant_id, quote_id).status,
                                      notes="Enlace para el cliente revocado", changed_by=user_id))
    return link


# ---------------------------------------------------------------- lado del cliente (público)

def _resolve(token, *, lock=False):
    if not isinstance(token, str) or not 20 <= len(token) <= 100:
        raise PortalError("link_invalid", 404)
    query = select(QuoteShareLink).where(QuoteShareLink.token_hash == _hash(token))
    if lock:
        query = query.with_for_update()
    link = db.session.scalar(query)
    if link is None or link.revoked_at is not None:
        raise PortalError("link_invalid", 404)
    if link.expires_at <= utc_now():
        raise PortalError("link_expired", 410)
    tenant = db.session.get(Tenant, link.tenant_id)
    if tenant is None or tenant.status != "active":
        raise PortalError("link_invalid", 404)
    quote = db.session.scalar(select(Quote).where(Quote.id == link.quote_id, Quote.tenant_id == link.tenant_id))
    if quote is None:
        raise PortalError("link_invalid", 404)
    return link, quote, tenant


def _public_item(item):
    return {"description": item.description, "quantity": str(item.quantity), "unit_price": str(item.unit_price),
            "discount_amount": str(item.discount_amount), "tax_amount": str(item.tax_amount),
            "total": str(item.total), "price_pending": item.price_status == "pending",
            "is_kit": item.bundle_id is not None}


def public_view(token):
    link, quote, tenant = _resolve(token, lock=True)
    now = utc_now()
    link.view_count = (link.view_count or 0) + 1
    link.first_viewed_at = link.first_viewed_at or now
    link.last_viewed_at = now
    event = db.session.scalar(select(Event).where(Event.id == quote.event_id, Event.tenant_id == quote.tenant_id))
    client = db.session.scalar(select(Client).where(Client.id == quote.client_id, Client.tenant_id == quote.tenant_id))
    from app.services.catalog_service import pending_summary
    pending = pending_summary(quote.items)
    client_name = (client.business_name or " ".join(p for p in (client.first_name, client.last_name) if p)) \
        if client else None
    items = [_public_item(i) for i in sorted(quote.items, key=lambda r: (r.sort_order, r.id))]
    can_respond = quote.status == "sent" and link.response != "accepted"
    return {
        "company": tenant.name, "quote_number": quote.quote_number, "status": quote.status,
        "currency": quote.currency, "valid_until": quote.valid_until.isoformat() if quote.valid_until else None,
        "client_name": client_name,
        "event": {"name": event.name if event else None,
                  "starts_at": event.starts_at.isoformat() + "Z" if event else None,
                  "location": event.location if event else None},
        "items": items, "subtotal": str(quote.subtotal), "discount_total": str(quote.discount_total),
        "tax_total": str(quote.tax_total), "total": str(quote.total),
        "notes": quote.notes, "terms_conditions": quote.terms_conditions,
        "has_pending_items": bool(pending["blocking"]),
        "can_accept": can_respond and not pending["blocking"],
        "can_request_changes": can_respond,
        "response": link.response, "responded_at": link.responded_at.isoformat() + "Z" if link.responded_at else None,
        "fingerprint": _fingerprint(quote),
    }


def public_pdf(token):
    from app.services.quote_pdf_service import generate_quote_pdf
    link, quote, tenant = _resolve(token)
    event = db.session.scalar(select(Event).where(Event.id == quote.event_id, Event.tenant_id == quote.tenant_id))
    client = db.session.scalar(select(Client).where(Client.id == quote.client_id, Client.tenant_id == quote.tenant_id))
    return quote, generate_quote_pdf(quote, tenant, client, event)


def _name(raw):
    if not isinstance(raw, str) or not 3 <= len(raw.strip()) <= 180:
        raise PortalError("invalid_field", 422, field="full_name")
    return raw.strip()


def _notify(link, quote, kind, title, body):
    from app.services.website_service import notify
    notify(link.tenant_id, kind, title, body, f"/quotes/{quote.id}",
           f"{kind}:{quote.id}:{link.id}:{int(utc_now().timestamp())}", permission="quotes.read")


def accept(token, data):
    from app.services.quote_service import change_quote_status
    if not isinstance(data, dict):
        raise PortalError("invalid_body", 400)
    if data.get("accept_terms") is not True:
        raise PortalError("terms_required", 422)
    name = _name(data.get("full_name"))
    link, quote, tenant = _resolve(token, lock=True)
    if link.response == "accepted" or quote.status == "accepted":
        raise PortalError("already_accepted", 409)
    if quote.status != "sent":
        raise PortalError("quote_not_available", 409, quote_status=quote.status)
    if data.get("fingerprint") != _fingerprint(quote):
        raise PortalError("quote_changed", 409)
    try:
        change_quote_status(quote.tenant_id, quote.id, link.created_by, "accepted",
                            notes=f"Aceptada en línea por el cliente: {name}")
    except QuoteValidationError as exc:
        details = exc.details or {}
        if details.get("items") == "pending_items":
            raise PortalError("pending_items", 409)
        if details.get("items") == "bundle_unavailable":
            raise PortalError("inventory_unavailable", 409)
        raise PortalError("quote_not_available", 409)
    now = utc_now()
    link.response, link.responded_at, link.responder_name = "accepted", now, name
    # SALES-ADV-01: la oportunidad ligada a esta cotización pasa a ganada.
    from app.models.website import WebQuoteRequest
    from app.services import website_crm_service as crm
    for req in db.session.scalars(select(WebQuoteRequest).where(
            WebQuoteRequest.tenant_id == quote.tenant_id, WebQuoteRequest.quote_id == quote.id,
            WebQuoteRequest.status.notin_(("won", "lost", "cancelled")))).all():
        req.status = "won"
        crm._activity(req, None, "status", "Cotización aceptada en línea por el cliente",
                      {"status": {"to": "won"}, "quote_id": quote.id})
    _notify(link, quote, "quote.accepted_online", f"Cotización {quote.quote_number} aceptada",
            f"{name} aceptó la cotización en línea.")
    return quote


def request_changes(token, data):
    if not isinstance(data, dict):
        raise PortalError("invalid_body", 400)
    name = _name(data.get("full_name"))
    message = data.get("message")
    if not isinstance(message, str) or not 5 <= len(message.strip()) <= 2000:
        raise PortalError("invalid_field", 422, field="message")
    link, quote, tenant = _resolve(token, lock=True)
    if quote.status != "sent" or link.response == "accepted":
        raise PortalError("quote_not_available", 409, quote_status=quote.status)
    now = utc_now()
    link.response, link.responded_at, link.responder_name = "changes_requested", now, name
    link.response_message = message.strip()
    db.session.add(QuoteStatusHistory(tenant_id=quote.tenant_id, quote_id=quote.id, previous_status=quote.status,
                                      new_status=quote.status, changed_by=link.created_by,
                                      notes=f"El cliente pidió cambios ({name}): {message.strip()}"[:2000]))
    _notify(link, quote, "quote.changes_requested", f"Cambios solicitados en {quote.quote_number}",
            f"{name}: {message.strip()}"[:500])
    return link
