"""AGENDA-PAYMENTS-01: cobros de citas — anticipos en línea, pagos manuales, reembolsos y conciliación.

Invariantes:

- **El dinero nunca se infiere.** Un pago en línea se confirma solo consultando la API de Mercado Pago con el token de
  la empresa (reutiliza PAY-01: ``online_payment_service``) y solo si su ``external_reference`` coincide con el enlace.
  La notificación únicamente dispara la consulta.
- **Sin doble reserva por pagos tardíos.** Un anticipo aprobado confirma la cita solo si el apartado
  (``pending_payment``) sigue vigente al procesarlo; si venció o la cita se canceló, el pago se registra (el dinero es
  real) con ``review_reason`` y se avisa a la empresa para reprogramar o reembolsar.
- **Nada se borra.** Un registro manual equivocado se cancela con motivo; los reembolsos se acumulan en
  ``refunded_amount`` con una fila por reembolso (``agenda_payment_refunds``).
- Montos en ``Numeric(12,2)`` y en la moneda congelada de la cita; un cobro no puede exceder el saldo.
- Bandera ``payments.mercadopago_connect`` **apagada**: sin ella no se crean enlaces ni se reembolsa por la API; los
  pagos manuales funcionan siempre.
- Las funciones de escritura no hacen commit salvo las que llaman a Mercado Pago (``ensure_link``, ``refund``,
  ``sync_link``, ``process_notification``), que confirman antes o después de la llamada externa.
"""
import logging
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from flask import current_app
from sqlalchemy import func, select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment, AgendaAppointmentItem, AgendaBookingPage
from app.models.agenda_payments import (
    MANUAL_METHODS, PAYMENT_KINDS, AgendaAppointmentPayment, AgendaPaymentLink, AgendaPaymentRefund,
)
from app.models.branches import Branch
from app.models.crm import Client
from app.models.tenant import Tenant
from app.services import agenda_availability_service as engine
from app.services import online_payment_service as mp
from app.services.agenda_catalog_service import CatalogError, money
from app.services.branch_service import DEFAULT_TIMEZONE, _audit, _parse_date, _text, zone

logger = logging.getLogger(__name__)

UTC = timezone.utc
CENT = Decimal("0.01")
ZERO = Decimal("0.00")
RECORD_FIELDS = {"amount", "method", "kind", "reference", "notes", "paid_at"}
HOLD_LIMITS = (10, 1440)
MAX_REPORT_DAYS = 62
RECONCILE_WINDOW = timedelta(days=3)
ACTIVE = ("confirmed",)  # cuentan para el saldo


def _now(now=None):
    return (now or datetime.now(UTC)).astimezone(UTC).replace(tzinfo=None)


def _q(value):
    return Decimal(str(value or 0)).quantize(CENT)


# ---------------------------------------------------------------------------------------------- disponibilidad

def online_available(tenant_id):
    """¿Se pueden cobrar anticipos en línea? Bandera de plataforma + configuración + conexión activa de la empresa."""
    if not mp.is_enabled() or not mp.is_configured():
        return False
    conn = mp._connection(tenant_id)
    return conn is not None and conn.status == "active"


def _provider(fn, *args, **kwargs):
    """Llama a Mercado Pago traduciendo sus errores al formato de Agenda."""
    try:
        return fn(*args, **kwargs)
    except mp.OnlinePaymentError as exc:
        raise CatalogError(exc.code, exc.status) from None


# ---------------------------------------------------------------------------------------------- consultas

def _item(appointment_id):
    return db.session.scalar(select(AgendaAppointmentItem).where(
        AgendaAppointmentItem.appointment_id == appointment_id).order_by(AgendaAppointmentItem.id))


def _appointment(tenant_id, appointment_id, *, lock=False):
    query = select(AgendaAppointment).where(AgendaAppointment.tenant_id == tenant_id,
                                            AgendaAppointment.id == appointment_id)
    appointment = db.session.scalar(query.with_for_update() if lock else query)
    if appointment is None:
        raise CatalogError("appointment_not_found", 404)
    return appointment


def _payments(appointment_id):
    return db.session.scalars(select(AgendaAppointmentPayment).where(
        AgendaAppointmentPayment.appointment_id == appointment_id)
        .order_by(AgendaAppointmentPayment.paid_at, AgendaAppointmentPayment.id)).all()


def summary(appointment, *, payments=None, item=None):
    """Precio, anticipo, cobrado (neto de reembolsos), saldo y pagos en revisión de una cita."""
    item = item if item is not None else _item(appointment.id)
    payments = payments if payments is not None else _payments(appointment.id)
    price = _q(item.price) if item else ZERO
    deposit = _q(item.deposit_amount) if item else ZERO
    paid = sum((_q(p.amount) - _q(p.refunded_amount) for p in payments if p.status in ACTIVE), ZERO)
    review = sum((_q(p.amount) for p in payments if p.status == "pending"), ZERO)
    refunded = sum((_q(p.refunded_amount) for p in payments), ZERO)
    return {
        "currency": item.currency if item else None, "price": str(price), "deposit_required": str(deposit),
        "paid": str(paid), "refunded": str(refunded), "balance": str(max(price - paid, ZERO)),
        "pending_review": str(review), "deposit_paid": deposit > 0 and paid >= deposit,
        "fully_paid": price > 0 and paid >= price,
    }


def serialize_payment(p, *, refunds=None):
    """``refunds``: reembolsos ya cargados de este pago (AGENDA-QA-01, reportes); ``None`` = consultarlos."""
    if refunds is None:
        refunds = db.session.scalars(select(AgendaPaymentRefund).where(
            AgendaPaymentRefund.payment_id == p.id).order_by(AgendaPaymentRefund.id))
    return {
        "id": p.id, "appointment_id": p.appointment_id, "kind": p.kind, "method": p.method, "status": p.status,
        "amount": str(_q(p.amount)), "refunded_amount": str(_q(p.refunded_amount)),
        "net_amount": str(_q(p.amount) - _q(p.refunded_amount)), "currency": p.currency, "reference": p.reference,
        "notes": p.notes, "review_reason": p.review_reason, "provider_payment_id": p.provider_payment_id,
        "paid_at": engine._iso(p.paid_at), "created_by": p.created_by, "created_at": engine._iso(p.created_at),
        "cancelled_at": engine._iso(p.cancelled_at) if p.cancelled_at else None, "cancel_reason": p.cancel_reason,
        "refunds": [{"id": r.id, "amount": str(_q(r.amount)), "reason": r.reason, "source": r.source,
                     "created_by": r.created_by, "created_at": engine._iso(r.created_at)}
                    for r in refunds],
    }


def serialize_link(link, *, now=None):
    now = _now(now)
    open_ = link.status == "open" and link.expires_at > now
    return {
        "id": link.id, "appointment_id": link.appointment_id, "amount": str(_q(link.amount)),
        "currency": link.currency, "status": "expired" if link.status == "open" and not open_ else link.status,
        "checkout_url": link.checkout_url if open_ else None, "live_mode": bool(link.live_mode),
        "provider_status": link.provider_status, "payment_id": link.payment_id,
        "expires_at": engine._iso(link.expires_at), "paid_at": engine._iso(link.paid_at) if link.paid_at else None,
        "created_at": engine._iso(link.created_at),
        "last_checked_at": engine._iso(link.last_checked_at) if link.last_checked_at else None,
    }


def _links(appointment_id):
    return db.session.scalars(select(AgendaPaymentLink).where(AgendaPaymentLink.appointment_id == appointment_id)
                              .order_by(AgendaPaymentLink.id.desc())).all()


def list_payments(tenant_id, appointment_id):
    appointment = _appointment(tenant_id, appointment_id)
    payments = _payments(appointment.id)
    return {"summary": summary(appointment, payments=payments),
            "payments": [serialize_payment(p) for p in payments],
            "links": [serialize_link(link) for link in _links(appointment.id)],
            "online_available": online_available(tenant_id)}


# ---------------------------------------------------------------------------------------------- pagos manuales

def _paid_at(value, now):
    if value is None:
        return now
    if not isinstance(value, str):
        raise CatalogError("invalid_datetime", field="paid_at")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise CatalogError("invalid_datetime", field="paid_at") from None
    if parsed.tzinfo is None:
        raise CatalogError("invalid_datetime", field="paid_at")
    parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    if parsed > now + timedelta(minutes=5) or parsed < now - timedelta(days=365):
        raise CatalogError("invalid_datetime", field="paid_at")
    return parsed


def record_payment(tenant_id, actor_id, appointment_id, body, *, now=None):
    """Registra un cobro manual (efectivo, tarjeta en terminal, transferencia u otro). Queda confirmado."""
    if not isinstance(body, dict) or set(body) - RECORD_FIELDS:
        raise CatalogError("invalid_fields")
    now = _now(now)
    method = body.get("method")
    if method not in MANUAL_METHODS:
        raise CatalogError("invalid_payment_method", field="method")
    amount = money(body.get("amount"), "amount")
    if amount <= 0:
        raise CatalogError("invalid_amount", field="amount")
    reference = _text(body.get("reference"), "reference", 80)
    notes = _text(body.get("notes"), "notes", 300)
    paid_at = _paid_at(body.get("paid_at"), now)
    appointment = _appointment(tenant_id, appointment_id, lock=True)
    if appointment.status == "expired":
        raise CatalogError("appointment_expired", 409)
    item = _item(appointment.id)
    state = summary(appointment, item=item)
    kind = body.get("kind")
    if kind is None:
        kind = "deposit" if Decimal(state["deposit_required"]) > 0 and not state["deposit_paid"] else "payment"
    if kind not in PAYMENT_KINDS:
        raise CatalogError("invalid_payment_kind", field="kind")
    if amount > Decimal(state["balance"]):
        raise CatalogError("payment_exceeds_balance", 409, balance=state["balance"])
    payment = AgendaAppointmentPayment(
        tenant_id=tenant_id, appointment_id=appointment.id, kind=kind, method=method, status="confirmed",
        amount=amount, currency=item.currency if item else "MXN", reference=reference or None, notes=notes or None,
        paid_at=paid_at, created_by=actor_id)
    db.session.add(payment)
    db.session.flush()
    _audit(actor_id, "agenda.payment.recorded", tenant_id, "agenda_appointment", appointment.id,
           {"payment_id": payment.id, "amount": str(amount), "currency": payment.currency, "method": method,
            "kind": kind})
    return payment


def _payment(tenant_id, appointment_id, payment_id, *, lock=False):
    query = select(AgendaAppointmentPayment).where(AgendaAppointmentPayment.tenant_id == tenant_id,
                                                   AgendaAppointmentPayment.appointment_id == appointment_id,
                                                   AgendaAppointmentPayment.id == payment_id)
    payment = db.session.scalar(query.with_for_update() if lock else query)
    if payment is None:
        raise CatalogError("payment_not_found", 404)
    return payment


def _reason(value):
    reason = _text(value, "reason", 300, required=True)
    if len(reason) < 3:
        raise CatalogError("required_field", field="reason")
    return reason


def cancel_payment(tenant_id, actor_id, appointment_id, payment_id, body, *, now=None):
    """Anula un registro manual equivocado (no es un reembolso: el dinero nunca se recibió)."""
    if not isinstance(body, dict) or set(body) - {"reason"}:
        raise CatalogError("invalid_fields")
    reason = _reason(body.get("reason"))
    _appointment(tenant_id, appointment_id, lock=True)
    payment = _payment(tenant_id, appointment_id, payment_id, lock=True)
    if payment.method not in MANUAL_METHODS:
        raise CatalogError("online_payment_not_cancellable", 409)
    if payment.status != "confirmed" or _q(payment.refunded_amount) > 0:
        raise CatalogError("payment_not_cancellable", 409)
    payment.status, payment.cancelled_by, payment.cancelled_at = "cancelled", actor_id, _now(now)
    payment.cancel_reason = reason
    _audit(actor_id, "agenda.payment.cancelled", tenant_id, "agenda_appointment", appointment_id,
           {"payment_id": payment.id, "amount": str(_q(payment.amount))})
    db.session.flush()
    return payment


def _add_refund(payment, amount, *, source, actor_id=None, reason=None, provider_refund_id=None):
    payment.refunded_amount = _q(payment.refunded_amount) + amount
    if payment.refunded_amount >= _q(payment.amount):
        payment.refunded_amount = _q(payment.amount)
        payment.status = "refunded"
    db.session.add(AgendaPaymentRefund(tenant_id=payment.tenant_id, payment_id=payment.id, amount=amount,
                                       reason=reason, source=source, provider_refund_id=provider_refund_id,
                                       created_by=actor_id))


def refund(tenant_id, actor_id, appointment_id, payment_id, body):
    """Reembolsa total o parcialmente un cobro confirmado.

    Manual: registra que la empresa devolvió el dinero por fuera. Mercado Pago: pide el reembolso a la API con el token
    de la empresa (requiere la bandera encendida); si no, la empresa reembolsa en su cuenta y concilia con «Revisar»."""
    if not isinstance(body, dict) or set(body) - {"amount", "reason"}:
        raise CatalogError("invalid_fields")
    reason = _reason(body.get("reason"))
    _appointment(tenant_id, appointment_id, lock=True)
    payment = _payment(tenant_id, appointment_id, payment_id, lock=True)
    if payment.status != "confirmed":
        raise CatalogError("payment_not_refundable", 409)
    remaining = _q(payment.amount) - _q(payment.refunded_amount)
    amount = remaining if body.get("amount") is None else money(body.get("amount"), "amount")
    if amount <= 0:
        raise CatalogError("invalid_amount", field="amount")
    if amount > remaining:
        raise CatalogError("refund_exceeds_payment", 409, refundable=str(remaining))
    refund_id = None
    if payment.method == "mercadopago":
        if not online_available(tenant_id):
            raise CatalogError("online_refund_unavailable", 409)
        count = db.session.scalar(select(func.count(AgendaPaymentRefund.id)).where(
            AgendaPaymentRefund.payment_id == payment.id)) or 0
        conn = mp._connection(tenant_id)
        db.session.commit()  # suelta los bloqueos antes de la llamada externa
        result = _provider(mp._provider_call, conn, "POST", f"/v1/payments/{payment.provider_payment_id}/refunds",
                           {"amount": float(amount)}, idempotency_key=f"eaa-refund-{payment.id}-{count + 1}")
        refund_id = str((result or {}).get("id") or "")[:40] or None
        _appointment(tenant_id, appointment_id, lock=True)
        payment = _payment(tenant_id, appointment_id, payment_id, lock=True)
        remaining = _q(payment.amount) - _q(payment.refunded_amount)
        amount = min(amount, remaining)  # una notificación pudo registrar parte mientras tanto
        if amount <= 0:
            db.session.commit()
            return payment
    _add_refund(payment, amount, source="mercadopago" if payment.method == "mercadopago" else "manual",
                actor_id=actor_id, reason=reason, provider_refund_id=refund_id)
    _audit(actor_id, "agenda.payment.refunded", tenant_id, "agenda_appointment", appointment_id,
           {"payment_id": payment.id, "amount": str(amount), "method": payment.method})
    db.session.commit()
    return payment


# ---------------------------------------------------------------------------------------------- anticipo en línea

def page_hold_minutes(tenant_id):
    page = db.session.get(AgendaBookingPage, tenant_id)
    return page.deposit_hold_minutes if page else 30


def wants_online_deposit(page, tenant_id, deposit):
    return bool(page is not None and page.online_deposits and deposit and deposit > 0 and online_available(tenant_id))


def _hold_open(appointment, now):
    return (appointment.status == "pending_payment" and appointment.hold_expires_at is not None
            and appointment.hold_expires_at > now)


def _open_link(appointment_id, now):
    return db.session.scalar(select(AgendaPaymentLink).where(
        AgendaPaymentLink.appointment_id == appointment_id, AgendaPaymentLink.status == "open",
        AgendaPaymentLink.expires_at > now).order_by(AgendaPaymentLink.id.desc()))


def ensure_link(appointment_id, *, now=None):
    """Enlace de pago vigente del anticipo de una cita en ``pending_payment`` (lo crea si no hay). Hace commit."""
    now = _now(now)
    appointment = db.session.scalar(select(AgendaAppointment).where(AgendaAppointment.id == appointment_id)
                                    .with_for_update())
    if appointment is None:
        raise CatalogError("appointment_not_found", 404)
    if not _hold_open(appointment, now):
        raise CatalogError("payment_not_pending", 409)
    existing = _open_link(appointment.id, now)
    if existing is not None:
        db.session.commit()
        return existing
    tenant_id = appointment.tenant_id
    if not online_available(tenant_id):
        raise CatalogError("online_payments_unavailable", 409)
    item = _item(appointment.id)
    deposit = _q(item.deposit_amount) if item else ZERO
    if deposit <= 0 or item.currency not in ("MXN", "USD"):
        raise CatalogError("payment_not_pending", 409)
    conn = mp._connection(tenant_id)
    business = db.session.get(Tenant, tenant_id)
    description = f"Anticipo · {item.service_name}"[:200]
    link = AgendaPaymentLink(
        tenant_id=tenant_id, appointment_id=appointment.id, public_id=secrets.token_hex(16),
        external_reference="eaa-" + secrets.token_hex(20), amount=deposit, currency=item.currency,
        description=description, live_mode=bool(conn.live_mode), status="open",
        expires_at=appointment.hold_expires_at)
    db.session.add(link)
    db.session.flush()
    preference = {
        "items": [{"id": f"agenda-appointment-{appointment.id}", "title": description, "quantity": 1,
                   "unit_price": float(deposit), "currency_id": item.currency}],
        "external_reference": link.external_reference,
        "notification_url": f"{mp._cfg('MP_CONNECT_WEBHOOK_BASE_URL').rstrip('/')}/agenda/{link.public_id}",
        "statement_descriptor": (business.name if business else "")[:22] or None,
        "expires": True,
        "expiration_date_from": mp._iso(now - timedelta(minutes=1)),
        "expiration_date_to": mp._iso(link.expires_at),
    }
    preference = {k: v for k, v in preference.items() if v is not None}
    result_url = f"{(current_app.config.get('FRONTEND_PUBLIC_URL') or '').rstrip('/')}/reservar/pago"
    if result_url.startswith("https://"):
        preference["back_urls"] = {"success": result_url, "pending": result_url, "failure": result_url}
        preference["auto_return"] = "approved"
    try:
        result = _provider(mp._provider_call, conn, "POST", "/checkout/preferences", preference,
                           idempotency_key=link.external_reference)
    except CatalogError:
        db.session.rollback()
        raise
    result = result if isinstance(result, dict) else {}
    url = result.get("init_point") if conn.live_mode else (result.get("sandbox_init_point")
                                                            or result.get("init_point"))
    if not result.get("id") or not isinstance(url, str) or not url.startswith("https://"):
        db.session.rollback()
        raise CatalogError("payment_provider_rejected", 502)
    link.preference_id, link.checkout_url = str(result["id"])[:120], url[:500]
    _audit(None, "agenda.payment_link.created", tenant_id, "agenda_appointment", appointment.id,
           {"link_id": link.id, "amount": str(deposit), "currency": link.currency})
    db.session.commit()
    return link


def public_payment(appointment, *, now=None):
    """Estado del anticipo para el cliente (portal y «Mi cita»). ``None`` si el servicio no pide anticipo."""
    now = _now(now)
    item = _item(appointment.id)
    deposit = _q(item.deposit_amount) if item else ZERO
    if deposit <= 0:
        return None
    payments = _payments(appointment.id)
    state = summary(appointment, payments=payments, item=item)
    link = _open_link(appointment.id, now) if appointment.status == "pending_payment" else None
    late = appointment.status in ("expired", "canceled") and any(
        p.method == "mercadopago" and p.review_reason and p.status == "confirmed" for p in payments)
    if late or any(p.status == "pending" for p in payments):
        status = "review"  # la empresa revisa (monto distinto o pago de una cita que ya no estaba apartada)
    elif state["deposit_paid"]:
        status = "paid"
    elif _hold_open(appointment, now):
        status = "pending"
    else:
        status = "offline"  # se paga en el negocio o el negocio se comunica
    return {"status": status, "deposit_amount": str(deposit), "currency": item.currency,
            "paid": state["paid"], "checkout_url": link.checkout_url if link and status == "pending" else None,
            "expires_at": engine._iso(appointment.hold_expires_at) if status == "pending" else None}


def close_open_links(appointment_id):
    """La cita se canceló: sus enlaces abiertos ya no deben cobrarse (si llega un pago, queda para revisión)."""
    for link in db.session.scalars(select(AgendaPaymentLink).where(
            AgendaPaymentLink.appointment_id == appointment_id, AgendaPaymentLink.status == "open")):
        link.status = "cancelled"


def notify_paid_cancellation(appointment):
    """Avisa a la empresa que el cliente canceló una cita con cobros (decide si reembolsa según su política)."""
    from app.services.website_service import notify
    try:
        with db.session.begin_nested():
            notify(appointment.tenant_id, "agenda_paid_cancellation", "Cancelación de una cita con anticipo",
                   "El cliente canceló en línea una cita con cobros registrados. Revisa si corresponde reembolso.",
                   f"/agenda/appointments/{appointment.id}", f"aga-cancel-{appointment.id}",
                   permission="agenda.payments.manage")
    except Exception:
        logger.warning("No se pudo avisar la cancelación de la cita %s", appointment.id)


# ---------------------------------------------------------------------------------------------- notificaciones MP

def process_notification(public_id, payment_id, signature, request_id, *, now=None):
    """Notificación de Mercado Pago de un anticipo. Devuelve ``"processed"`` o ``"ignored"``. Hace commit."""
    link = db.session.scalar(select(AgendaPaymentLink).where(AgendaPaymentLink.public_id == public_id))
    if link is None:
        raise CatalogError("payment_link_not_found", 404)
    secret = mp._cfg("MP_CONNECT_WEBHOOK_SECRET")
    if secret and signature and not mp.signature_valid(signature, request_id, payment_id, secret=secret):
        raise CatalogError("invalid_signature", 401)
    conn = mp._connection(link.tenant_id)
    payment = _provider(mp._provider_call, conn, "GET", f"/v1/payments/{payment_id}")
    if not isinstance(payment, dict):
        raise CatalogError("payment_provider_rejected", 502)
    applied = _apply(link.id, payment, now=now)
    db.session.commit()
    return "processed" if applied else "ignored"


def sync_link(tenant_id, link_id, *, now=None):
    """Busca en Mercado Pago los pagos del enlace (notificación perdida, reembolsos hechos en la cuenta). Commit."""
    link = db.session.scalar(select(AgendaPaymentLink).where(AgendaPaymentLink.tenant_id == tenant_id,
                                                             AgendaPaymentLink.id == link_id))
    if link is None:
        raise CatalogError("payment_link_not_found", 404)
    _sync(link, now=now)
    db.session.commit()
    return db.session.get(AgendaPaymentLink, link_id)


def _sync(link, *, now=None):
    conn = mp._connection(link.tenant_id)
    found = _provider(mp._provider_call, conn, "GET", "/v1/payments/search?" + urlencode({
        "external_reference": link.external_reference, "sort": "date_created", "criteria": "asc"}))
    results = found.get("results") if isinstance(found, dict) else None
    for payment in (results if isinstance(results, list) else []):
        if isinstance(payment, dict):
            _apply(link.id, payment, now=now)
    link = db.session.get(AgendaPaymentLink, link.id)
    link.last_checked_at = _now(now)


def _apply(link_id, payment, *, now=None):
    """Aplica el estado de un pago de Mercado Pago a su enlace y a la cita. No hace commit."""
    now = _now(now)
    link = db.session.scalar(select(AgendaPaymentLink).where(AgendaPaymentLink.id == link_id).with_for_update())
    if link is None or payment.get("external_reference") != link.external_reference:
        return False
    provider_id = str(payment.get("id") or "")[:40]
    status = str(payment.get("status") or "")[:30]
    if not provider_id or not status:
        return False
    if link.provider_status in ("approved",) + mp.REVERSED and link.provider_payment_id != provider_id:
        return True  # el enlace ya tiene un pago aprobado; otros intentos no lo reemplazan
    link.provider_payment_id, link.provider_status, link.last_checked_at = provider_id, status, now
    if status == "approved" or status in mp.REVERSED:
        record = _record_online(link, payment, provider_id, now)
        _reconcile_refunds(link, record, payment, status)
    return True


def _record_online(link, payment, provider_id, now):
    existing = db.session.scalar(select(AgendaAppointmentPayment).where(
        AgendaAppointmentPayment.tenant_id == link.tenant_id,
        AgendaAppointmentPayment.provider_payment_id == provider_id).with_for_update())
    if existing is not None:
        link.payment_id, link.status = existing.id, "paid"
        return existing
    appointment = db.session.scalar(select(AgendaAppointment).where(
        AgendaAppointment.id == link.appointment_id).with_for_update())
    try:
        amount = Decimal(str(payment.get("transaction_amount"))).quantize(CENT)
    except (InvalidOperation, ValueError):
        amount = ZERO
    currency = str(payment.get("currency_id") or "")[:3]
    paid_at = mp._parse_dt(payment.get("date_approved")) or now
    problems = []
    mismatch = amount <= 0 or amount != _q(link.amount) or currency != link.currency
    if mismatch:
        problems.append(f"Mercado Pago informó {amount} {currency}; el anticipo era {link.amount} {link.currency}")
        amount = amount if amount > 0 else _q(link.amount)
    if not _hold_open(appointment, now):
        problems.append("la cita ya no estaba apartada al recibir el pago (venció o se canceló)")
    record = AgendaAppointmentPayment(
        tenant_id=link.tenant_id, appointment_id=link.appointment_id, kind="deposit", method="mercadopago",
        # Un monto distinto queda pendiente de revisión; un pago correcto de una cita vencida es dinero recibido
        # (cuenta en el saldo) pero se marca para que la empresa reprograme o reembolse.
        status="pending" if mismatch else "confirmed",
        amount=amount, currency=currency if len(currency) == 3 else link.currency,
        reference=f"MP-{provider_id}", provider_payment_id=provider_id, link_id=link.id, paid_at=paid_at,
        review_reason=("; ".join(problems))[:200] or None, notes="Anticipo pagado en línea con Mercado Pago.")
    db.session.add(record)
    db.session.flush()
    link.payment_id, link.status, link.paid_at = record.id, "paid", paid_at
    if not problems:
        page = db.session.get(AgendaBookingPage, appointment.tenant_id)
        target = "confirmed" if page is None or page.auto_confirm else "pending_confirmation"
        from app.services.agenda_booking_service import _history
        previous = appointment.status
        appointment.status, appointment.hold_expires_at = target, None
        _history(appointment, "status_changed", target, None, from_status=previous,
                 reason="Anticipo pagado en línea", details={"payment_id": record.id, "source": "mercadopago"})
        _notify(link, "agenda_deposit_paid", "Anticipo pagado en línea",
                f"{amount} {record.currency} — {link.description}", f"aga-paid-{provider_id}")
    else:
        _notify(link, "agenda_deposit_review", "Anticipo en línea por revisar",
                f"{amount} {record.currency} — {record.review_reason}", f"aga-review-{provider_id}")
    _audit(None, "agenda.payment.received_online", link.tenant_id, "agenda_appointment", link.appointment_id,
           {"payment_id": record.id, "amount": str(amount), "currency": record.currency,
            "confirmed_appointment": not problems})
    return record


def _reconcile_refunds(link, record, payment, status):
    """Iguala lo reembolsado según Mercado Pago (reembolsos hechos en su cuenta o contracargos)."""
    if record is None or record.status == "cancelled":
        return
    if status in mp.REVERSED:
        reported = _q(record.amount)
    else:
        try:
            reported = Decimal(str(payment.get("transaction_amount_refunded") or 0)).quantize(CENT)
        except (InvalidOperation, ValueError):
            return
    missing = min(reported, _q(record.amount)) - _q(record.refunded_amount)
    if missing <= 0:
        return
    if record.status == "pending":
        record.status = "confirmed"  # el reembolso cierra la revisión
    label = "Contracargo" if status == "charged_back" else "Reembolso"
    _add_refund(record, missing, source="provider", reason=f"{label} informado por Mercado Pago")
    _notify(link, "agenda_deposit_reversed", f"{label} de un anticipo en línea",
            f"{missing} {record.currency} — {link.description}", f"aga-{status}-{record.provider_payment_id}-"
            f"{record.refunded_amount}")


def _notify(link, kind, title, body, dedupe_key):
    from app.services.website_service import notify
    try:
        with db.session.begin_nested():
            notify(link.tenant_id, kind, title, body, f"/agenda/appointments/{link.appointment_id}", dedupe_key,
                   permission="agenda.payments.manage")
    except Exception:  # la notificación nunca debe impedir registrar el pago
        logger.warning("No se pudo crear la notificación del enlace de Agenda %s", link.id)


# ---------------------------------------------------------------------------------------------- conciliación

def reconcile(*, now=None):
    """Cron: revisa en Mercado Pago los enlaces recientes sin pago y marca vencidos los que ya expiraron."""
    now = _now(now)
    ids = db.session.scalars(select(AgendaPaymentLink.id).where(
        AgendaPaymentLink.status == "open", AgendaPaymentLink.created_at >= now - RECONCILE_WINDOW)
        .order_by(AgendaPaymentLink.id)).all()
    db.session.rollback()
    checked = errors = 0
    if ids and mp.is_configured():
        for link_id in ids:
            link = db.session.get(AgendaPaymentLink, link_id)
            try:
                _sync(link, now=now)
                db.session.commit()
                checked += 1
            except CatalogError as exc:
                db.session.rollback()
                errors += 1
                logger.warning("No se pudo conciliar el enlace de Agenda %s: %s", link_id, exc.code)
    expired = db.session.scalars(select(AgendaPaymentLink).where(
        AgendaPaymentLink.status == "open", AgendaPaymentLink.expires_at <= now).with_for_update()).all()
    for link in expired:
        link.status = "expired"
    db.session.commit()
    return {"checked": checked, "errors": errors, "expired": len(expired)}


# ---------------------------------------------------------------------------------------------- reporte

def report(tenant_id, *, date_from=None, date_to=None, branch_id=None, method=None, now=None):
    """Cobros por fecha de pago (corte de caja): detalle y totales por moneda y método. Fechas en hora local."""
    now = _now(now)
    if branch_id is not None:
        tz_name = db.session.scalar(select(Branch.timezone).where(Branch.tenant_id == tenant_id,
                                                                   Branch.id == branch_id))
        if tz_name is None:
            raise CatalogError("branch_not_found", 404)
    else:
        tz_name = db.session.scalar(select(Tenant.timezone).where(Tenant.id == tenant_id))
    tz = zone(tz_name or DEFAULT_TIMEZONE)
    first = _parse_date(date_from, "from") if date_from else now.replace(tzinfo=UTC).astimezone(tz).date()
    last = _parse_date(date_to, "to") if date_to else first
    if last < first:
        raise CatalogError("invalid_date_range")
    if (last - first).days + 1 > MAX_REPORT_DAYS:
        raise CatalogError("date_range_too_long", max_days=MAX_REPORT_DAYS)
    if method is not None and method not in MANUAL_METHODS + ("mercadopago",):
        raise CatalogError("invalid_payment_method", field="method")
    query = (select(AgendaAppointmentPayment, AgendaAppointment)
             .join(AgendaAppointment, AgendaAppointment.id == AgendaAppointmentPayment.appointment_id)
             .where(AgendaAppointmentPayment.tenant_id == tenant_id,
                    AgendaAppointmentPayment.paid_at >= engine.day_start_utc(first, tz),
                    AgendaAppointmentPayment.paid_at < engine.day_start_utc(last + timedelta(days=1), tz)))
    if branch_id is not None:
        query = query.where(AgendaAppointment.branch_id == branch_id)
    if method is not None:
        query = query.where(AgendaAppointmentPayment.method == method)
    rows = db.session.execute(query.order_by(AgendaAppointmentPayment.paid_at, AgendaAppointmentPayment.id)
                              .limit(2000)).all()
    totals = {}
    items = []
    # AGENDA-QA-01: clientes, conceptos y reembolsos por lotes (antes, varias consultas por cobro).
    from app.services.agenda_booking_service import prefetch
    preloaded = prefetch(list({a.id: a for _, a in rows}.values()))
    refunds = {}
    payment_ids = [p.id for p, _ in rows]
    for i in range(0, len(payment_ids), 500):
        for r in db.session.scalars(select(AgendaPaymentRefund).where(
                AgendaPaymentRefund.payment_id.in_(payment_ids[i:i + 500])).order_by(AgendaPaymentRefund.id)):
            refunds.setdefault(r.payment_id, []).append(r)
    for payment, appointment in rows:
        client = db.session.get(Client, appointment.client_id) if appointment.client_id else None
        item = preloaded["items"].get(appointment.id)
        data = serialize_payment(payment, refunds=refunds.get(payment.id, []))
        data.update({"appointment_start_at": engine._iso(appointment.start_at), "branch_id": appointment.branch_id,
                     "service_name": item.service_name if item else None,
                     "client_name": " ".join(filter(None, [client.first_name, client.last_name])) if client else None})
        items.append(data)
        if payment.status == "cancelled":
            continue
        bucket = totals.setdefault(payment.currency, {"received": ZERO, "refunded": ZERO, "pending_review": ZERO,
                                                      "by_method": {}})
        if payment.status == "pending":
            bucket["pending_review"] += _q(payment.amount)
            continue
        bucket["received"] += _q(payment.amount)
        bucket["refunded"] += _q(payment.refunded_amount)
        net = _q(payment.amount) - _q(payment.refunded_amount)
        bucket["by_method"][payment.method] = bucket["by_method"].get(payment.method, ZERO) + net
    return {
        "from": first.isoformat(), "to": last.isoformat(), "timezone": tz_name, "items": items,
        "totals": {cur: {"received": str(b["received"]), "refunded": str(b["refunded"]),
                         "net": str(b["received"] - b["refunded"]), "pending_review": str(b["pending_review"]),
                         "by_method": {k: str(v) for k, v in sorted(b["by_method"].items())}}
                   for cur, b in sorted(totals.items())},
    }
