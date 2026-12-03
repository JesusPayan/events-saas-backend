"""CTR-01: plantillas de cláusulas de contrato.

- Texto con variables ``{{grupo.campo}}`` de una lista cerrada (``VARIABLES``); una variable desconocida se rechaza al
  guardar la plantilla.
- Al aplicarse, el texto se **renderiza** y se guarda en ``contracts.terms_conditions``: el contrato conserva el texto
  exacto aunque la plantilla cambie después.
- Solo se pueden cambiar los términos de un contrato en borrador sin invitaciones de firma (vigentes o históricas) ni
  firmas; si ya existe un documento final, hay que generar una nueva versión antes de firmar.
"""
import re
from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select

from app.extensions import db
from app.models import Tenant
from app.models.contract import Contract
from app.models.contract_document import ContractDocument
from app.models.contract_signature_request import ContractSignatureRequest
from app.models.contract_template import ContractTemplate
from app.models.crm import Client
from app.models.event import Event
from app.models.quote import Quote

MAX_BODY = 20000
MAX_TEMPLATES = 50
PLACEHOLDER = re.compile(r"\{\{\s*([a-z_]+\.[a-z_]+|[a-z_]+)\s*\}\}")
MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre")

VARIABLES = {
    "empresa.nombre": "Nombre de tu empresa",
    "cliente.nombre": "Nombre completo o razón social del cliente",
    "cliente.correo": "Correo del cliente",
    "cliente.telefono": "Teléfono del cliente",
    "cliente.direccion": "Dirección del cliente",
    "evento.nombre": "Nombre del evento",
    "evento.tipo": "Tipo de evento",
    "evento.fecha": "Fecha del evento (p. ej. 12 de diciembre de 2026)",
    "evento.hora": "Hora de inicio del evento",
    "evento.lugar": "Lugar del evento",
    "evento.invitados": "Número estimado de invitados",
    "contrato.numero": "Número de contrato",
    "contrato.fecha": "Fecha de emisión del contrato",
    "contrato.total": "Total del contrato con moneda",
    "contrato.moneda": "Moneda del contrato",
    "cotizacion.numero": "Número de la cotización de origen",
    "cotizacion.condiciones": "Términos y condiciones escritos en la cotización",
    "calendario_pagos": "Lista de plazos del calendario de pagos",
}


class TemplateError(Exception):
    def __init__(self, code, status=400, **extra):
        super().__init__(code)
        self.code = code
        self.status = status
        self.extra = extra


# ----------------------------------------------------------------------------
# Plantillas
# ----------------------------------------------------------------------------

def serialize(template):
    return {
        "id": template.id, "name": template.name, "description": template.description, "body": template.body,
        "is_default": bool(template.is_default), "active": bool(template.active),
        "created_by": template.created_by, "updated_by": template.updated_by,
        "created_at": template.created_at.isoformat() if template.created_at else None,
        "updated_at": template.updated_at.isoformat() if template.updated_at else None,
    }


def list_templates(tenant_id, include_inactive=False):
    query = select(ContractTemplate).where(ContractTemplate.tenant_id == tenant_id)
    if not include_inactive:
        query = query.where(ContractTemplate.active.is_(True))
    return db.session.scalars(query.order_by(ContractTemplate.is_default.desc(), ContractTemplate.name)).all()


def get_template(tenant_id, template_id, lock=False):
    query = select(ContractTemplate).where(ContractTemplate.tenant_id == tenant_id,
                                           ContractTemplate.id == template_id)
    template = db.session.scalar(query.with_for_update() if lock else query)
    if template is None:
        raise TemplateError("contract_template_not_found", 404)
    return template


def _validate(data, partial=False):
    allowed = {"name", "description", "body", "is_default", "active"}
    if not isinstance(data, dict) or not data or set(data) - allowed:
        raise TemplateError("invalid_fields", 422)
    cleaned = {}
    if "name" in data or not partial:
        name = data.get("name")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
            raise TemplateError("invalid_name", 422)
        cleaned["name"] = name.strip()
    if "description" in data:
        desc = data["description"]
        if desc is not None and (not isinstance(desc, str) or len(desc) > 500):
            raise TemplateError("invalid_description", 422)
        cleaned["description"] = (desc or "").strip() or None
    if "body" in data or not partial:
        body = data.get("body")
        if not isinstance(body, str) or not body.strip() or len(body) > MAX_BODY:
            raise TemplateError("invalid_body", 422)
        unknown = sorted({m for m in PLACEHOLDER.findall(body) if m not in VARIABLES})
        if unknown:
            raise TemplateError("unknown_variables", 422, variables=unknown)
        cleaned["body"] = body.strip()
    for flag in ("is_default", "active"):
        if flag in data:
            if not isinstance(data[flag], bool):
                raise TemplateError(f"invalid_{flag}", 422)
            cleaned[flag] = data[flag]
    return cleaned


def _clear_default(tenant_id, keep_id=None):
    for other in db.session.scalars(select(ContractTemplate).where(
            ContractTemplate.tenant_id == tenant_id, ContractTemplate.is_default.is_(True))).all():
        if other.id != keep_id:
            other.is_default = False


def _audit(user_id, action, tenant_id, template, details=None):
    from app.services.platform_service import record_audit
    record_audit(user_id, action, tenant_id=tenant_id, target_type="contract_template", target_id=template.id,
                 details={"name": template.name, **(details or {})})


def create_template(tenant_id, user_id, data):
    cleaned = _validate(data)
    count = db.session.scalar(select(func.count(ContractTemplate.id)).where(ContractTemplate.tenant_id == tenant_id))
    if count >= MAX_TEMPLATES:
        raise TemplateError("too_many_templates", 409)
    if db.session.scalar(select(ContractTemplate.id).where(ContractTemplate.tenant_id == tenant_id,
                                                           ContractTemplate.name == cleaned["name"])):
        raise TemplateError("duplicate_name", 409)
    template = ContractTemplate(tenant_id=tenant_id, created_by=user_id, **{"is_default": False, "active": True,
                                                                           **cleaned})
    if template.is_default and not template.active:
        raise TemplateError("default_must_be_active", 422)
    db.session.add(template)
    db.session.flush()
    if template.is_default:
        _clear_default(tenant_id, template.id)
    _audit(user_id, "contract_template.created", tenant_id, template)
    db.session.commit()
    return template


def update_template(tenant_id, template_id, user_id, data):
    cleaned = _validate(data, partial=True)
    template = get_template(tenant_id, template_id, lock=True)
    if "name" in cleaned and cleaned["name"] != template.name and db.session.scalar(select(ContractTemplate.id).where(
            ContractTemplate.tenant_id == tenant_id, ContractTemplate.name == cleaned["name"])):
        db.session.rollback()
        raise TemplateError("duplicate_name", 409)
    for key, value in cleaned.items():
        setattr(template, key, value)
    if not template.active:
        template.is_default = False
    if template.is_default:
        _clear_default(tenant_id, template.id)
    template.updated_by = user_id
    _audit(user_id, "contract_template.updated", tenant_id, template, {"fields": sorted(cleaned)})
    db.session.commit()
    return template


def delete_template(tenant_id, template_id, user_id):
    """Baja lógica: los contratos conservan el texto ya aplicado."""
    template = get_template(tenant_id, template_id, lock=True)
    template.active = False
    template.is_default = False
    template.updated_by = user_id
    _audit(user_id, "contract_template.archived", tenant_id, template)
    db.session.commit()
    return template


def default_template(tenant_id):
    return db.session.scalar(select(ContractTemplate).where(
        ContractTemplate.tenant_id == tenant_id, ContractTemplate.is_default.is_(True),
        ContractTemplate.active.is_(True)))


# ----------------------------------------------------------------------------
# Renderizado
# ----------------------------------------------------------------------------

def _zone(tenant):
    try:
        return ZoneInfo(getattr(tenant, "timezone", None) or "America/Mazatlan")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("America/Mazatlan")


def _long_date(value):
    return f"{value.day} de {MONTHS[value.month - 1]} de {value.year}"


def _money(value, currency):
    return f"${Decimal(str(value)):,.2f} {currency}"


def _local(dt, zone):
    return dt.replace(tzinfo=timezone.utc).astimezone(zone) if dt is not None else None


def context_for_contract(contract):
    tenant = db.session.get(Tenant, contract.tenant_id)
    zone = _zone(tenant)
    client = db.session.scalar(select(Client).where(Client.tenant_id == contract.tenant_id,
                                                    Client.id == contract.client_id))
    event = db.session.scalar(select(Event).where(Event.tenant_id == contract.tenant_id,
                                                  Event.id == contract.event_id))
    quote = db.session.scalar(select(Quote).where(Quote.tenant_id == contract.tenant_id,
                                                  Quote.id == contract.quote_id))
    starts = _local(event.starts_at, zone) if event else None
    issued = _local(contract.created_at or datetime.now(timezone.utc).replace(tzinfo=None), zone)
    client_name = ""
    if client is not None:
        client_name = client.business_name or " ".join(p for p in (client.first_name, client.last_name) if p)
    address = ""
    if client is not None:
        address = ", ".join(p for p in (client.address, client.city, client.state, client.postal_code) if p)

    from app.services.payment_schedule_service import _installments
    plan = _installments(contract.tenant_id, contract.id) if contract.id else []
    schedule = "\n".join(f"- {i.label}: {_money(i.amount, contract.currency)}, a más tardar el {_long_date(i.due_date)}"
                         for i in plan)
    return {
        "empresa.nombre": getattr(tenant, "name", "") or "",
        "cliente.nombre": client_name,
        "cliente.correo": (client.email if client else "") or "",
        "cliente.telefono": (client.phone if client else "") or "",
        "cliente.direccion": address,
        "evento.nombre": (event.name if event else "") or "",
        "evento.tipo": (event.event_type if event else "") or "",
        "evento.fecha": _long_date(starts) if starts else "",
        "evento.hora": starts.strftime("%H:%M") if starts else "",
        "evento.lugar": (event.location if event else "") or "",
        "evento.invitados": str(event.estimated_guests) if event and event.estimated_guests else "",
        "contrato.numero": contract.contract_number or "",
        "contrato.fecha": _long_date(issued),
        "contrato.total": _money(contract.total, contract.currency),
        "contrato.moneda": contract.currency or "",
        "cotizacion.numero": (quote.quote_number if quote else "") or "",
        "cotizacion.condiciones": (quote.terms_conditions if quote else "") or "",
        "calendario_pagos": schedule or "Sin calendario de pagos definido.",
    }


def render(body, context):
    return PLACEHOLDER.sub(lambda m: context.get(m.group(1), m.group(0)), body).strip()


# ----------------------------------------------------------------------------
# Aplicación a contratos
# ----------------------------------------------------------------------------

def _ensure_terms_editable(contract):
    if contract.status != "draft":
        raise TemplateError("contract_not_editable", 409)
    has_request = db.session.scalar(select(ContractSignatureRequest.id).where(
        ContractSignatureRequest.tenant_id == contract.tenant_id,
        ContractSignatureRequest.contract_id == contract.id).limit(1))
    if has_request is not None:
        raise TemplateError("contract_has_signature_requests", 409)


def preview(tenant_id, template_id, contract_id):
    template = get_template(tenant_id, template_id)
    contract = db.session.scalar(select(Contract).where(Contract.tenant_id == tenant_id, Contract.id == contract_id))
    if contract is None:
        raise TemplateError("contract_not_found", 404)
    return {"template_id": template.id, "contract_id": contract.id,
            "terms_conditions": render(template.body, context_for_contract(contract))}


def apply_to_contract(tenant_id, contract_id, user_id, data):
    """Fija los términos del contrato desde una plantilla o un texto libre."""
    if not isinstance(data, dict) or len(data) != 1 or not set(data) <= {"template_id", "terms_conditions"}:
        raise TemplateError("invalid_fields", 422)
    contract = db.session.scalar(select(Contract).where(Contract.tenant_id == tenant_id,
                                                        Contract.id == contract_id).with_for_update())
    if contract is None:
        raise TemplateError("contract_not_found", 404)
    _ensure_terms_editable(contract)
    if "template_id" in data:
        template_id = data["template_id"]
        if isinstance(template_id, bool) or not isinstance(template_id, int):
            raise TemplateError("invalid_template_id", 422)
        template = get_template(tenant_id, template_id)
        if not template.active:
            raise TemplateError("contract_template_inactive", 409)
        text, source = render(template.body, context_for_contract(contract)), {"template_id": template.id,
                                                                              "template_name": template.name}
    else:
        text = data["terms_conditions"]
        if not isinstance(text, str) or len(text) > MAX_BODY:
            raise TemplateError("invalid_terms", 422)
        text, source = text.strip(), {"manual": True}
    previous_length = len(contract.terms_conditions or "")
    contract.terms_conditions = text or None
    contract.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    has_document = db.session.scalar(select(ContractDocument.id).where(
        ContractDocument.tenant_id == tenant_id, ContractDocument.contract_id == contract_id).limit(1)) is not None
    from app.services.platform_service import record_audit
    record_audit(user_id, "contract.terms_updated", tenant_id=tenant_id, target_type="contract",
                 target_id=contract_id, details={**source, "previous_length": previous_length,
                                                 "new_length": len(text)})
    db.session.commit()
    return {"contract_id": contract.id, "terms_conditions": contract.terms_conditions,
            "requires_new_document": has_document}


def terms_for_new_contract(contract, template_id):
    """Durante la creación desde la cotización: texto renderizado o ``None`` si no aplica plantilla."""
    template = get_template(contract.tenant_id, template_id) if template_id is not None \
        else default_template(contract.tenant_id)
    if template is None:
        return None
    if not template.active:
        raise TemplateError("contract_template_inactive", 409)
    return render(template.body, context_for_contract(contract))
