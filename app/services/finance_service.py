"""FIN-01: finanzas de la plataforma y de cada empresa (flujo neto registrado).

Fuentes (cada movimiento conserva fuente, identificador de origen, fecha efectiva y moneda):

Plataforma (EasiAcc)
- Ingreso: ``billing_mp_payments`` (pagos de suscripción verificados en Mercado Pago). Solo se
  insertan filas de cobros aprobados, así que cada fila es un ingreso cobrado, con fecha de
  verificación (``created_at``).
- Reembolso / contracargo: la misma fila cuando su estado pasa a ``refunded``/``charged_back``,
  con fecha ``reversed_at``. Es un movimiento aparte que resta; el ingreso original no se borra,
  así el mismo importe nunca se descuenta dos veces.
- Egresos: ``finance_expenses`` con ``scope='platform'`` (registro manual).

Empresa
- Ingreso: ``contract_payments`` confirmados (fecha = ``paid_at`` o, si no existe, ``confirmed_at``).
- Egreso derivado: su suscripción pagada a EasiAcc (``billing_mp_payments`` de sus checkouts),
  con referencia estable ``mp_payment:<id>``; no se puede capturar a mano.
- Reembolso recibido: reverso de esa suscripción.
- Egresos: ``finance_expenses`` con ``scope='tenant'``.

Los cobros que las empresas hacen a sus clientes nunca forman parte de las finanzas de EasiAcc.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import current_app
from sqlalchemy import func, or_, select

from app.extensions import db
from app.models import Tenant
from app.models.contract import Contract
from app.models.contract_payment import ContractPayment
from app.models.event import Event
from app.models.finance import FinanceExpense, FinanceExpenseRevision, utc_now
from app.models.mercadopago import MPCheckout, MPPayment
from app.models.agenda_booking import AgendaAppointmentItem
from app.models.agenda_payments import AgendaAppointmentPayment, AgendaPaymentRefund

CURRENCIES = ("MXN", "USD")
REVERSED = ("refunded", "charged_back")
MAX_AMOUNT = Decimal("9999999999.99")
MAX_RANGE_DAYS = 3660

TENANT_EXPENSE_CATEGORIES = {
    "personal": "Personal y honorarios",
    "renta": "Renta de local o bodega",
    "transporte": "Transporte y combustible",
    "insumos": "Insumos y materiales",
    "mantenimiento": "Mantenimiento y reparaciones",
    "proveedores": "Pagos a proveedores",
    "publicidad": "Publicidad y marketing",
    "servicios": "Servicios (luz, agua, internet, telefonía)",
    "impuestos": "Impuestos y derechos",
    "comisiones": "Comisiones bancarias",
    "otros": "Otros",
}
PLATFORM_EXPENSE_CATEGORIES = {
    "infraestructura": "Infraestructura y hosting",
    "comisiones_procesamiento": "Comisiones de procesamiento de pagos",
    "software": "Software y licencias",
    "correo": "Correo transaccional",
    "publicidad": "Publicidad y marketing",
    "servicios_profesionales": "Servicios profesionales",
    "impuestos": "Impuestos y derechos",
    "otros": "Otros",
}
# Categorías de movimientos derivados (solo lectura).
DERIVED_CATEGORIES = {
    "anticipo": "Anticipo de cliente",
    "abono": "Pago de cliente",
    "suscripcion": "Suscripción EasiAcc",
    "suscripcion_easiacc": "Suscripción EasiAcc",
    "reembolso": "Reembolso",
    "contracargo": "Contracargo",
    # AGENDA-DASH-01: cobros de citas de EasiAcc Agenda.
    "cita_anticipo": "Anticipo de cita (Agenda)",
    "cita_pago": "Pago de cita (Agenda)",
    "reembolso_cita": "Reembolso de cita (Agenda)",
}
AGENDA_RECEIVED = ("confirmed", "refunded")  # cobros recibidos (un reembolso total no borra el ingreso)
AGENDA_METHODS = {"cash": "efectivo", "card": "tarjeta", "transfer": "transferencia", "other": "otro",
                  "mercadopago": "Mercado Pago"}
TYPES = ("income", "expense", "refund")


class FinanceError(Exception):
    def __init__(self, code, status=400, **extra):
        super().__init__(code)
        self.code, self.status, self.extra = code, status, extra


# ----------------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------------

def _zone(name):
    try:
        return ZoneInfo(name or "America/Mazatlan")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("America/Mazatlan")


def platform_zone():
    return _zone(current_app.config.get("PLATFORM_TIMEZONE", "America/Mazatlan"))


def tenant_zone(tenant_id):
    return _zone(db.session.scalar(select(Tenant.timezone).where(Tenant.id == tenant_id)))


def _parse_date(value, field):
    if value in (None, ""):
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise FinanceError("invalid_date", 422, field=field)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise FinanceError("invalid_date", 422, field=field)


def _local_date(dt_utc, zone):
    return dt_utc.replace(tzinfo=timezone.utc).astimezone(zone).date()


def _utc_bounds(start, end, zone):
    """Fechas locales inclusivas → límites UTC sin zona [desde, hasta)."""
    lo = datetime.combine(start, time.min, tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)
    hi = datetime.combine(end + timedelta(days=1), time.min, tzinfo=zone).astimezone(timezone.utc).replace(tzinfo=None)
    return lo, hi


def _money(value):
    return format(Decimal(value).quantize(Decimal("0.01")), "f")


def parse_filters(args, zone, *, scope):
    """Valida filtros comunes. Sin fechas, el periodo es el mes en curso."""
    today = datetime.now(zone).date()
    start = _parse_date(args.get("from"), "from") or today.replace(day=1)
    end = _parse_date(args.get("to"), "to") or today
    if start > end:
        raise FinanceError("invalid_range", 422)
    if (end - start).days > MAX_RANGE_DAYS:
        raise FinanceError("range_too_large", 422)
    kind = args.get("type") or None
    if kind is not None and kind not in TYPES:
        raise FinanceError("invalid_type", 422)
    currency = args.get("currency") or None
    if currency is not None and currency not in CURRENCIES:
        raise FinanceError("invalid_currency", 422)
    category = args.get("category") or None
    valid = set(DERIVED_CATEGORIES) | set(
        PLATFORM_EXPENSE_CATEGORIES if scope == "platform" else TENANT_EXPENSE_CATEGORIES)
    if category is not None and category not in valid:
        raise FinanceError("invalid_category", 422)
    filters = {"from": start, "to": end, "type": kind, "currency": currency, "category": category}
    ref_field = "tenant_id" if scope == "platform" else "event_id"
    raw = args.get(ref_field)
    if raw not in (None, ""):
        try:
            filters[ref_field] = int(raw)
        except (TypeError, ValueError):
            raise FinanceError(f"invalid_{ref_field}", 422)
        if filters[ref_field] <= 0:
            raise FinanceError(f"invalid_{ref_field}", 422)
    else:
        filters[ref_field] = None
    return filters


def _wanted(filters, kind, category, currency):
    return ((filters["type"] in (None, kind)) and (filters["category"] in (None, category))
            and (filters["currency"] in (None, currency)))


def _movement(*, source, source_id, kind, direction, when_local, when_utc, amount, currency, category,
              description, **extra):
    row = {
        "id": f"{source}:{source_id}", "source": source, "source_id": source_id, "type": kind,
        "direction": direction, "effective_date": when_local.isoformat(),
        "effective_at": (when_utc.isoformat() + "Z") if when_utc else None,
        "amount": _money(amount), "currency": currency, "category": category,
        "category_label": (DERIVED_CATEGORIES.get(category) or TENANT_EXPENSE_CATEGORIES.get(category)
                           or PLATFORM_EXPENSE_CATEGORIES.get(category) or category),
        "description": description,
    }
    row.update(extra)
    return row


def _expense_rows(scope, tenant_id, filters, zone):
    if filters["type"] not in (None, "expense"):
        return []
    query = select(FinanceExpense).where(
        FinanceExpense.scope == scope, FinanceExpense.status == "active",
        FinanceExpense.expense_date >= filters["from"], FinanceExpense.expense_date <= filters["to"])
    query = query.where(FinanceExpense.tenant_id == tenant_id) if scope == "tenant" \
        else query.where(FinanceExpense.tenant_id.is_(None))
    if scope == "tenant" and filters.get("event_id"):
        query = query.where(FinanceExpense.event_id == filters["event_id"])
    if scope == "platform" and filters.get("tenant_id"):
        return []  # los egresos de EasiAcc no pertenecen a una empresa
    rows = db.session.scalars(query).all()
    events = _event_names([r.event_id for r in rows if r.event_id])
    out = []
    for r in rows:
        if not _wanted(filters, "expense", r.category, r.currency):
            continue
        out.append(_movement(
            source="expense", source_id=r.id, kind="expense", direction="out", when_local=r.expense_date,
            when_utc=None, amount=r.amount, currency=r.currency, category=r.category,
            description=r.description, editable=True, version=r.version,
            event={"id": r.event_id, "name": events.get(r.event_id)} if r.event_id else None))
    return out


def _event_names(ids):
    ids = sorted(set(ids))
    if not ids:
        return {}
    return dict(db.session.execute(select(Event.id, Event.name).where(Event.id.in_(ids))).all())


def _mp_rows(filters, zone, *, tenant_id=None, perspective):
    """Pagos de suscripción (ingreso para EasiAcc, egreso para la empresa) y sus reversos."""
    lo, hi = _utc_bounds(filters["from"], filters["to"], zone)
    base = select(MPPayment, MPCheckout.tenant_id, Tenant.name).join(
        MPCheckout, MPCheckout.provider_subscription_id == MPPayment.provider_subscription_id).join(
        Tenant, Tenant.id == MPCheckout.tenant_id)
    if tenant_id is not None:
        base = base.where(MPCheckout.tenant_id == tenant_id)
    if filters["currency"]:
        base = base.where(MPPayment.currency == filters["currency"])
    out = []
    charge_kind, charge_dir = ("income", "in") if perspective == "platform" else ("expense", "out")
    charge_cat = "suscripcion" if perspective == "platform" else "suscripcion_easiacc"
    refund_dir = "out" if perspective == "platform" else "in"
    for p, t_id, t_name in db.session.execute(base.where(MPPayment.created_at >= lo, MPPayment.created_at < hi)).all():
        if _wanted(filters, charge_kind, charge_cat, p.currency):
            out.append(_movement(
                source="mp_payment", source_id=p.id, kind=charge_kind, direction=charge_dir,
                when_local=_local_date(p.created_at, zone), when_utc=p.created_at, amount=p.amount,
                currency=p.currency, category=charge_cat,
                description=("Suscripción EasiAcc" + ("" if perspective == "platform" else " (pago a EasiAcc)")),
                provider_payment_id=p.provider_payment_id, provider="mercadopago", status=p.status,
                tenant={"id": t_id, "name": t_name} if perspective == "platform" else None, editable=False))
    for p, t_id, t_name in db.session.execute(base.where(
            MPPayment.status.in_(REVERSED), MPPayment.reversed_at.is_not(None),
            MPPayment.reversed_at >= lo, MPPayment.reversed_at < hi)).all():
        category = "contracargo" if p.status == "charged_back" else "reembolso"
        if _wanted(filters, "refund", category, p.currency):
            out.append(_movement(
                source="mp_reversal", source_id=p.id, kind="refund", direction=refund_dir,
                when_local=_local_date(p.reversed_at, zone), when_utc=p.reversed_at, amount=p.amount,
                currency=p.currency, category=category,
                description=("Contracargo" if category == "contracargo" else "Reembolso") + " de suscripción",
                original={"source": "mp_payment", "source_id": p.id, "provider_payment_id": p.provider_payment_id},
                tenant={"id": t_id, "name": t_name} if perspective == "platform" else None, editable=False))
    return out


def _undated_reversals(tenant_id=None):
    query = select(func.count(MPPayment.id)).where(MPPayment.status.in_(REVERSED), MPPayment.reversed_at.is_(None))
    if tenant_id is not None:
        query = query.join(MPCheckout, MPCheckout.provider_subscription_id == MPPayment.provider_subscription_id) \
            .where(MPCheckout.tenant_id == tenant_id)
    return db.session.scalar(query) or 0


def _client_payment_rows(tenant_id, filters, zone):
    if filters["type"] not in (None, "income"):
        return []
    lo, hi = _utc_bounds(filters["from"], filters["to"], zone)
    effective = func.coalesce(ContractPayment.paid_at, ContractPayment.confirmed_at)
    query = select(ContractPayment, Contract.contract_number, Contract.event_id).join(
        Contract, (Contract.id == ContractPayment.contract_id) & (Contract.tenant_id == ContractPayment.tenant_id)
    ).where(ContractPayment.tenant_id == tenant_id, ContractPayment.status == "confirmed",
            effective >= lo, effective < hi)
    if filters.get("event_id"):
        query = query.where(Contract.event_id == filters["event_id"])
    if filters["currency"]:
        query = query.where(ContractPayment.currency == filters["currency"])
    rows = db.session.execute(query).all()
    events = _event_names([e for _, _, e in rows])
    out = []
    for p, number, event_id in rows:
        category = "anticipo" if p.payment_type == "advance" else "abono"
        if not _wanted(filters, "income", category, p.currency):
            continue
        when = p.paid_at or p.confirmed_at
        out.append(_movement(
            source="contract_payment", source_id=p.id, kind="income", direction="in",
            when_local=_local_date(when, zone), when_utc=when, amount=p.amount, currency=p.currency,
            category=category, description=f"{DERIVED_CATEGORIES[category]} · contrato {number}",
            reference=p.reference, payment_method=p.payment_method,
            contract={"id": p.contract_id, "number": number},
            event={"id": event_id, "name": events.get(event_id)}, editable=False))
    return out


def _agenda_service_names(appointment_ids):
    ids = sorted(set(appointment_ids))
    if not ids:
        return {}
    return dict(db.session.execute(select(AgendaAppointmentItem.appointment_id, AgendaAppointmentItem.service_name)
                                   .where(AgendaAppointmentItem.appointment_id.in_(ids))).all())


def _agenda_rows(tenant_id, filters, zone):
    """AGENDA-DASH-01: cobros de citas recibidos (por fecha de pago) y sus reembolsos (por fecha de reembolso).

    Los cobros por revisar (``pending``) y los anulados no son movimientos. No pertenecen a un evento.
    """
    if filters.get("event_id"):
        return []
    lo, hi = _utc_bounds(filters["from"], filters["to"], zone)
    out = []
    if filters["type"] in (None, "income"):
        query = select(AgendaAppointmentPayment).where(
            AgendaAppointmentPayment.tenant_id == tenant_id, AgendaAppointmentPayment.status.in_(AGENDA_RECEIVED),
            AgendaAppointmentPayment.paid_at >= lo, AgendaAppointmentPayment.paid_at < hi)
        if filters["currency"]:
            query = query.where(AgendaAppointmentPayment.currency == filters["currency"])
        payments = db.session.scalars(query).all()
        names = _agenda_service_names([p.appointment_id for p in payments])
        for p in payments:
            category = "cita_anticipo" if p.kind == "deposit" else "cita_pago"
            if not _wanted(filters, "income", category, p.currency):
                continue
            service = names.get(p.appointment_id)
            out.append(_movement(
                source="agenda_payment", source_id=p.id, kind="income", direction="in",
                when_local=_local_date(p.paid_at, zone), when_utc=p.paid_at, amount=p.amount, currency=p.currency,
                category=category, description=f"{DERIVED_CATEGORIES[category]}"
                + (f" · {service}" if service else "") + f" · {AGENDA_METHODS.get(p.method, p.method)}",
                reference=p.reference, payment_method=p.method, provider_payment_id=p.provider_payment_id,
                provider="mercadopago" if p.method == "mercadopago" else None,
                appointment={"id": p.appointment_id, "service_name": service}, editable=False))
    if filters["type"] in (None, "refund"):
        query = select(AgendaPaymentRefund, AgendaAppointmentPayment).join(
            AgendaAppointmentPayment, AgendaAppointmentPayment.id == AgendaPaymentRefund.payment_id).where(
            AgendaPaymentRefund.tenant_id == tenant_id, AgendaAppointmentPayment.status != "cancelled",
            AgendaPaymentRefund.created_at >= lo, AgendaPaymentRefund.created_at < hi)
        if filters["currency"]:
            query = query.where(AgendaAppointmentPayment.currency == filters["currency"])
        rows = db.session.execute(query).all()
        names = _agenda_service_names([p.appointment_id for _, p in rows])
        for r, p in rows:
            if not _wanted(filters, "refund", "reembolso_cita", p.currency):
                continue
            service = names.get(p.appointment_id)
            out.append(_movement(
                source="agenda_refund", source_id=r.id, kind="refund", direction="out",
                when_local=_local_date(r.created_at, zone), when_utc=r.created_at, amount=r.amount,
                currency=p.currency, category="reembolso_cita",
                description=DERIVED_CATEGORIES["reembolso_cita"] + (f" · {service}" if service else ""),
                original={"source": "agenda_payment", "source_id": p.id, "provider_payment_id": p.provider_payment_id},
                appointment={"id": p.appointment_id, "service_name": service}, editable=False))
    return out


def _has_agenda_payments(tenant_id):
    return db.session.scalar(select(AgendaAppointmentPayment.id).where(
        AgendaAppointmentPayment.tenant_id == tenant_id).limit(1)) is not None


def _sort_key(row):
    return (row["effective_date"], row["effective_at"] or "", row["id"])


def totals(rows):
    """Totales por moneda, calculados exactamente sobre los movimientos filtrados."""
    out = {}
    for r in rows:
        t = out.setdefault(r["currency"], {"income": Decimal("0"), "expenses": Decimal("0"),
                                            "refunds": Decimal("0"), "net": Decimal("0"), "count": 0})
        amount = Decimal(r["amount"])
        key = {"income": "income", "expense": "expenses", "refund": "refunds"}[r["type"]]
        t[key] += amount
        t["net"] += amount if r["direction"] == "in" else -amount
        t["count"] += 1
    return {cur: {k: (_money(v) if k != "count" else v) for k, v in vals.items()}
            for cur, vals in sorted(out.items())}


def platform_movements(filters):
    zone = platform_zone()
    rows = _mp_rows(filters, zone, tenant_id=filters.get("tenant_id"), perspective="platform")
    rows += _expense_rows("platform", None, filters, zone)
    rows.sort(key=_sort_key, reverse=True)
    return rows


def tenant_movements(tenant_id, filters):
    zone = tenant_zone(tenant_id)
    rows = _client_payment_rows(tenant_id, filters, zone)
    rows += _agenda_rows(tenant_id, filters, zone)
    if not filters.get("event_id"):
        rows += _mp_rows(filters, zone, tenant_id=tenant_id, perspective="tenant")
    rows += _expense_rows("tenant", tenant_id, filters, zone)
    rows.sort(key=_sort_key, reverse=True)
    return rows


def paginate(rows, page, per_page):
    total = len(rows)
    start = (page - 1) * per_page
    return {"items": rows[start:start + per_page], "page": page, "per_page": per_page, "total": total,
            "pages": max(1, -(-total // per_page))}


def platform_notes():
    first = db.session.scalar(select(func.min(MPPayment.created_at)))
    return {
        "metric": "Flujo neto registrado (no es utilidad contable).",
        "income_source": "Pagos de suscripción verificados en Mercado Pago.",
        "available_since": first.date().isoformat() if first else None,
        "fees": "Mercado Pago no informa comisiones en la integración actual; regístralas como egreso "
                "«Comisiones de procesamiento de pagos» a partir del estado de cuenta.",
        "undated_reversals": _undated_reversals(),
        "partial_refunds": "Los reembolsos parciales de suscripciones no se detectan en la integración actual.",
    }


def tenant_notes(tenant_id):
    first = db.session.scalar(select(func.min(func.coalesce(ContractPayment.paid_at, ContractPayment.confirmed_at)))
                              .where(ContractPayment.tenant_id == tenant_id, ContractPayment.status == "confirmed"))
    notes = {
        "metric": "Flujo neto registrado (no es utilidad contable).",
        "income_source": "Pagos de contratos confirmados por tu empresa.",
        "available_since": first.date().isoformat() if first else None,
        "undated_reversals": _undated_reversals(tenant_id),
        "client_refunds": "El sistema todavía no registra devoluciones a clientes.",
    }
    if _has_agenda_payments(tenant_id):  # AGENDA-DASH-01
        agenda_first = db.session.scalar(select(func.min(AgendaAppointmentPayment.paid_at)).where(
            AgendaAppointmentPayment.tenant_id == tenant_id, AgendaAppointmentPayment.status.in_(AGENDA_RECEIVED)))
        if agenda_first and (first is None or agenda_first < first):
            notes["available_since"] = agenda_first.date().isoformat()
        notes["income_source"] = ("Pagos de contratos confirmados por tu empresa y cobros de citas de EasiAcc Agenda "
                                  "(los cobros por revisar no se incluyen).")
        notes["client_refunds"] = ("Las devoluciones de cobros de citas se registran; las devoluciones de pagos de "
                                   "contratos todavía no.")
    return notes


def tenant_receivables(tenant_id):
    """Información separada (no forma parte del flujo): saldo por cobrar de contratos activos
    y pagos registrados pendientes de confirmar."""
    contracts = db.session.execute(select(Contract.currency, func.sum(Contract.total)).where(
        Contract.tenant_id == tenant_id, Contract.status == "active").group_by(Contract.currency)).all()
    confirmed = dict(db.session.execute(select(ContractPayment.currency, func.sum(ContractPayment.amount)).join(
        Contract, (Contract.id == ContractPayment.contract_id) & (Contract.tenant_id == ContractPayment.tenant_id)
    ).where(ContractPayment.tenant_id == tenant_id, ContractPayment.status == "confirmed",
            Contract.status == "active").group_by(ContractPayment.currency)).all())
    pending = dict(db.session.execute(select(ContractPayment.currency, func.sum(ContractPayment.amount)).where(
        ContractPayment.tenant_id == tenant_id, ContractPayment.status == "pending")
        .group_by(ContractPayment.currency)).all())
    out = {}
    for currency, total in contracts:
        out.setdefault(currency, {})["receivable"] = _money(Decimal(total or 0) - Decimal(confirmed.get(currency) or 0))
    for currency, amount in pending.items():
        out.setdefault(currency, {})["pending_confirmation"] = _money(amount or 0)
    return out


# ----------------------------------------------------------------------------
# Egresos manuales
# ----------------------------------------------------------------------------

def expense_dict(e, *, events=None):
    events = events or {}
    categories = PLATFORM_EXPENSE_CATEGORIES if e.scope == "platform" else TENANT_EXPENSE_CATEGORIES
    return {
        "id": e.id, "scope": e.scope, "expense_date": e.expense_date.isoformat(), "amount": _money(e.amount),
        "currency": e.currency, "category": e.category, "category_label": categories.get(e.category, e.category),
        "description": e.description, "status": e.status, "version": e.version,
        "event": {"id": e.event_id, "name": events.get(e.event_id)} if e.event_id else None,
        "created_by": e.created_by, "created_at": e.created_at.isoformat() + "Z",
        "updated_at": e.updated_at.isoformat() + "Z",
    }


def _snapshot(e):
    return {"expense_date": e.expense_date.isoformat(), "amount": _money(e.amount), "currency": e.currency,
            "category": e.category, "description": e.description, "event_id": e.event_id, "status": e.status}


def _clean_expense(data, scope, tenant_id, zone, *, partial=False):
    if not isinstance(data, dict):
        raise FinanceError("invalid_body", 400)
    allowed = {"expense_date", "amount", "currency", "category", "description", "event_id", "reason", "version"}
    unknown = set(data) - allowed
    if unknown:
        raise FinanceError("unknown_fields", 400, fields=sorted(unknown))
    clean = {}
    if "expense_date" in data or not partial:
        d = _parse_date(data.get("expense_date"), "expense_date")
        if d is None:
            raise FinanceError("invalid_date", 422, field="expense_date")
        if d > datetime.now(zone).date():
            raise FinanceError("future_date", 422, field="expense_date")
        clean["expense_date"] = d
    if "amount" in data or not partial:
        raw = data.get("amount")
        if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
            raise FinanceError("invalid_amount", 422)
        try:
            amount = Decimal(str(raw))
        except InvalidOperation:
            raise FinanceError("invalid_amount", 422)
        if not amount.is_finite() or amount <= 0 or amount > MAX_AMOUNT or amount != amount.quantize(Decimal("0.01")):
            raise FinanceError("invalid_amount", 422)
        clean["amount"] = amount
    if "currency" in data or not partial:
        currency = data.get("currency", "MXN")
        if currency not in CURRENCIES:
            raise FinanceError("invalid_currency", 422)
        clean["currency"] = currency
    if "category" in data or not partial:
        categories = PLATFORM_EXPENSE_CATEGORIES if scope == "platform" else TENANT_EXPENSE_CATEGORIES
        if data.get("category") not in categories:
            # La suscripción a EasiAcc se toma del pago de origen; no se captura a mano.
            raise FinanceError("invalid_category", 422)
        clean["category"] = data["category"]
    if "description" in data or not partial:
        text = data.get("description")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 500:
            raise FinanceError("invalid_description", 422)
        clean["description"] = text.strip()
    if "event_id" in data:
        event_id = data.get("event_id")
        if event_id is None:
            clean["event_id"] = None
        elif scope != "tenant":
            raise FinanceError("event_not_allowed", 422)
        else:
            if isinstance(event_id, bool) or not isinstance(event_id, int):
                raise FinanceError("invalid_event_id", 422)
            # La pertenencia se valida contra la empresa resuelta por la sesión.
            if db.session.scalar(select(Event.id).where(Event.id == event_id, Event.tenant_id == tenant_id)) is None:
                raise FinanceError("event_not_found", 404)
            clean["event_id"] = event_id
    return clean


def _reason(data, required):
    reason = data.get("reason") if isinstance(data, dict) else None
    if reason is None and not required:
        return None
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise FinanceError("reason_required", 422)
    return reason.strip()


def _audit(actor_id, action, expense, details):
    from app.services.platform_service import record_audit
    record_audit(actor_id, action, tenant_id=expense.tenant_id, target_type="finance_expense",
                 target_id=expense.id, details=details)


def create_expense(scope, tenant_id, actor_id, data, zone):
    clean = _clean_expense(data, scope, tenant_id, zone)
    expense = FinanceExpense(scope=scope, tenant_id=tenant_id if scope == "tenant" else None, version=1,
                             created_by=actor_id, created_at=utc_now(), updated_at=utc_now(), status="active",
                             event_id=clean.pop("event_id", None), **clean)
    db.session.add(expense)
    db.session.flush()
    after = _snapshot(expense)
    db.session.add(FinanceExpenseRevision(expense_id=expense.id, action="created", actor_id=actor_id, after=after))
    _audit(actor_id, "finance.expense_created", expense, {"scope": scope, **after})
    return expense


def _locked(scope, tenant_id, expense_id):
    query = select(FinanceExpense).where(FinanceExpense.id == expense_id, FinanceExpense.scope == scope)
    query = query.where(FinanceExpense.tenant_id == tenant_id) if scope == "tenant" \
        else query.where(FinanceExpense.tenant_id.is_(None))
    expense = db.session.scalar(query.with_for_update())
    if expense is None:
        raise FinanceError("expense_not_found", 404)
    return expense


def get_expense(scope, tenant_id, expense_id):
    query = select(FinanceExpense).where(FinanceExpense.id == expense_id, FinanceExpense.scope == scope)
    query = query.where(FinanceExpense.tenant_id == tenant_id) if scope == "tenant" \
        else query.where(FinanceExpense.tenant_id.is_(None))
    expense = db.session.scalar(query)
    if expense is None:
        raise FinanceError("expense_not_found", 404)
    return expense


def update_expense(scope, tenant_id, actor_id, expense_id, data, zone):
    reason = _reason(data, required=True)
    clean = _clean_expense(data, scope, tenant_id, zone, partial=True)
    expense = _locked(scope, tenant_id, expense_id)
    if expense.status != "active":
        raise FinanceError("expense_voided", 409)
    version = data.get("version")
    if version is not None and version != expense.version:
        raise FinanceError("stale_version", 409, current_version=expense.version)
    before = _snapshot(expense)
    for key, value in clean.items():
        setattr(expense, key, value)
    after = _snapshot(expense)
    if after == before:
        return expense, False
    expense.version += 1
    expense.updated_by, expense.updated_at = actor_id, utc_now()
    db.session.add(FinanceExpenseRevision(expense_id=expense.id, action="updated", actor_id=actor_id,
                                          reason=reason, before=before, after=after))
    _audit(actor_id, "finance.expense_corrected", expense, {"reason": reason, "before": before, "after": after})
    return expense, True


def void_expense(scope, tenant_id, actor_id, expense_id, data):
    reason = _reason(data, required=True)
    expense = _locked(scope, tenant_id, expense_id)
    if expense.status == "voided":
        return expense, False  # reintento seguro
    before = _snapshot(expense)
    expense.status, expense.version = "voided", expense.version + 1
    expense.updated_by, expense.updated_at = actor_id, utc_now()
    db.session.add(FinanceExpenseRevision(expense_id=expense.id, action="voided", actor_id=actor_id,
                                          reason=reason, before=before, after=_snapshot(expense)))
    _audit(actor_id, "finance.expense_voided", expense, {"reason": reason, "before": before})
    return expense, True


def expense_history(expense):
    from app.services.platform_service import _emails
    rows = db.session.scalars(select(FinanceExpenseRevision).where(
        FinanceExpenseRevision.expense_id == expense.id).order_by(FinanceExpenseRevision.id)).all()
    emails = _emails({r.actor_id for r in rows})
    return [{"id": r.id, "action": r.action, "actor_email": emails.get(r.actor_id), "reason": r.reason,
             "before": r.before, "after": r.after, "created_at": r.created_at.isoformat() + "Z"} for r in rows]


def options(scope):
    categories = PLATFORM_EXPENSE_CATEGORIES if scope == "platform" else TENANT_EXPENSE_CATEGORIES
    derived = ("suscripcion", "reembolso", "contracargo") if scope == "platform" else \
        ("anticipo", "abono", "cita_anticipo", "cita_pago", "suscripcion_easiacc", "reembolso", "reembolso_cita",
         "contracargo")
    return {
        "currencies": list(CURRENCIES),
        "expense_categories": [{"code": k, "name": v} for k, v in categories.items()],
        "derived_categories": [{"code": k, "name": DERIVED_CATEGORIES[k]} for k in derived],
        "types": [{"code": "income", "name": "Ingreso"}, {"code": "expense", "name": "Egreso"},
                  {"code": "refund", "name": "Reembolso"}],
    }


CSV_COLUMNS = [
    ("effective_date", "Fecha"), ("type_label", "Tipo"), ("category_label", "Categoría"),
    ("description", "Descripción"), ("signed_amount", "Importe"), ("currency", "Moneda"),
    ("ref", "Referencia"), ("source", "Fuente"), ("source_id", "ID origen"),
]
_TYPE_LABELS = {"income": "Ingreso", "expense": "Egreso", "refund": "Reembolso"}


def csv_rows(rows, *, scope):
    for r in rows:
        ref = (r.get("tenant") or {}).get("name") if scope == "platform" else \
            ((r.get("contract") or {}).get("number") or (r.get("event") or {}).get("name")
             or (f"Cita {r['appointment']['id']}" if r.get("appointment") else None))
        yield {**r, "type_label": _TYPE_LABELS[r["type"]], "ref": ref,
               "signed_amount": r["amount"] if r["direction"] == "in" else "-" + r["amount"]}
