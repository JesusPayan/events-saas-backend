"""SALES-ADV-01: pipeline de ventas (Kanban) sobre las solicitudes de cotización (ADR-C10).

Cada ``WebQuoteRequest`` es una oportunidad: las del sitio público (origin = web) y las que captura el
equipo (origin = manual). El estado de la solicitud es la etapa del tablero. El valor de una oportunidad es:
el capturado (``estimated_value``); si no hay, el total de su cotización vinculada; si no, el presupuesto
indicado por el cliente. La probabilidad capturada tiene prioridad sobre la de la etapa. No se inventan
valores: sin dato, la oportunidad cuenta con valor 0 y se marca ``value_source = none``.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import or_, select

from app.extensions import db
from app.models.identity import Membership
from app.models.quote import Quote
from app.models.website import SOURCES, WebLead, WebQuoteRequest
from app.services import website_crm_service as crm
from app.services.website_service import WebsiteError, norm_email, norm_phone

# Etapas visibles del tablero (``cancelled`` queda fuera; se consulta en la lista de solicitudes).
STAGES = ("new", "pending_contact", "contacted", "analysis", "quote_sent", "negotiation", "won", "lost")
OPEN_STAGES = STAGES[:6]
DEFAULT_PROBABILITY = {"new": 10, "pending_contact": 10, "contacted": 20, "analysis": 30, "quote_sent": 50,
                       "negotiation": 70, "won": 100, "lost": 0}
CENT = Decimal("0.01")
MAX_VALUE = Decimal("999999999999.99")


def _money(value):
    return format(Decimal(value).quantize(CENT), "f")


def _parse_value(raw, field="estimated_value"):
    if raw is None:
        return None
    try:
        if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
            raise ValueError
        value = Decimal(str(raw))
        if not value.is_finite() or value < 0 or value > MAX_VALUE or value.as_tuple().exponent < -2:
            raise ValueError
        return value
    except (InvalidOperation, ValueError):
        raise WebsiteError("invalid_field", 422, field=field)


def _parse_probability(raw):
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or not 0 <= raw <= 100:
        raise WebsiteError("invalid_field", 422, field="probability")
    return raw


def _card(req, lead, quote_totals, emails):
    if req.estimated_value is not None:
        value, source = Decimal(req.estimated_value), "estimated"
    elif req.quote_id and req.quote_id in quote_totals:
        value, source = Decimal(quote_totals[req.quote_id]), "quote"
    elif req.budget is not None:
        value, source = Decimal(req.budget), "budget"
    else:
        value, source = Decimal("0"), "none"
    probability = req.probability if req.probability is not None else DEFAULT_PROBABILITY[req.status]
    return {
        "id": req.id, "folio": req.folio, "stage": req.status, "origin": req.origin or "web",
        "title": req.title or req.event_type or None, "lead_name": lead.full_name, "lead_id": lead.id,
        "event_date": req.event_date.isoformat() if req.event_date else None, "guests": req.guests,
        "source": req.source, "assigned_to": req.assigned_to, "assigned_email": emails.get(req.assigned_to),
        "next_contact_at": req.next_contact_at.isoformat() if req.next_contact_at else None,
        "quote_id": req.quote_id, "client_id": req.client_id,
        "value": _money(value), "value_source": source,
        "probability": probability, "probability_is_default": req.probability is None,
        "weighted_value": _money(value * probability / 100),
        "updated_at": req.updated_at.isoformat() if req.updated_at else None,
    }


def pipeline(tenant_id, args):
    query = select(WebQuoteRequest, WebLead).join(WebLead, WebLead.id == WebQuoteRequest.lead_id).where(
        WebQuoteRequest.tenant_id == tenant_id, WebQuoteRequest.status.in_(STAGES))
    if args.get("assigned") == "me" and args.get("user_id"):
        query = query.where(WebQuoteRequest.assigned_to == args["user_id"])
    elif args.get("assigned") == "none":
        query = query.where(WebQuoteRequest.assigned_to.is_(None))
    source = args.get("source")
    if source:
        query = query.where(WebQuoteRequest.source == source[:20])
    origin = args.get("origin")
    if origin in ("web", "manual"):
        query = query.where(WebQuoteRequest.origin == origin)
    search = (args.get("search") or "").strip()[:80]
    if search:
        like = f"%{search}%"
        query = query.where(or_(WebQuoteRequest.folio.like(like), WebQuoteRequest.title.like(like),
                                WebLead.full_name.like(like), WebLead.email.like(like)))
    rows = db.session.execute(query.order_by(WebQuoteRequest.updated_at.desc(), WebQuoteRequest.id.desc())
                              .limit(1000)).all()
    quote_ids = {r.quote_id for r, _ in rows if r.quote_id}
    quote_totals = dict(db.session.execute(select(Quote.id, Quote.total).where(
        Quote.tenant_id == tenant_id, Quote.id.in_(quote_ids))).all()) if quote_ids else {}
    from app.services.platform_service import _emails
    emails = _emails({r.assigned_to for r, _ in rows} - {None})

    columns = {stage: {"stage": stage, "label": crm.STATUS_LABELS[stage],
                       "default_probability": DEFAULT_PROBABILITY[stage], "cards": [],
                       "count": 0, "value": Decimal("0"), "weighted_value": Decimal("0")} for stage in STAGES}
    for req, lead in rows:
        card = _card(req, lead, quote_totals, emails)
        col = columns[req.status]
        col["cards"].append(card)
        col["count"] += 1
        col["value"] += Decimal(card["value"])
        col["weighted_value"] += Decimal(card["weighted_value"])
    open_cols = [columns[s] for s in OPEN_STAGES]
    totals = {"open_count": sum(c["count"] for c in open_cols),
              "open_value": _money(sum((c["value"] for c in open_cols), Decimal("0"))),
              "open_weighted_value": _money(sum((c["weighted_value"] for c in open_cols), Decimal("0"))),
              "won_count": columns["won"]["count"], "won_value": _money(columns["won"]["value"]),
              "lost_count": columns["lost"]["count"]}
    closed = columns["won"]["count"] + columns["lost"]["count"]
    totals["win_rate"] = round(columns["won"]["count"] * 100 / closed, 1) if closed else None
    for col in columns.values():
        col["value"], col["weighted_value"] = _money(col["value"]), _money(col["weighted_value"])
    return {"currency": "MXN", "columns": [columns[s] for s in STAGES], "totals": totals,
            "truncated": len(rows) == 1000}


def _folio():
    return f"OPP-{date.today():%Y%m%d}-{secrets.token_hex(3).upper()}"


def create_opportunity(tenant_id, actor_id, data):
    """Oportunidad capturada por el equipo (llamada, visita, recomendación…)."""
    allowed = {"full_name", "email", "phone", "whatsapp", "title", "event_type", "event_date", "guests",
               "location", "estimated_value", "probability", "source", "assigned_to", "next_contact_at",
               "comments", "stage"}
    if not isinstance(data, dict) or set(data) - allowed:
        raise WebsiteError("invalid_body", 400)
    name = data.get("full_name")
    if not isinstance(name, str) or not 2 <= len(name.strip()) <= 180:
        raise WebsiteError("invalid_field", 422, field="full_name")
    texts = {}
    for field, limit in (("email", 254), ("phone", 30), ("whatsapp", 30), ("title", 180), ("event_type", 60),
                         ("location", 255), ("comments", 2000)):
        value = data.get(field)
        if value is not None and (not isinstance(value, str) or len(value) > limit):
            raise WebsiteError("invalid_field", 422, field=field)
        texts[field] = value.strip() or None if isinstance(value, str) else None
    email_norm = norm_email(texts["email"])
    if email_norm and "@" not in email_norm:
        raise WebsiteError("invalid_field", 422, field="email")
    phone_norm = norm_phone(texts["phone"] or texts["whatsapp"])
    source = data.get("source") or "direct"
    if source not in SOURCES:
        raise WebsiteError("invalid_field", 422, field="source")
    stage = data.get("stage") or "new"
    if stage not in OPEN_STAGES:
        raise WebsiteError("invalid_field", 422, field="stage")
    guests = data.get("guests")
    if guests is not None and (isinstance(guests, bool) or not isinstance(guests, int) or not 1 <= guests <= 100000):
        raise WebsiteError("invalid_field", 422, field="guests")
    event_date = None
    if data.get("event_date"):
        try:
            event_date = date.fromisoformat(str(data["event_date"]))
        except ValueError:
            raise WebsiteError("invalid_field", 422, field="event_date")
    value = _parse_value(data.get("estimated_value"))
    probability = _parse_probability(data.get("probability"))

    lead = None
    if email_norm:
        lead = db.session.scalar(select(WebLead).where(WebLead.tenant_id == tenant_id,
                                                       WebLead.email_norm == email_norm))
    if lead is None and phone_norm:
        lead = db.session.scalar(select(WebLead).where(WebLead.tenant_id == tenant_id,
                                                       WebLead.phone_norm == phone_norm))
    if lead is None:
        lead = WebLead(tenant_id=tenant_id, full_name=name.strip(), email=texts["email"], email_norm=email_norm,
                       phone=texts["phone"], phone_norm=phone_norm, whatsapp=texts["whatsapp"])
        db.session.add(lead)
        db.session.flush()
    req = WebQuoteRequest(
        tenant_id=tenant_id, lead_id=lead.id, folio=_folio(), status=stage, origin="manual",
        title=texts["title"], event_type=texts["event_type"], event_date=event_date, guests=guests,
        location=texts["location"], comments=texts["comments"], source=source,
        estimated_value=value, probability=probability, privacy_accepted_at=None,
        dedupe_hash=hashlib.sha256(f"manual:{secrets.token_hex(16)}".encode()).hexdigest())
    db.session.add(req)
    db.session.flush()
    extra = {k: data[k] for k in ("assigned_to", "next_contact_at") if data.get(k) is not None}
    if extra:
        crm.update_request(tenant_id, actor_id, req.id, extra)
    crm._activity(req, actor_id, "system", "Oportunidad registrada por el equipo", {"origin": "manual"})
    return req


def update_opportunity(tenant_id, actor_id, request_id, data):
    """Etapa (con motivo si se pierde), valor, probabilidad, título, responsable y próximo contacto."""
    own = {"estimated_value", "probability", "title"}
    shared = {"status", "assigned_to", "next_contact_at", "lost_reason"}
    if not isinstance(data, dict) or not data or set(data) - own - shared:
        raise WebsiteError("invalid_body", 400)
    if "status" in data and data["status"] not in STAGES:
        raise WebsiteError("invalid_status", 422)
    req = crm._get(tenant_id, request_id, lock=True)
    changes = {}
    if "estimated_value" in data:
        value = _parse_value(data["estimated_value"])
        if value != req.estimated_value:
            changes["estimated_value"] = None if value is None else _money(value)
            req.estimated_value = value
    if "probability" in data:
        probability = _parse_probability(data["probability"])
        if probability != req.probability:
            changes["probability"] = probability
            req.probability = probability
    if "title" in data:
        title = data["title"]
        if title is not None and (not isinstance(title, str) or len(title) > 180):
            raise WebsiteError("invalid_field", 422, field="title")
        req.title = title.strip() or None if isinstance(title, str) else None
        changes["title"] = req.title
    passthrough = {k: data[k] for k in shared if k in data}
    if passthrough:
        crm.update_request(tenant_id, actor_id, req.id, passthrough)
    if changes:
        req.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        crm._activity(req, actor_id, "status", "Actualización de la oportunidad", changes)
    return req


def assignees(tenant_id):
    from app.services.platform_service import _emails
    ids = set(db.session.scalars(select(Membership.user_id).where(
        Membership.tenant_id == tenant_id, Membership.status == "active")).all())
    emails = _emails(ids)
    return [{"user_id": uid, "email": emails.get(uid)} for uid in sorted(ids)]
