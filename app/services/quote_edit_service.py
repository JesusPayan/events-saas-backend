"""SALES-ADV-02: edición de cotizaciones con versiones, duplicado y plantillas.

- Solo se editan cotizaciones en ``draft`` o ``sent``. Antes de aplicar cambios se guarda una versión con la
  foto completa anterior (``quote_versions``); las partidas nuevas se validan igual que al crear.
- Cotizaciones con partidas de la red (NET-01) no se editan: cambiarlas descartaría la respuesta del
  proveedor. Se duplican y se cancela la original.
- Duplicar y usar plantillas pasan por ``create_quote``: mismas validaciones, permisos y módulos.
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select

from app.extensions import db
from app.models.quote import Quote
from app.models.quote_item import QuoteItem
from app.models.quote_status_history import QuoteStatusHistory
from app.models.quote_template import QuoteTemplate
from app.models.quote_version import QuoteVersion
from app.services.quote_calculator import money
from app.services.quote_service import create_quote, serialize_quote
from app.services.quote_validation import QuoteValidationError, validate_quote

EDITABLE = ("draft", "sent")
MAX_TEMPLATES_ITEMS = 200


def _locked(tenant_id, quote_id):
    quote = db.session.scalar(select(Quote).where(Quote.id == quote_id, Quote.tenant_id == tenant_id)
                              .with_for_update())
    if quote is None:
        raise QuoteValidationError({"quote": "not_found"}, 404)
    return quote


def item_payload(item):
    """Convierte una partida guardada al formato de entrada de ``POST /quotes``."""
    common = {"description": item.description, "quantity": str(item.quantity),
              "discount_amount": str(item.discount_amount), "tax_rate": str(item.tax_rate)}
    details = item.service_details or {}
    extra = {}
    for key in ("guests", "hours"):
        if details.get(key) not in (None, ""):
            extra[key] = details[key]
    if details.get("notes"):
        extra["service_notes"] = details["notes"]
    pending = item.price_status == "pending"
    if item.network_offer_id:
        data = {"network_offer_id": item.network_offer_id, **common, **extra}
        if not pending:
            data["unit_price"] = str(item.unit_price)
        return data
    if item.offer_id:
        data = {"offer_id": item.offer_id, **common, **extra}
        if not pending:
            data["unit_price"] = str(item.unit_price)
        return data
    if item.bundle_id:
        return {"bundle_id": item.bundle_id, **common, "unit_price": str(item.unit_price)}
    data = {"item_type": item.item_type, **common, "unit_price": str(item.unit_price)}
    if item.item_type == "inventory":
        data["inventory_item_id"] = item.inventory_item_id
    if pending and item.item_type in ("service", "custom"):
        data["price_pending"] = True
    return data


def _payload_items(quote):
    return [item_payload(i) for i in sorted(quote.items, key=lambda r: (r.sort_order, r.id))]


def _next_version(tenant_id, quote_id):
    current = db.session.scalar(select(func.max(QuoteVersion.version_number)).where(
        QuoteVersion.tenant_id == tenant_id, QuoteVersion.quote_id == quote_id)) or 0
    return current + 1


def edit_quote(tenant_id, quote_id, user_id, data):
    if not isinstance(data, dict):
        raise QuoteValidationError({"body": "invalid_json"})
    allowed = {"valid_until", "notes", "terms_conditions", "items", "change_note"}
    unknown = set(data) - allowed
    if unknown:
        raise QuoteValidationError({key: "not_editable" if key in ("client_id", "event_id") else "unknown_field"
                                    for key in unknown})
    quote = _locked(tenant_id, quote_id)
    if quote.status not in EDITABLE:
        raise QuoteValidationError({"quote": "not_editable", "status": quote.status}, 409)
    if any(i.supplier_tenant_id for i in quote.items):
        raise QuoteValidationError({"quote": "network_items_locked"}, 409)
    note = data.get("change_note")
    if note is not None and (not isinstance(note, str) or len(note) > 500):
        raise QuoteValidationError({"change_note": "invalid"})

    payload = {
        "client_id": quote.client_id, "event_id": quote.event_id,
        "valid_until": data["valid_until"] if "valid_until" in data else (
            quote.valid_until.isoformat() if quote.valid_until else None),
        "notes": data["notes"] if "notes" in data else quote.notes,
        "terms_conditions": data["terms_conditions"] if "terms_conditions" in data else quote.terms_conditions,
        "items": data["items"] if "items" in data else _payload_items(quote),
    }
    cleaned = validate_quote(payload, tenant_id)
    items = cleaned.pop("items")
    if any(i.get("supplier_tenant_id") for i in items):
        raise QuoteValidationError({"items": "network_items_require_new_quote"}, 409)

    # Foto completa antes de cambiar.
    version = _next_version(tenant_id, quote.id)
    db.session.add(QuoteVersion(tenant_id=tenant_id, quote_id=quote.id, version_number=version,
                                snapshot=serialize_quote(quote, include_items=True), created_by=user_id))

    subtotal = money(sum((i["subtotal"] for i in items), Decimal("0.00")))
    discount = money(sum((i["discount_amount"] for i in items), Decimal("0.00")))
    tax = money(sum((i["tax_amount"] for i in items), Decimal("0.00")))
    total = money(subtotal - discount + tax)
    if max(subtotal, discount, tax, total) > Decimal("999999999999.99"):
        raise QuoteValidationError({"items": "quote_total_out_of_range"})

    for item in list(quote.items):
        db.session.delete(item)
    db.session.flush()
    for item_data in items:
        db.session.add(QuoteItem(tenant_id=tenant_id, quote_id=quote.id, **item_data))
    quote.valid_until = cleaned["valid_until"]
    quote.notes = cleaned["notes"]
    quote.terms_conditions = cleaned["terms_conditions"]
    quote.subtotal, quote.discount_total, quote.tax_total, quote.total = subtotal, discount, tax, total
    text = f"Cotización editada; la versión anterior se guardó como v{version}."
    if note and note.strip():
        text += f" {note.strip()}"
    db.session.add(QuoteStatusHistory(tenant_id=tenant_id, quote_id=quote.id, previous_status=quote.status,
                                      new_status=quote.status, notes=text, changed_by=user_id))
    db.session.flush()
    db.session.expire(quote, ["items"])
    return quote, version


def list_versions(tenant_id, quote_id):
    if db.session.scalar(select(Quote.id).where(Quote.id == quote_id, Quote.tenant_id == tenant_id)) is None:
        raise QuoteValidationError({"quote": "not_found"}, 404)
    rows = db.session.scalars(select(QuoteVersion).where(
        QuoteVersion.tenant_id == tenant_id, QuoteVersion.quote_id == quote_id)
        .order_by(QuoteVersion.version_number.desc())).all()
    return [{"version_number": v.version_number, "created_at": v.created_at.isoformat() if v.created_at else None,
             "created_by": v.created_by, "total": (v.snapshot or {}).get("total"),
             "item_count": len((v.snapshot or {}).get("items") or [])} for v in rows]


def get_version(tenant_id, quote_id, number):
    row = db.session.scalar(select(QuoteVersion).where(
        QuoteVersion.tenant_id == tenant_id, QuoteVersion.quote_id == quote_id,
        QuoteVersion.version_number == number))
    if row is None:
        raise QuoteValidationError({"version": "not_found"}, 404)
    return {"version_number": row.version_number, "created_at": row.created_at.isoformat() if row.created_at else None,
            "created_by": row.created_by, "snapshot": row.snapshot}


def duplicate_quote(tenant_id, quote_id, user_id, data):
    data = data or {}
    if not isinstance(data, dict) or set(data) - {"client_id", "event_id"}:
        raise QuoteValidationError({"body": "invalid_fields"})
    source = db.session.scalar(select(Quote).where(Quote.id == quote_id, Quote.tenant_id == tenant_id))
    if source is None:
        raise QuoteValidationError({"quote": "not_found"}, 404)
    new_id = create_quote(tenant_id, user_id, {
        "client_id": data.get("client_id", source.client_id), "event_id": data.get("event_id", source.event_id),
        "notes": source.notes, "terms_conditions": source.terms_conditions, "items": _payload_items(source)})
    db.session.add(QuoteStatusHistory(tenant_id=tenant_id, quote_id=new_id, previous_status="draft",
                                      new_status="draft", notes=f"Duplicada de {source.quote_number}",
                                      changed_by=user_id))
    return new_id


# ---------------------------------------------------------------- plantillas

def _template(tenant_id, template_id):
    row = db.session.scalar(select(QuoteTemplate).where(
        QuoteTemplate.id == template_id, QuoteTemplate.tenant_id == tenant_id))
    if row is None:
        raise QuoteValidationError({"template": "not_found"}, 404)
    return row


def _clean_template(data, *, partial=False):
    if not isinstance(data, dict) or set(data) - {"name", "description", "items", "notes", "terms_conditions",
                                                   "is_active"}:
        raise QuoteValidationError({"body": "invalid_fields"})
    out, errors = {}, {}
    if "name" in data or not partial:
        name = data.get("name")
        if not isinstance(name, str) or not 2 <= len(name.strip()) <= 120:
            errors["name"] = "invalid"
        else:
            out["name"] = name.strip()
    for field, limit in (("description", 500), ("notes", 20000), ("terms_conditions", 20000)):
        if field in data:
            value = data[field]
            if value is not None and (not isinstance(value, str) or len(value) > limit):
                errors[field] = "invalid"
            else:
                out[field] = value.strip() or None if isinstance(value, str) else None
    if "items" in data or not partial:
        items = data.get("items")
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_TEMPLATES_ITEMS \
                or not all(isinstance(i, dict) for i in items):
            errors["items"] = "required_nonempty_list"
        else:
            out["items"] = items
    if "is_active" in data:
        if not isinstance(data["is_active"], bool):
            errors["is_active"] = "invalid"
        else:
            out["is_active"] = data["is_active"]
    if errors:
        raise QuoteValidationError(errors)
    return out


def _unique_name(tenant_id, name, exclude_id=None):
    query = select(QuoteTemplate.id).where(QuoteTemplate.tenant_id == tenant_id, QuoteTemplate.name == name)
    if exclude_id:
        query = query.where(QuoteTemplate.id != exclude_id)
    if db.session.scalar(query):
        raise QuoteValidationError({"name": "duplicate"}, 409)


def list_templates(tenant_id, include_inactive=False):
    query = select(QuoteTemplate).where(QuoteTemplate.tenant_id == tenant_id)
    if not include_inactive:
        query = query.where(QuoteTemplate.is_active.is_(True))
    return [t.to_dict() for t in db.session.scalars(query.order_by(QuoteTemplate.name)).all()]


def create_template(tenant_id, user_id, data):
    clean = _clean_template(data)
    _unique_name(tenant_id, clean["name"])
    row = QuoteTemplate(tenant_id=tenant_id, created_by=user_id, **clean)
    db.session.add(row)
    db.session.flush()
    return row


def template_from_quote(tenant_id, quote_id, user_id, data):
    if not isinstance(data, dict) or set(data) - {"name", "description"}:
        raise QuoteValidationError({"body": "invalid_fields"})
    quote = db.session.scalar(select(Quote).where(Quote.id == quote_id, Quote.tenant_id == tenant_id))
    if quote is None:
        raise QuoteValidationError({"quote": "not_found"}, 404)
    # Las partidas de la red dependen de la respuesta de otra organización: no se guardan en plantillas.
    items = [item_payload(i) for i in sorted(quote.items, key=lambda r: (r.sort_order, r.id))
             if not i.network_offer_id]
    return create_template(tenant_id, user_id, {"name": data.get("name"), "description": data.get("description"),
                                                "items": items, "notes": quote.notes,
                                                "terms_conditions": quote.terms_conditions})


def update_template(tenant_id, template_id, data):
    row = _template(tenant_id, template_id)
    clean = _clean_template(data, partial=True)
    if "name" in clean:
        _unique_name(tenant_id, clean["name"], exclude_id=row.id)
    for key, value in clean.items():
        setattr(row, key, value)
    db.session.flush()
    return row


def get_template(tenant_id, template_id):
    return _template(tenant_id, template_id)
