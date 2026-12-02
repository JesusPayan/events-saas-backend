"""WEB-01: atención de solicitudes web (prospectos, seguimiento y paso a cotización).

La cotización se crea con el flujo EXISTENTE (`POST /quotes`): aquí solo se prepara el borrador
(cliente y evento en borrador, partidas sugeridas) y se liga la cotización resultante.
Ningún paso reserva inventario, bloquea fechas ni crea contratos.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func, or_, select

from app.extensions import db
from app.models.catalog import CatalogOffer
from app.models.crm import Client
from app.models.event import Event
from app.models.identity import Membership
from app.models.inventory_item import InventoryItem
from app.models.quote import Quote
from app.models.website import (
    REQUEST_STATUSES, WebLead, WebLeadActivity, WebQuoteRequest, WebQuoteRequestItem, WebsiteCatalogItem,
    utc_now,
)
from app.services.website_service import WebsiteError

ACTIVITY_KINDS = ("note", "call", "followup", "whatsapp", "email")
STATUS_LABELS = {
    "new": "Nueva solicitud", "pending_contact": "Pendiente de contacto", "contacted": "Contactado",
    "analysis": "En análisis", "quote_sent": "Cotización enviada", "negotiation": "En negociación",
    "won": "Ganado", "lost": "Perdido", "cancelled": "Cancelado",
}


def _iso(value):
    return value.isoformat() if value else None


def _get(tenant_id, request_id, *, lock=False):
    query = select(WebQuoteRequest).where(WebQuoteRequest.id == request_id, WebQuoteRequest.tenant_id == tenant_id)
    if lock:
        query = query.with_for_update()
    req = db.session.scalar(query)
    if req is None:
        raise WebsiteError("request_not_found", 404)
    return req


def request_dict(req, lead, *, emails=None, detail=False):
    emails = emails or {}
    data = {
        "id": req.id, "folio": req.folio, "status": req.status, "status_label": STATUS_LABELS[req.status],
        "created_at": _iso(req.created_at), "event_type": req.event_type, "event_date": _iso(req.event_date),
        "guests": req.guests, "source": req.source, "assigned_to": req.assigned_to,
        "assigned_email": emails.get(req.assigned_to), "next_contact_at": _iso(req.next_contact_at),
        "lead": {"id": lead.id, "full_name": lead.full_name, "email": lead.email, "phone": lead.phone,
                 "whatsapp": lead.whatsapp, "client_id": lead.client_id,
                 "marketing_consent": lead.marketing_consent},
        "quote_id": req.quote_id, "client_id": req.client_id, "event_id": req.event_id,
        "overdue": bool(req.status == "new" and req.created_at <= utc_now() - timedelta(hours=24)),
        # SALES-ADV-01
        "origin": req.origin or "web", "title": req.title,
        "estimated_value": str(req.estimated_value) if req.estimated_value is not None else None,
        "probability": req.probability,
    }
    if detail:
        data.update({"start_time": req.start_time, "end_time": req.end_time, "location": req.location,
                     "budget": str(req.budget) if req.budget is not None else None, "comments": req.comments,
                     "preferred_contact": req.preferred_contact, "utm": req.utm, "referrer_host": req.referrer_host,
                     "privacy_accepted_at": _iso(req.privacy_accepted_at), "lost_reason": req.lost_reason,
                     "first_contact_at": _iso(req.first_contact_at)})
    return data


def list_requests(tenant_id, args):
    query = select(WebQuoteRequest, WebLead).join(WebLead, WebLead.id == WebQuoteRequest.lead_id).where(
        WebQuoteRequest.tenant_id == tenant_id)
    status = args.get("status")
    if status == "open":
        query = query.where(WebQuoteRequest.status.notin_(("won", "lost", "cancelled")))
    elif status == "pending":
        query = query.where(WebQuoteRequest.status.in_(("new", "pending_contact")))
    elif status:
        if status not in REQUEST_STATUSES:
            raise WebsiteError("invalid_status", 422)
        query = query.where(WebQuoteRequest.status == status)
    source = args.get("source")
    if source:
        query = query.where(WebQuoteRequest.source == source[:20])
    search = (args.get("search") or "").strip()[:80]
    if search:
        like = f"%{search}%"
        query = query.where(or_(WebQuoteRequest.folio.like(like), WebLead.full_name.like(like),
                                WebLead.email.like(like), WebLead.phone.like(like)))
    if args.get("assigned") == "me" and args.get("user_id"):
        query = query.where(WebQuoteRequest.assigned_to == args["user_id"])
    page = max(int(args.get("page") or 1), 1)
    per_page = min(max(int(args.get("per_page") or 20), 1), 100)
    total = db.session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.session.execute(query.order_by(WebQuoteRequest.created_at.desc(), WebQuoteRequest.id.desc())
                              .limit(per_page).offset((page - 1) * per_page)).all()
    from app.services.platform_service import _emails
    emails = _emails({r.assigned_to for r, _ in rows} - {None})
    counts = dict(db.session.execute(select(WebQuoteRequest.status, func.count()).where(
        WebQuoteRequest.tenant_id == tenant_id).group_by(WebQuoteRequest.status)).all())
    return {"items": [request_dict(r, lead, emails=emails) for r, lead in rows], "total": total,
            "page": page, "per_page": per_page, "counts": counts}


def _availability(tenant_id, req, items):
    """Análisis interno (no se muestra al visitante). No reserva nada."""
    if req.event_date is None:
        return {"checked": False, "reason": "Sin fecha de evento."}
    from app.services.finance_service import tenant_zone
    from app.services.inventory_reservations import get_availability
    tz = tenant_zone(tenant_id)
    start_local = datetime.combine(req.event_date, time.fromisoformat(req.start_time) if req.start_time else time(0, 0),
                                   tzinfo=tz)
    end_local = datetime.combine(req.event_date, time.fromisoformat(req.end_time) if req.end_time else time(23, 59),
                                 tzinfo=tz)
    if end_local <= start_local:
        end_local = end_local + timedelta(days=1)
    starts = start_local.astimezone(timezone.utc).replace(tzinfo=None)
    ends = end_local.astimezone(timezone.utc).replace(tzinfo=None)
    rows = []
    for ri, ci in items:
        if ci is None:
            rows.append({"name": ri.name_snapshot, "requested": ri.quantity, "status": "unknown"})
            continue
        inventory_id = ci.inventory_item_id
        if inventory_id is None and ci.offer_id:
            inventory_id = db.session.scalar(select(CatalogOffer.inventory_item_id).where(
                CatalogOffer.id == ci.offer_id, CatalogOffer.tenant_id == tenant_id))
        if inventory_id is None:
            rows.append({"name": ri.name_snapshot, "requested": ri.quantity, "status": "service",
                         "message": "Servicio: confirma tu capacidad para la fecha."})
            continue
        result = get_availability(tenant_id, inventory_id, starts, ends)
        if result is None:
            rows.append({"name": ri.name_snapshot, "requested": ri.quantity, "status": "unknown"})
            continue
        available = int(result.get("available", 0))
        rows.append({"name": ri.name_snapshot, "requested": ri.quantity, "available": available,
                     "status": "ok" if available >= ri.quantity else "insufficient"})
    return {"checked": True, "items": rows,
            "message": "Disponibilidad calculada sin reservar; se verifica de nuevo al confirmar la reserva."}


def request_detail(tenant_id, request_id):
    req = _get(tenant_id, request_id)
    lead = db.session.get(WebLead, req.lead_id)
    rows = db.session.execute(select(WebQuoteRequestItem, WebsiteCatalogItem).outerjoin(
        WebsiteCatalogItem, WebsiteCatalogItem.id == WebQuoteRequestItem.catalog_item_id).where(
        WebQuoteRequestItem.request_id == req.id)).all()
    activities = db.session.scalars(select(WebLeadActivity).where(WebLeadActivity.request_id == req.id)
                                    .order_by(WebLeadActivity.created_at.desc(), WebLeadActivity.id.desc())).all()
    from app.services.platform_service import _emails
    emails = _emails({a.actor_id for a in activities} | {req.assigned_to} - {None})
    history = db.session.scalars(select(WebQuoteRequest).where(
        WebQuoteRequest.tenant_id == tenant_id, WebQuoteRequest.lead_id == lead.id, WebQuoteRequest.id != req.id)
        .order_by(WebQuoteRequest.created_at.desc()).limit(10)).all()
    matches = _client_matches(tenant_id, lead) if not lead.client_id else []
    data = request_dict(req, lead, emails=emails, detail=True)
    data.update({
        "items": [{"name": ri.name_snapshot, "quantity": ri.quantity, "catalog_item_id": ri.catalog_item_id,
                   "public_price": str(ci.public_price) if ci and ci.public_price is not None else None}
                  for ri, ci in rows],
        "activities": [{"id": a.id, "kind": a.kind, "body": a.body, "data": a.data,
                        "actor_email": emails.get(a.actor_id), "created_at": _iso(a.created_at)} for a in activities],
        "other_requests": [{"id": h.id, "folio": h.folio, "status": h.status, "created_at": _iso(h.created_at)}
                           for h in history],
        "client_matches": matches,
        "availability": _availability(tenant_id, req, rows),
    })
    return data


def _client_matches(tenant_id, lead):
    conds = []
    if lead.email_norm:
        conds.append(func.lower(Client.email) == lead.email_norm)
    if lead.phone_norm:
        conds.append(Client.phone.like(f"%{lead.phone_norm[-10:]}"))
        conds.append(Client.whatsapp.like(f"%{lead.phone_norm[-10:]}"))
    if not conds:
        return []
    clients = db.session.scalars(select(Client).where(Client.tenant_id == tenant_id, or_(*conds)).limit(5)).all()
    return [{"id": c.id, "name": " ".join(x for x in (c.first_name, c.last_name) if x) or c.business_name,
             "email": c.email, "phone": c.phone} for c in clients]


def _activity(req, actor_id, kind, body=None, data=None):
    db.session.add(WebLeadActivity(tenant_id=req.tenant_id, request_id=req.id, kind=kind, body=body, data=data,
                                   actor_id=actor_id))


def update_request(tenant_id, actor_id, request_id, data):
    if not isinstance(data, dict) or set(data) - {"status", "assigned_to", "next_contact_at", "lost_reason", "quote_id"}:
        raise WebsiteError("invalid_body", 400)
    req = _get(tenant_id, request_id, lock=True)
    changes = {}
    if "status" in data:
        status = data["status"]
        if status not in REQUEST_STATUSES:
            raise WebsiteError("invalid_status", 422)
        if status == "lost":
            reason = data.get("lost_reason")
            if not isinstance(reason, str) or len(reason.strip()) < 3 or len(reason) > 500:
                raise WebsiteError("lost_reason_required", 422)
            req.lost_reason = reason.strip()
        if status != req.status:
            changes["status"] = {"from": req.status, "to": status}
            req.status = status
            if status in ("contacted", "analysis", "quote_sent", "negotiation") and req.first_contact_at is None:
                req.first_contact_at = utc_now()
    if "assigned_to" in data:
        user_id = data["assigned_to"]
        if user_id is not None:
            if isinstance(user_id, bool) or not isinstance(user_id, int) or db.session.scalar(select(Membership.id).where(
                    Membership.tenant_id == tenant_id, Membership.user_id == user_id,
                    Membership.status == "active")) is None:
                raise WebsiteError("invalid_assignee", 422)
        if user_id != req.assigned_to:
            changes["assigned_to"] = {"from": req.assigned_to, "to": user_id}
            req.assigned_to = user_id
    if "next_contact_at" in data:
        raw = data["next_contact_at"]
        if raw is None:
            req.next_contact_at = None
        else:
            try:
                value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            except ValueError:
                raise WebsiteError("invalid_field", 422, field="next_contact_at")
            if value.tzinfo is not None:
                value = value.astimezone(timezone.utc).replace(tzinfo=None)
            req.next_contact_at = value
        changes["next_contact_at"] = _iso(req.next_contact_at)
    if "quote_id" in data:
        quote_id = data["quote_id"]
        quote = db.session.scalar(select(Quote).where(Quote.id == quote_id, Quote.tenant_id == tenant_id)) \
            if isinstance(quote_id, int) and not isinstance(quote_id, bool) else None
        if quote is None or (req.event_id and quote.event_id != req.event_id):
            raise WebsiteError("invalid_quote", 422)
        req.quote_id, req.client_id, req.event_id = quote.id, quote.client_id, quote.event_id
        if req.status in ("new", "pending_contact", "contacted", "analysis"):
            req.status = "quote_sent" if quote.status == "sent" else "analysis"
        changes["quote_id"] = quote.id
    if changes:
        req.updated_at = utc_now()
        _activity(req, actor_id, "status", "Actualización de la solicitud", changes)
    return req


def add_activity(tenant_id, actor_id, request_id, data):
    if not isinstance(data, dict):
        raise WebsiteError("invalid_body", 400)
    kind = data.get("kind")
    body = data.get("body")
    if kind not in ACTIVITY_KINDS:
        raise WebsiteError("invalid_kind", 422)
    if not isinstance(body, str) or not 1 <= len(body.strip()) <= 2000:
        raise WebsiteError("invalid_field", 422, field="body")
    req = _get(tenant_id, request_id)
    _activity(req, actor_id, kind, body.strip())
    if kind in ("call", "whatsapp", "email") and req.first_contact_at is None:
        req.first_contact_at = utc_now()
        if req.status in ("new", "pending_contact"):
            req.status = "contacted"
    return req


def _split_name(full_name):
    parts = full_name.split()
    return (parts[0][:100], " ".join(parts[1:])[:150] or None) if parts else ("Prospecto", None)


def convert_to_client(tenant_id, actor_id, request_id, data):
    """Liga el prospecto a un cliente existente de la empresa o crea uno nuevo (acción explícita)."""
    req = _get(tenant_id, request_id, lock=True)
    lead = db.session.get(WebLead, req.lead_id)
    client_id = (data or {}).get("client_id")
    if client_id is not None:
        client = db.session.scalar(select(Client).where(Client.id == client_id, Client.tenant_id == tenant_id)) \
            if isinstance(client_id, int) and not isinstance(client_id, bool) else None
        if client is None:
            raise WebsiteError("client_not_found", 404)
        created = False
    elif lead.client_id:
        client = db.session.get(Client, lead.client_id)
        created = False
    else:
        first, last = _split_name(lead.full_name)
        client = Client(tenant_id=tenant_id, client_type="individual", first_name=first, last_name=last,
                        email=lead.email, phone=lead.phone, whatsapp=lead.whatsapp, status="active",
                        notes=f"Prospecto web {req.folio}")
        db.session.add(client)
        db.session.flush()
        created = True
    lead.client_id = client.id
    req.client_id = client.id
    _activity(req, actor_id, "system", "Cliente creado desde la solicitud." if created else "Prospecto ligado a un cliente.",
              {"client_id": client.id, "created": created})
    return client, created


def quote_draft(tenant_id, actor_id, request_id):
    """Prepara el borrador para el formulario de cotización existente: liga/crea cliente y un evento
    en BORRADOR (no confirmado, no reserva) y propone partidas con precios del motor actual."""
    req = _get(tenant_id, request_id, lock=True)
    if req.event_date is None:
        raise WebsiteError("event_date_required", 422)
    if req.client_id is None:
        client, _ = convert_to_client(tenant_id, actor_id, request_id, {})
    else:
        client = db.session.get(Client, req.client_id)
    if req.event_id is None:
        from app.services.finance_service import tenant_zone
        tz = tenant_zone(tenant_id)
        start = datetime.combine(req.event_date, time.fromisoformat(req.start_time) if req.start_time else time(12, 0),
                                 tzinfo=tz)
        end = datetime.combine(req.event_date, time.fromisoformat(req.end_time) if req.end_time else time(23, 0),
                               tzinfo=tz)
        if end <= start:
            end += timedelta(days=1)
        event = Event(tenant_id=tenant_id, client_id=client.id, status="draft",
                      name=f"{req.event_type or 'Evento'} — {client.first_name}"[:180],
                      event_type=(req.event_type or "social")[:50],
                      description=f"Solicitud web {req.folio}", location=req.location,
                      estimated_guests=req.guests,
                      starts_at=start.astimezone(timezone.utc).replace(tzinfo=None),
                      ends_at=end.astimezone(timezone.utc).replace(tzinfo=None))
        db.session.add(event)
        db.session.flush()
        req.event_id = event.id
        _activity(req, actor_id, "system", "Evento en borrador creado para cotizar.", {"event_id": event.id})
    rows = db.session.execute(select(WebQuoteRequestItem, WebsiteCatalogItem).outerjoin(
        WebsiteCatalogItem, WebsiteCatalogItem.id == WebQuoteRequestItem.catalog_item_id).where(
        WebQuoteRequestItem.request_id == req.id)).all()
    items = []
    for ri, ci in rows:
        if ci is not None and ci.offer_id:
            offer = db.session.get(CatalogOffer, ci.offer_id)
            row = {"offer_id": ci.offer_id, "quantity": ri.quantity, "description": ci.public_name,
                   "item_type": "inventory" if offer and offer.fulfillment_type == "inventory" else "service"}
            if offer is not None and offer.unit_price is not None:
                row["unit_price"] = str(offer.unit_price)
            elif row["item_type"] == "service":
                row["price_pending"] = True
            items.append(row)
        elif ci is not None and ci.inventory_item_id:
            inv = db.session.get(InventoryItem, ci.inventory_item_id)
            price = inv.rental_price if inv and inv.rental_price is not None else ci.public_price
            items.append({"item_type": "inventory", "inventory_item_id": ci.inventory_item_id,
                          "description": ci.public_name, "quantity": ri.quantity,
                          "unit_price": str(price if price is not None else "0")})
        else:
            items.append({"item_type": "custom", "description": ri.name_snapshot, "quantity": ri.quantity,
                          "unit_price": "0"})
    notes = "\n".join(x for x in (
        f"Solicitud web {req.folio}", req.guests and f"Invitados: {req.guests}",
        req.location and f"Ubicación: {req.location}", req.comments and f"Comentarios: {req.comments}") if x)
    return {"request_id": req.id, "client_id": client.id, "event_id": req.event_id, "items": items,
            "notes": notes[:2000], "valid_until": (utc_now().date() + timedelta(days=15)).isoformat()}
