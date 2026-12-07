"""AGENDA-COMMISSIONS-01: comisiones de profesionales de EasiAcc Agenda.

- **Reglas** (``agenda_commission_rules``): porcentaje del precio de la partida o monto fijo por partida. Alcance por
  profesional y/o servicio; al completar una cita se usa la regla activa más específica:
  profesional+servicio → profesional → servicio → general. Un monto fijo solo aplica a partidas de su moneda (si no,
  se pasa a la siguiente regla). Sin regla aplicable no se genera comisión.
- **Comisión**: se genera al pasar la cita a ``completed`` (desde ``booking._history``, en un ``SAVEPOINT``: nunca
  impide completar la cita) y queda **congelada** (tasa, base = precio fijado al reservar, monto). Una por partida.
  ``sync`` genera las que falten (citas completadas antes de crear la regla o si algo falló), con las reglas vigentes.
- **Liquidación**: paga todas las comisiones pendientes de un profesional en una moneda hasta una fecha (fecha local
  de la cita). Anular exige motivo y regresa las comisiones a pendientes. Todo auditado; nada se borra.
El cálculo usa el precio de la cita, no lo cobrado: descuentos, propinas y reembolsos no lo modifican.
"""
import logging
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment, AgendaAppointmentItem
from app.models.agenda_catalog import AgendaProfessional, AgendaService
from app.models.agenda_commissions import (
    RATE_TYPES, AgendaCommission, AgendaCommissionRule, AgendaCommissionSettlement,
)
from app.models.branches import Branch
from app.services.agenda_catalog_service import CatalogError, money
from app.services.branch_service import _audit, _parse_date, _text, zone

log = logging.getLogger(__name__)
UTC = timezone.utc
CENT = Decimal("0.01")
HUNDRED = Decimal("100")
CURRENCIES = ("MXN", "USD")
RULE_FIELDS = {"professional_id", "service_id", "rate_type", "rate_value", "currency"}
RULE_UPDATE_FIELDS = {"rate_type", "rate_value", "currency", "status"}
SETTLE_FIELDS = {"professional_id", "currency", "date_to", "notes"}
MAX_LIST = 500
MAX_RANGE_DAYS = 366


def _now(now=None):
    return (now or datetime.now(UTC)).astimezone(UTC).replace(tzinfo=None)


def _money(value):
    return str(Decimal(value or 0).quantize(CENT))


def _fields(payload, allowed):
    if not isinstance(payload, dict) or set(payload) - allowed:
        raise CatalogError("invalid_fields")
    return payload


def _optional_id(value, field):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise CatalogError("invalid_id", field=field)
    return value


def _professional(tenant_id, professional_id):
    pro = db.session.get(AgendaProfessional, professional_id)
    if pro is None or pro.tenant_id != tenant_id:
        raise CatalogError("professional_not_found", 404)
    return pro


def _service(tenant_id, service_id):
    svc = db.session.get(AgendaService, service_id)
    if svc is None or svc.tenant_id != tenant_id:
        raise CatalogError("service_not_found", 404)
    return svc


def _rate(rate_type, value, currency):
    """Valida tasa: porcentaje 0.01–100 (sin moneda) o monto fijo con moneda."""
    if rate_type not in RATE_TYPES:
        raise CatalogError("invalid_rate_type", field="rate_type")
    amount = money(value, "rate_value")
    if rate_type == "percent":
        if currency is not None:
            raise CatalogError("currency_not_allowed", field="currency")
        if not Decimal("0.01") <= amount <= HUNDRED:
            raise CatalogError("invalid_percent", field="rate_value")
        return amount, None
    if currency not in CURRENCIES:
        raise CatalogError("invalid_currency", field="currency")
    if amount <= 0:
        raise CatalogError("invalid_amount", field="rate_value")
    return amount, currency


# ---------------------------------------------------------------------------------------------- reglas

def _scope_key(professional_id, service_id):
    return f"{professional_id or 0}:{service_id or 0}"


def _rule(tenant_id, rule_id, *, lock=False):
    query = select(AgendaCommissionRule).where(AgendaCommissionRule.id == rule_id,
                                               AgendaCommissionRule.tenant_id == tenant_id)
    rule = db.session.scalar(query.with_for_update() if lock else query)
    if rule is None:
        raise CatalogError("commission_rule_not_found", 404)
    return rule


def serialize_rule(rule, names=None):
    names = names or _names(rule.tenant_id, [rule.professional_id], [rule.service_id])
    return {
        "id": rule.id,
        "professional": ({"id": rule.professional_id, "name": names["pros"].get(rule.professional_id)}
                         if rule.professional_id else None),
        "service": ({"id": rule.service_id, "name": names["services"].get(rule.service_id)}
                    if rule.service_id else None),
        "rate_type": rule.rate_type, "rate_value": _money(rule.rate_value), "currency": rule.currency,
        "status": rule.status,
        "created_at": rule.created_at.replace(tzinfo=UTC).isoformat() if rule.created_at else None,
        "updated_at": rule.updated_at.replace(tzinfo=UTC).isoformat() if rule.updated_at else None,
    }


def _names(tenant_id, professional_ids, service_ids):
    pids = {i for i in professional_ids if i}
    sids = {i for i in service_ids if i}
    pros = dict(db.session.execute(select(AgendaProfessional.id, AgendaProfessional.display_name).where(
        AgendaProfessional.tenant_id == tenant_id, AgendaProfessional.id.in_(pids))).all()) if pids else {}
    services = dict(db.session.execute(select(AgendaService.id, AgendaService.name).where(
        AgendaService.tenant_id == tenant_id, AgendaService.id.in_(sids))).all()) if sids else {}
    return {"pros": pros, "services": services}


def list_rules(tenant_id):
    rules = db.session.scalars(select(AgendaCommissionRule).where(AgendaCommissionRule.tenant_id == tenant_id)
                               .order_by(AgendaCommissionRule.status, AgendaCommissionRule.id)).all()
    names = _names(tenant_id, [r.professional_id for r in rules], [r.service_id for r in rules])
    return {"items": [serialize_rule(r, names) for r in rules]}


def create_rule(tenant_id, actor_id, payload):
    payload = _fields(payload, RULE_FIELDS)
    professional_id = _optional_id(payload.get("professional_id"), "professional_id")
    service_id = _optional_id(payload.get("service_id"), "service_id")
    if professional_id:
        _professional(tenant_id, professional_id)
    if service_id:
        _service(tenant_id, service_id)
    rate_value, currency = _rate(payload.get("rate_type"), payload.get("rate_value"), payload.get("currency"))
    key = _scope_key(professional_id, service_id)
    existing = db.session.scalar(select(AgendaCommissionRule.id).where(
        AgendaCommissionRule.tenant_id == tenant_id, AgendaCommissionRule.scope_key == key))
    if existing is not None:
        raise CatalogError("commission_rule_exists", 409, rule_id=existing)
    rule = AgendaCommissionRule(tenant_id=tenant_id, professional_id=professional_id, service_id=service_id,
                                scope_key=key, rate_type=payload["rate_type"], rate_value=rate_value,
                                currency=currency, status="active", created_by=actor_id, updated_by=actor_id)
    db.session.add(rule)
    db.session.flush()
    _audit(actor_id, "agenda.commission_rule.created", tenant_id, "agenda_commission_rule", rule.id,
           {"professional_id": professional_id, "service_id": service_id, "rate_type": rule.rate_type,
            "rate_value": _money(rate_value), "currency": currency})
    return rule


def update_rule(tenant_id, actor_id, rule_id, payload):
    payload = _fields(payload, RULE_UPDATE_FIELDS)
    rule = _rule(tenant_id, rule_id, lock=True)
    before = {"rate_type": rule.rate_type, "rate_value": _money(rule.rate_value), "currency": rule.currency,
              "status": rule.status}
    if "status" in payload:
        if payload["status"] not in ("active", "inactive"):
            raise CatalogError("invalid_status", field="status")
        rule.status = payload["status"]
    if {"rate_type", "rate_value", "currency"} & set(payload):
        rate_type = payload.get("rate_type", rule.rate_type)
        currency = payload["currency"] if "currency" in payload else (rule.currency if rate_type == "fixed" else None)
        rule.rate_value, rule.currency = _rate(rate_type, payload.get("rate_value", rule.rate_value), currency)
        rule.rate_type = rate_type
    rule.updated_by = actor_id
    db.session.flush()
    after = {"rate_type": rule.rate_type, "rate_value": _money(rule.rate_value), "currency": rule.currency,
             "status": rule.status}
    if after != before:
        _audit(actor_id, "agenda.commission_rule.updated", tenant_id, "agenda_commission_rule", rule.id,
               {"before": before, "after": after})
    return rule


# ---------------------------------------------------------------------------------------------- generar

def _applicable_rule(rules, professional_id, service_id, currency):
    for key in (_scope_key(professional_id, service_id), _scope_key(professional_id, None),
                _scope_key(None, service_id), _scope_key(None, None)):
        rule = rules.get(key)
        if rule is None or rule.status != "active":
            continue
        if rule.rate_type == "fixed" and rule.currency != currency:
            continue
        return rule
    return None


def _amount(rule, base):
    if rule.rate_type == "percent":
        return (Decimal(base) * Decimal(rule.rate_value) / HUNDRED).quantize(CENT, rounding=ROUND_HALF_UP)
    return Decimal(rule.rate_value).quantize(CENT)


def generate(appointment):
    """Genera (si no existen) las comisiones de una cita completada. Devuelve cuántas creó."""
    if appointment.status != "completed":
        return 0
    rules = {r.scope_key: r for r in db.session.scalars(select(AgendaCommissionRule).where(
        AgendaCommissionRule.tenant_id == appointment.tenant_id, AgendaCommissionRule.status == "active"))}
    if not rules:
        return 0
    items = db.session.scalars(select(AgendaAppointmentItem).where(
        AgendaAppointmentItem.appointment_id == appointment.id).order_by(AgendaAppointmentItem.id)).all()
    done = set(db.session.scalars(select(AgendaCommission.appointment_item_id).where(
        AgendaCommission.appointment_id == appointment.id)))
    branch = db.session.get(Branch, appointment.branch_id)
    local_day = appointment.start_at.replace(tzinfo=UTC).astimezone(zone(branch.timezone if branch else None)).date()
    created = 0
    for item in items:
        if item.id in done:
            continue
        rule = _applicable_rule(rules, appointment.professional_id, item.service_id, item.currency)
        if rule is None:
            continue
        db.session.add(AgendaCommission(
            tenant_id=appointment.tenant_id, appointment_id=appointment.id, appointment_item_id=item.id,
            professional_id=appointment.professional_id, rule_id=rule.id, service_name=item.service_name,
            service_date=local_day, rate_type=rule.rate_type, rate_value=rule.rate_value,
            base_amount=Decimal(item.price).quantize(CENT), amount=_amount(rule, item.price), currency=item.currency))
        created += 1
    if created:
        db.session.flush()
    return created


def on_completed(appointment):
    """Llamado por ``booking._history`` al completar. Nunca lanza: la cita se completa aunque esto falle."""
    try:
        with db.session.begin_nested():
            generate(appointment)
    except Exception:  # noqa: BLE001
        log.exception("agenda_commission_generate_failed appointment=%s", appointment.id)


def sync(tenant_id, actor_id, payload):
    """Genera las comisiones que falten de citas completadas en un rango (máx. ``MAX_RANGE_DAYS``)."""
    payload = _fields(payload, {"date_from", "date_to"})
    date_from, date_to = _range(payload.get("date_from"), payload.get("date_to"), required=True)
    # Margen de un día por zonas horarias; ``generate`` usa la fecha local y no duplica.
    start = datetime.combine(date_from - timedelta(days=1), datetime.min.time())
    end = datetime.combine(date_to + timedelta(days=2), datetime.min.time())
    appointments = db.session.scalars(select(AgendaAppointment).where(
        AgendaAppointment.tenant_id == tenant_id, AgendaAppointment.status == "completed",
        AgendaAppointment.start_at >= start, AgendaAppointment.start_at < end)
        .order_by(AgendaAppointment.id).with_for_update()).all()
    created = 0
    for appointment in appointments:
        created += generate(appointment)
    _audit(actor_id, "agenda.commissions.synced", tenant_id, "tenant", tenant_id,
           {"date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "created": created})
    return {"created": created, "appointments": len(appointments)}


# ---------------------------------------------------------------------------------------------- consultar

def _range(raw_from, raw_to, *, required=False):
    if required and (not raw_from or not raw_to):
        raise CatalogError("required_field", field="date_from" if not raw_from else "date_to")
    date_from = _parse_date(raw_from, "date_from") if raw_from else None
    date_to = _parse_date(raw_to, "date_to") if raw_to else None
    if date_from and date_to:
        if date_to < date_from:
            raise CatalogError("invalid_range")
        if (date_to - date_from).days >= MAX_RANGE_DAYS:
            raise CatalogError("range_too_long", max_days=MAX_RANGE_DAYS)
    return date_from, date_to


def serialize_commission(c, names):
    return {
        "id": c.id, "appointment_id": c.appointment_id,
        "professional": {"id": c.professional_id, "name": names["pros"].get(c.professional_id)},
        "service_name": c.service_name, "service_date": c.service_date.isoformat(),
        "rate_type": c.rate_type, "rate_value": _money(c.rate_value), "base_amount": _money(c.base_amount),
        "amount": _money(c.amount), "currency": c.currency, "settlement_id": c.settlement_id,
        "status": "settled" if c.settlement_id else "pending",
    }


def list_commissions(tenant_id, *, status="pending", professional_id=None, date_from=None, date_to=None):
    if status not in ("pending", "settled", "all"):
        raise CatalogError("invalid_status", field="status")
    date_from, date_to = _range(date_from, date_to)
    filters = [AgendaCommission.tenant_id == tenant_id]
    if status == "pending":
        filters.append(AgendaCommission.settlement_id.is_(None))
    elif status == "settled":
        filters.append(AgendaCommission.settlement_id.is_not(None))
    if professional_id:
        filters.append(AgendaCommission.professional_id == professional_id)
    if date_from:
        filters.append(AgendaCommission.service_date >= date_from)
    if date_to:
        filters.append(AgendaCommission.service_date <= date_to)
    totals = db.session.execute(select(
        AgendaCommission.professional_id, AgendaCommission.currency, func.count(AgendaCommission.id),
        func.sum(AgendaCommission.amount)).where(*filters)
        .group_by(AgendaCommission.professional_id, AgendaCommission.currency)).all()
    rows = db.session.scalars(select(AgendaCommission).where(*filters).order_by(
        AgendaCommission.service_date.desc(), AgendaCommission.id.desc()).limit(MAX_LIST + 1)).all()
    names = _names(tenant_id, [r.professional_id for r in rows] + [t[0] for t in totals], [])
    return {
        "items": [serialize_commission(c, names) for c in rows[:MAX_LIST]],
        "more": len(rows) > MAX_LIST,
        "totals": sorted(({"professional": {"id": pid, "name": names["pros"].get(pid)}, "currency": cur,
                           "count": count, "amount": _money(amount)} for pid, cur, count, amount in totals),
                         key=lambda t: ((t["professional"]["name"] or "").lower(), t["currency"])),
    }


# ---------------------------------------------------------------------------------------------- liquidar

def serialize_settlement(s, names=None, items=None):
    names = names or _names(s.tenant_id, [s.professional_id], [])
    data = {
        "id": s.id, "professional": {"id": s.professional_id, "name": names["pros"].get(s.professional_id)},
        "currency": s.currency, "date_to": s.date_to.isoformat(), "total": _money(s.total),
        "items_count": s.items_count, "notes": s.notes, "status": s.status, "void_reason": s.void_reason,
        "voided_at": s.voided_at.replace(tzinfo=UTC).isoformat() if s.voided_at else None,
        "created_at": s.created_at.replace(tzinfo=UTC).isoformat() if s.created_at else None,
    }
    if items is not None:
        data["items"] = [serialize_commission(c, names) for c in items]
    return data


def _settlement(tenant_id, settlement_id, *, lock=False):
    query = select(AgendaCommissionSettlement).where(AgendaCommissionSettlement.id == settlement_id,
                                                     AgendaCommissionSettlement.tenant_id == tenant_id)
    s = db.session.scalar(query.with_for_update() if lock else query)
    if s is None:
        raise CatalogError("commission_settlement_not_found", 404)
    return s


def settle(tenant_id, actor_id, payload):
    payload = _fields(payload, SETTLE_FIELDS)
    professional_id = _optional_id(payload.get("professional_id"), "professional_id")
    if professional_id is None:
        raise CatalogError("required_field", field="professional_id")
    _professional(tenant_id, professional_id)
    currency = payload.get("currency")
    if currency not in CURRENCIES:
        raise CatalogError("invalid_currency", field="currency")
    if not payload.get("date_to"):
        raise CatalogError("required_field", field="date_to")
    date_to = _parse_date(payload.get("date_to"), "date_to")
    notes = _text(payload.get("notes"), "notes", 300)
    # Bloquea las comisiones pendientes: dos liquidaciones simultáneas no pagan la misma comisión.
    pending = db.session.scalars(select(AgendaCommission).where(
        AgendaCommission.tenant_id == tenant_id, AgendaCommission.professional_id == professional_id,
        AgendaCommission.currency == currency, AgendaCommission.settlement_id.is_(None),
        AgendaCommission.service_date <= date_to).order_by(AgendaCommission.id).with_for_update()).all()
    if not pending:
        raise CatalogError("nothing_to_settle", 409)
    total = sum((Decimal(c.amount) for c in pending), Decimal("0")).quantize(CENT)
    s = AgendaCommissionSettlement(tenant_id=tenant_id, professional_id=professional_id, currency=currency,
                                   date_to=date_to, total=total, items_count=len(pending), notes=notes or None,
                                   status="paid", created_by=actor_id)
    db.session.add(s)
    db.session.flush()
    for c in pending:
        c.settlement_id = s.id
    db.session.flush()
    _audit(actor_id, "agenda.commission_settlement.created", tenant_id, "agenda_commission_settlement", s.id,
           {"professional_id": professional_id, "currency": currency, "date_to": date_to.isoformat(),
            "total": _money(total), "items_count": len(pending)})
    return s


def list_settlements(tenant_id, *, professional_id=None):
    filters = [AgendaCommissionSettlement.tenant_id == tenant_id]
    if professional_id:
        filters.append(AgendaCommissionSettlement.professional_id == professional_id)
    rows = db.session.scalars(select(AgendaCommissionSettlement).where(*filters).order_by(
        AgendaCommissionSettlement.id.desc()).limit(200)).all()
    names = _names(tenant_id, [r.professional_id for r in rows], [])
    return {"items": [serialize_settlement(s, names) for s in rows]}


def get_settlement(tenant_id, settlement_id):
    s = _settlement(tenant_id, settlement_id)
    items = db.session.scalars(select(AgendaCommission).where(AgendaCommission.settlement_id == s.id)
                               .order_by(AgendaCommission.service_date, AgendaCommission.id)).all()
    return serialize_settlement(s, items=items)


def void_settlement(tenant_id, actor_id, settlement_id, payload, *, now=None):
    payload = _fields(payload, {"reason"})
    reason = _text(payload.get("reason"), "reason", 300, required=True)
    if len(reason) < 3:
        raise CatalogError("required_field", field="reason")
    s = _settlement(tenant_id, settlement_id, lock=True)
    if s.status != "paid":
        raise CatalogError("commission_settlement_voided", 409)
    released = db.session.scalars(select(AgendaCommission).where(
        AgendaCommission.settlement_id == s.id).with_for_update()).all()
    for c in released:
        c.settlement_id = None
    s.status, s.void_reason, s.voided_at, s.voided_by = "voided", reason, _now(now), actor_id
    db.session.flush()
    _audit(actor_id, "agenda.commission_settlement.voided", tenant_id, "agenda_commission_settlement", s.id,
           {"reason": reason, "released": len(released)})
    return s
