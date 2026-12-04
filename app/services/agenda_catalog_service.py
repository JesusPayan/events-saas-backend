"""AGENDA-CATALOG-01: catálogo de servicios de EasiAcc Agenda (categorías, servicios, variantes, sucursales y
recursos requeridos).

Reglas:
- Todo filtrado por ``tenant_id``; ids de otra empresa responden 404.
- Duración 5–720 min (múltiplos de 5); buffers 0–240 min; precio 0–999,999.99 en MXN o USD (sin conversión).
- Anticipo: ``none``; ``fixed`` (monto, no mayor que el precio del servicio ni de sus variantes activas);
  ``percent`` (1–100 % del precio de la opción elegida).
- ``max_clients`` > 1 = clase o servicio grupal (varios clientes en el mismo horario).
- Los recursos se piden **por tipo** (``room``, ``chair``…); el motor (S4) asigna uno libre de la sucursal.
- Servicios se desactivan, nunca se borran; categorías solo se eliminan sin servicios. Todo se audita.
"""
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select

from app.extensions import db
from app.models.agenda_catalog import (
    AgendaProfessionalService, AgendaService, AgendaServiceBranch, AgendaServiceCategory, AgendaServiceResource,
    AgendaServiceVariant,
)
from app.models.branches import Branch
from app.services.branch_service import RESOURCE_TYPES, STATUSES, BranchError, _audit, _text

CURRENCIES = ("MXN", "USD")
DEPOSIT_TYPES = ("none", "fixed", "percent")
MAX_PRICE = Decimal("999999.99")
MAX_VARIANTS = 20

SERVICE_FIELDS = {"name", "description", "category_id", "duration_minutes", "buffer_before_minutes",
                  "buffer_after_minutes", "price", "currency", "deposit_type", "deposit_value", "max_clients",
                  "online_booking", "status", "sort_order", "branch_ids", "resources", "variants"}


class CatalogError(BranchError):
    """Mismo formato de error que sucursales (``error`` + datos extra)."""


# ---------------------------------------------------------------------------------------------- validadores

def money(value, field, *, allow_none=False):
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise CatalogError("invalid_amount", field=field)
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise CatalogError("invalid_amount", field=field) from None
    if not amount.is_finite() or amount < 0 or amount > MAX_PRICE or amount != amount.quantize(Decimal("0.01")):
        raise CatalogError("invalid_amount", field=field)
    return amount.quantize(Decimal("0.01"))


def integer(value, field, low, high, *, step=1, error="invalid_number"):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high or value % step:
        raise CatalogError(error, field=field, min=low, max=high)
    return value


def duration(value, field):
    return integer(value, field, 5, 720, step=5, error="invalid_duration")


def boolean(value, field):
    if not isinstance(value, bool):
        raise CatalogError("invalid_field", field=field)
    return value


def id_list(value, field, max_items=100):
    if not isinstance(value, list) or len(value) > max_items or any(
            isinstance(v, bool) or not isinstance(v, int) for v in value):
        raise CatalogError("invalid_field", field=field)
    return sorted(set(value))


# ---------------------------------------------------------------------------------------------- categorías

def serialize_category(row, count=None):
    data = {"id": row.id, "name": row.name, "sort_order": row.sort_order}
    if count is not None:
        data["service_count"] = count
    return data


def list_categories(tenant_id):
    counts = dict(db.session.execute(select(AgendaService.category_id, func.count()).where(
        AgendaService.tenant_id == tenant_id, AgendaService.category_id.is_not(None))
        .group_by(AgendaService.category_id)).all())
    rows = db.session.scalars(select(AgendaServiceCategory).where(AgendaServiceCategory.tenant_id == tenant_id)
                              .order_by(AgendaServiceCategory.sort_order, AgendaServiceCategory.name)).all()
    return [serialize_category(r, counts.get(r.id, 0)) for r in rows]


def _category(tenant_id, category_id, *, lock=False):
    query = select(AgendaServiceCategory).where(AgendaServiceCategory.tenant_id == tenant_id,
                                                AgendaServiceCategory.id == category_id)
    row = db.session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise CatalogError("category_not_found", 404)
    return row


def save_category(tenant_id, actor_id, payload, category_id=None):
    if not isinstance(payload, dict) or not payload or set(payload) - {"name", "sort_order"}:
        raise CatalogError("invalid_fields")
    row = _category(tenant_id, category_id, lock=True) if category_id else AgendaServiceCategory(tenant_id=tenant_id)
    if "name" in payload or category_id is None:
        name = _text(payload.get("name"), "name", 80, required=True)
        taken = db.session.scalar(select(AgendaServiceCategory.id).where(
            AgendaServiceCategory.tenant_id == tenant_id, func.lower(AgendaServiceCategory.name) == name.lower(),
            *([AgendaServiceCategory.id != row.id] if row.id else [])))
        if taken:
            raise CatalogError("category_name_taken", 409)
        row.name = name
    if "sort_order" in payload:
        row.sort_order = integer(payload["sort_order"], "sort_order", 0, 9999)
    if category_id is None:
        db.session.add(row)
    db.session.flush()
    _audit(actor_id, "agenda.category.created" if category_id is None else "agenda.category.updated", tenant_id,
           "agenda_category", row.id, {"name": row.name, "sort_order": row.sort_order})
    db.session.commit()
    return serialize_category(row)


def delete_category(tenant_id, actor_id, category_id):
    row = _category(tenant_id, category_id, lock=True)
    used = db.session.scalar(select(func.count()).select_from(AgendaService).where(
        AgendaService.tenant_id == tenant_id, AgendaService.category_id == row.id))
    if used:
        raise CatalogError("category_in_use", 409, service_count=used)
    _audit(actor_id, "agenda.category.deleted", tenant_id, "agenda_category", row.id, {"name": row.name})
    db.session.delete(row)
    db.session.commit()


# ---------------------------------------------------------------------------------------------- servicios

def _variants(service):
    return db.session.scalars(select(AgendaServiceVariant).where(
        AgendaServiceVariant.tenant_id == service.tenant_id, AgendaServiceVariant.service_id == service.id)
        .order_by(AgendaServiceVariant.sort_order, AgendaServiceVariant.id)).all()


def _service_branch_ids(service):
    return sorted(db.session.scalars(select(AgendaServiceBranch.branch_id).where(
        AgendaServiceBranch.tenant_id == service.tenant_id, AgendaServiceBranch.service_id == service.id)).all())


def _service_resources(service):
    return [{"resource_type": r.resource_type, "quantity": r.quantity} for r in db.session.scalars(
        select(AgendaServiceResource).where(AgendaServiceResource.tenant_id == service.tenant_id,
                                            AgendaServiceResource.service_id == service.id)
        .order_by(AgendaServiceResource.resource_type)).all()]


def deposit_for(service, price):
    """Anticipo de una opción con ``price`` (el del servicio, variante o especial del profesional)."""
    if service.deposit_type == "fixed":
        return min(Decimal(service.deposit_value), Decimal(price))
    if service.deposit_type == "percent":
        return (Decimal(price) * Decimal(service.deposit_value) / 100).quantize(Decimal("0.01"))
    return Decimal("0.00")


def serialize_variant(service, v):
    return {"id": v.id, "name": v.name, "duration_minutes": v.duration_minutes, "price": str(v.price),
            "deposit_amount": str(deposit_for(service, v.price)), "status": v.status, "sort_order": v.sort_order}


def serialize_service(service, *, detail=True):
    data = {
        "id": service.id, "name": service.name, "description": service.description,
        "category_id": service.category_id, "duration_minutes": service.duration_minutes,
        "buffer_before_minutes": service.buffer_before_minutes, "buffer_after_minutes": service.buffer_after_minutes,
        "price": str(service.price), "currency": service.currency, "deposit_type": service.deposit_type,
        "deposit_value": str(service.deposit_value), "deposit_amount": str(deposit_for(service, service.price)),
        "max_clients": service.max_clients, "online_booking": service.online_booking, "status": service.status,
        "sort_order": service.sort_order,
        "branch_ids": _service_branch_ids(service),
        "created_at": service.created_at.isoformat() if service.created_at else None,
        "updated_at": service.updated_at.isoformat() if service.updated_at else None,
    }
    if detail:
        data["resources"] = _service_resources(service)
        data["variants"] = [serialize_variant(service, v) for v in _variants(service)]
    return data


def list_services(tenant_id, *, include_inactive=False, branch_id=None, category_id=None):
    query = select(AgendaService).where(AgendaService.tenant_id == tenant_id)
    if not include_inactive:
        query = query.where(AgendaService.status == "active")
    if category_id is not None:
        query = query.where(AgendaService.category_id == category_id)
    if branch_id is not None:
        query = query.where(AgendaService.id.in_(select(AgendaServiceBranch.service_id).where(
            AgendaServiceBranch.tenant_id == tenant_id, AgendaServiceBranch.branch_id == branch_id)))
    return db.session.scalars(query.order_by(AgendaService.sort_order, AgendaService.name)).all()


def get_service(tenant_id, service_id, *, lock=False):
    query = select(AgendaService).where(AgendaService.tenant_id == tenant_id, AgendaService.id == service_id)
    row = db.session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise CatalogError("service_not_found", 404)
    return row


def _set_branches(service, branch_ids):
    if branch_ids:
        found = set(db.session.scalars(select(Branch.id).where(Branch.tenant_id == service.tenant_id,
                                                               Branch.id.in_(branch_ids))).all())
        missing = sorted(set(branch_ids) - found)
        if missing:
            raise CatalogError("branch_not_found", 404, branch_ids=missing)
    current = {r.branch_id: r for r in db.session.scalars(select(AgendaServiceBranch).where(
        AgendaServiceBranch.tenant_id == service.tenant_id, AgendaServiceBranch.service_id == service.id)).all()}
    for branch_id, row in current.items():
        if branch_id not in branch_ids:
            db.session.delete(row)
    for branch_id in branch_ids:
        if branch_id not in current:
            db.session.add(AgendaServiceBranch(service_id=service.id, branch_id=branch_id, tenant_id=service.tenant_id))


def _set_resources(service, resources):
    if not isinstance(resources, list) or len(resources) > len(RESOURCE_TYPES):
        raise CatalogError("invalid_field", field="resources")
    wanted = {}
    for index, item in enumerate(resources):
        if not isinstance(item, dict) or set(item) - {"resource_type", "quantity"} or "resource_type" not in item:
            raise CatalogError("invalid_field", field=f"resources[{index}]")
        if item["resource_type"] not in RESOURCE_TYPES:
            raise CatalogError("invalid_resource_type", field=f"resources[{index}].resource_type")
        if item["resource_type"] in wanted:
            raise CatalogError("duplicate_resource_type", field=f"resources[{index}].resource_type")
        wanted[item["resource_type"]] = integer(item.get("quantity", 1), f"resources[{index}].quantity", 1, 5)
    for row in db.session.scalars(select(AgendaServiceResource).where(
            AgendaServiceResource.tenant_id == service.tenant_id,
            AgendaServiceResource.service_id == service.id)).all():
        if row.resource_type in wanted:
            row.quantity = wanted.pop(row.resource_type)
        else:
            db.session.delete(row)
    for resource_type, quantity in wanted.items():
        db.session.add(AgendaServiceResource(service_id=service.id, resource_type=resource_type,
                                             tenant_id=service.tenant_id, quantity=quantity))


def _set_variants(service, variants):
    """Reemplazo completo: las que traen ``id`` se actualizan; sin ``id`` se crean; las omitidas se eliminan."""
    if not isinstance(variants, list) or len(variants) > MAX_VARIANTS:
        raise CatalogError("too_many_variants", max=MAX_VARIANTS)
    existing = {v.id: v for v in _variants(service)}
    seen_names, keep = set(), set()
    parsed = []
    for index, item in enumerate(variants):
        allowed = {"id", "name", "duration_minutes", "price", "status", "sort_order"}
        if not isinstance(item, dict) or set(item) - allowed:
            raise CatalogError("invalid_field", field=f"variants[{index}]")
        variant_id = item.get("id")
        if variant_id is not None and variant_id not in existing:
            raise CatalogError("variant_not_found", 404, field=f"variants[{index}].id")
        name = _text(item.get("name"), f"variants[{index}].name", 80, required=True)
        if name.lower() in seen_names:
            raise CatalogError("duplicate_variant_name", field=f"variants[{index}].name")
        seen_names.add(name.lower())
        status = item.get("status", "active")
        if status not in STATUSES:
            raise CatalogError("invalid_status", field=f"variants[{index}].status")
        parsed.append((variant_id, name, duration(item.get("duration_minutes"), f"variants[{index}].duration_minutes"),
                       money(item.get("price"), f"variants[{index}].price"), status,
                       integer(item.get("sort_order", index), f"variants[{index}].sort_order", 0, 9999)))
        if variant_id is not None:
            keep.add(variant_id)
    for variant_id, row in existing.items():
        if variant_id not in keep:
            db.session.delete(row)
    db.session.flush()  # libera nombres antes de reutilizarlos (restricción única)
    for variant_id, name, minutes, price, status, sort_order in parsed:
        row = existing.get(variant_id) or AgendaServiceVariant(tenant_id=service.tenant_id, service_id=service.id)
        row.name, row.duration_minutes, row.price, row.status, row.sort_order = name, minutes, price, status, sort_order
        if variant_id is None:
            db.session.add(row)


def _check_deposit(service):
    if service.deposit_type == "none":
        service.deposit_value = Decimal("0.00")
        return
    value = Decimal(service.deposit_value)
    if service.deposit_type == "percent" and not Decimal("1") <= value <= Decimal("100"):
        raise CatalogError("invalid_deposit", field="deposit_value")
    if service.deposit_type == "fixed":
        if value <= 0:
            raise CatalogError("invalid_deposit", field="deposit_value")
        prices = [Decimal(service.price)] + [Decimal(v.price) for v in _variants(service) if v.status == "active"]
        if value > min(prices):
            raise CatalogError("deposit_exceeds_price", field="deposit_value")


def _apply_service(service, tenant_id, payload, *, creating):
    if not isinstance(payload, dict) or (not creating and not payload):
        raise CatalogError("invalid_fields")
    unknown = set(payload) - SERVICE_FIELDS
    if unknown:
        raise CatalogError("invalid_fields", fields=sorted(unknown))
    changes = {}

    def put(field, value):
        if getattr(service, field) != value:
            changes[field] = str(value) if isinstance(value, Decimal) else value
            setattr(service, field, value)

    if creating or "name" in payload:
        name = _text(payload.get("name"), "name", 120, required=True)
        taken = db.session.scalar(select(AgendaService.id).where(
            AgendaService.tenant_id == tenant_id, func.lower(AgendaService.name) == name.lower(),
            *([AgendaService.id != service.id] if service.id else [])))
        if taken:
            raise CatalogError("service_name_taken", 409)
        put("name", name)
    if "description" in payload:
        put("description", _text(payload["description"], "description", 1000))
    if "category_id" in payload:
        category_id = payload["category_id"]
        if category_id is not None:
            if isinstance(category_id, bool) or not isinstance(category_id, int):
                raise CatalogError("invalid_field", field="category_id")
            _category(tenant_id, category_id)
        put("category_id", category_id)
    if creating or "duration_minutes" in payload:
        put("duration_minutes", duration(payload.get("duration_minutes"), "duration_minutes"))
    for field in ("buffer_before_minutes", "buffer_after_minutes"):
        if field in payload:
            put(field, integer(payload[field], field, 0, 240, step=5, error="invalid_buffer"))
    if creating or "price" in payload:
        put("price", money(payload.get("price"), "price"))
    if "currency" in payload:
        if payload["currency"] not in CURRENCIES:
            raise CatalogError("invalid_currency", field="currency")
        put("currency", payload["currency"])
    if "deposit_type" in payload:
        if payload["deposit_type"] not in DEPOSIT_TYPES:
            raise CatalogError("invalid_deposit", field="deposit_type")
        put("deposit_type", payload["deposit_type"])
    if "deposit_value" in payload:
        put("deposit_value", money(payload["deposit_value"], "deposit_value"))
    if "max_clients" in payload:
        put("max_clients", integer(payload["max_clients"], "max_clients", 1, 100))
    if "online_booking" in payload:
        put("online_booking", boolean(payload["online_booking"], "online_booking"))
    if "status" in payload:
        if payload["status"] not in STATUSES:
            raise CatalogError("invalid_status", field="status")
        put("status", payload["status"])
    if "sort_order" in payload:
        put("sort_order", integer(payload["sort_order"], "sort_order", 0, 9999))
    return changes


def save_service(tenant_id, actor_id, payload, service_id=None):
    creating = service_id is None
    service = (AgendaService(tenant_id=tenant_id, created_by=actor_id, status="active", currency="MXN",
                             deposit_type="none", deposit_value=Decimal("0"), buffer_before_minutes=0,
                             buffer_after_minutes=0, max_clients=1, online_booking=True, sort_order=0)
               if creating else get_service(tenant_id, service_id, lock=True))
    changes = _apply_service(service, tenant_id, payload, creating=creating)
    if creating:
        db.session.add(service)
    db.session.flush()
    if "branch_ids" in payload:
        branch_ids = id_list(payload["branch_ids"], "branch_ids")
        if branch_ids != _service_branch_ids(service):
            _set_branches(service, branch_ids)
            changes["branch_ids"] = branch_ids
    if "resources" in payload:
        _set_resources(service, payload["resources"])
        changes["resources"] = payload["resources"]
    if "variants" in payload:
        _set_variants(service, payload["variants"])
        changes["variants"] = [{k: str(v) if k == "price" else v for k, v in item.items()}
                               for item in payload["variants"]]
    db.session.flush()
    _check_deposit(service)
    if changes or creating:
        if not creating:
            service.updated_by = actor_id
        action = "agenda.service.created" if creating else "agenda.service.updated"
        if not creating and set(changes) == {"status"}:
            action = "agenda.service.activated" if changes["status"] == "active" else "agenda.service.deactivated"
        _audit(actor_id, action, tenant_id, "agenda_service", service.id, changes)
    db.session.commit()
    return service


def professional_service_ids(tenant_id, service_id):
    return sorted(db.session.scalars(select(AgendaProfessionalService.professional_id).where(
        AgendaProfessionalService.tenant_id == tenant_id, AgendaProfessionalService.service_id == service_id)).all())
