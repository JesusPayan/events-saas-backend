"""PAY-01: cobro de contratos con la cuenta de Mercado Pago de cada empresa.

- Conexión OAuth (``state`` de un solo uso + PKCE); tokens cifrados con Fernet (``PAYMENTS_TOKEN_KEYS``).
- Enlaces de pago (preferencias de Checkout Pro creadas con el token de la empresa). Sin comisión de EasiAcc.
- Notificaciones: nunca se confía en su contenido; el pago se consulta en la API con el token de la empresa
  y solo se acepta si su ``external_reference`` coincide con el enlace.
- Un pago aprobado se registra como ``contract_payments`` confirmado (método ``mercadopago``); si no coincide
  con el enlace o excede el saldo queda pendiente para revisión. Reembolsos y contracargos → ``refunded``.
"""
import base64
import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from flask import current_app
from sqlalchemy import func, select

from app.extensions import db
from app.models.contract import Contract
from app.models.contract_payment import ContractPayment
from app.models.contract_payment_audit import ContractPaymentAudit
from app.models.online_payment import ContractPaymentLink, PaymentOAuthState, TenantPaymentConnection
from app.services import capability_service
from app.services.billing.mercadopago_client import MPError, call
from app.services.billing.mercadopago_service import signature_valid
from app.services.contract_payment_service import CENT, PaymentError, confirmed_total, parse_amount

logger = logging.getLogger(__name__)

FLAG = "payments.mercadopago_connect"
PROVIDER = "mercadopago"
STATE_TTL = timedelta(minutes=10)
REFRESH_MARGIN = timedelta(days=7)
REVERSED = ("refunded", "charged_back")
DEFAULT_AUTH_URL = "https://auth.mercadopago.com/authorization"


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class OnlinePaymentError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code = code
        self.status = status


# ---------------------------------------------------------------------------
# Configuración, bandera y cifrado
# ---------------------------------------------------------------------------

def _cfg(name, default=""):
    value = current_app.config.get(name)
    return value.strip() if isinstance(value, str) and value.strip() else default


def _https_or_testing(url):
    return url.startswith("https://") or (current_app.config.get("TESTING") and url.startswith("http://"))


def is_configured():
    return bool(
        _cfg("MP_CONNECT_CLIENT_ID") and _cfg("MP_CONNECT_CLIENT_SECRET")
        and _https_or_testing(_cfg("MP_CONNECT_REDIRECT_URI"))
        and _https_or_testing(_cfg("MP_CONNECT_WEBHOOK_BASE_URL"))
        and _fernet(silent=True) is not None
    )


def is_enabled():
    return capability_service.flag_enabled(FLAG)


def _require_available():
    if not is_enabled():
        raise OnlinePaymentError("feature_disabled", 403)
    if not is_configured():
        raise OnlinePaymentError("payments_not_configured", 503)


def _fernet(silent=False):
    keys = [k.strip() for k in (current_app.config.get("PAYMENTS_TOKEN_KEYS") or "").split(",") if k.strip()]
    try:
        return MultiFernet([Fernet(k.encode()) for k in keys]) if keys else _missing(silent)
    except (ValueError, TypeError):
        return _missing(silent)


def _missing(silent):
    if silent:
        return None
    raise OnlinePaymentError("payments_not_configured", 503)


def _encrypt(value):
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii") if value else None


def _decrypt(value):
    if not value:
        return None
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except InvalidToken:
        raise OnlinePaymentError("payment_credentials_unreadable", 503)


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Conexión OAuth
# ---------------------------------------------------------------------------

def _connection(tenant_id, lock=False):
    query = select(TenantPaymentConnection).where(TenantPaymentConnection.tenant_id == tenant_id,
                                                  TenantPaymentConnection.provider == PROVIDER)
    return db.session.scalar(query.with_for_update() if lock else query)


def serialize_connection(conn):
    if conn is None:
        return None
    return {
        "status": conn.status,
        "provider_user_id": conn.provider_user_id,
        "live_mode": bool(conn.live_mode),
        "last_error": conn.last_error,
        "connected_at": conn.connected_at.isoformat() if conn.connected_at else None,
        "token_expires_at": conn.token_expires_at.isoformat() if conn.token_expires_at else None,
        "disconnected_at": conn.disconnected_at.isoformat() if conn.disconnected_at else None,
    }


def connection_status(tenant_id):
    return {
        "provider": PROVIDER,
        "enabled": is_enabled(),
        "configured": is_configured(),
        "commission_percent": "0",
        "connection": serialize_connection(_connection(tenant_id)),
    }


def start_authorization(tenant_id, user_id):
    _require_available()
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)[:96]
    db.session.add(PaymentOAuthState(tenant_id=tenant_id, user_id=user_id, state_hash=_hash(state),
                                     code_verifier_enc=_encrypt(verifier), expires_at=utc_now() + STATE_TTL))
    db.session.commit()
    params = {
        "client_id": _cfg("MP_CONNECT_CLIENT_ID"),
        "response_type": "code",
        "platform_id": "mp",
        "state": state,
        "redirect_uri": _cfg("MP_CONNECT_REDIRECT_URI"),
    }
    if current_app.config.get("MP_CONNECT_USE_PKCE", True):
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        params.update(code_challenge=challenge, code_challenge_method="S256")
    return {"authorization_url": f"{_cfg('MP_CONNECT_AUTH_URL', DEFAULT_AUTH_URL)}?{urlencode(params)}",
            "expires_in_seconds": int(STATE_TTL.total_seconds())}


def complete_authorization(state, code):
    """Callback OAuth. Devuelve el ``tenant_id`` conectado o lanza ``OnlinePaymentError``."""
    if not isinstance(state, str) or not 10 <= len(state) <= 200:
        raise OnlinePaymentError("invalid_state")
    if not isinstance(code, str) or not 1 <= len(code) <= 500:
        raise OnlinePaymentError("invalid_code")
    record = db.session.scalar(select(PaymentOAuthState).where(
        PaymentOAuthState.state_hash == _hash(state)).with_for_update())
    if record is None or record.used_at is not None or record.expires_at < utc_now():
        db.session.rollback()
        raise OnlinePaymentError("invalid_state")
    record.used_at = utc_now()  # un solo uso, aunque falle el intercambio
    db.session.commit()
    _require_available()

    payload = {
        "client_id": _cfg("MP_CONNECT_CLIENT_ID"),
        "client_secret": _cfg("MP_CONNECT_CLIENT_SECRET"),
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": _cfg("MP_CONNECT_REDIRECT_URI"),
    }
    if current_app.config.get("MP_CONNECT_USE_PKCE", True):
        payload["code_verifier"] = _decrypt(record.code_verifier_enc)
    try:
        token = call("POST", "/oauth/token", payload)
    except MPError as exc:
        raise OnlinePaymentError("authorization_rejected" if exc.status_code and exc.status_code < 500
                                 else "payment_provider_unavailable", 502)
    if not isinstance(token, dict) or not token.get("access_token"):
        raise OnlinePaymentError("authorization_rejected", 502)

    conn = _connection(record.tenant_id, lock=True)
    if conn is None:
        conn = TenantPaymentConnection(tenant_id=record.tenant_id, provider=PROVIDER)
        db.session.add(conn)
    _store_token(conn, token)
    conn.status, conn.last_error = "active", None
    conn.connected_by, conn.connected_at = record.user_id, utc_now()
    conn.disconnected_by = conn.disconnected_at = None
    from app.services.platform_service import record_audit
    record_audit(record.user_id, "payments.mercadopago_connected", tenant_id=record.tenant_id,
                 target_type="payment_connection", target_id=conn.provider_user_id,
                 details={"live_mode": bool(conn.live_mode)})
    db.session.commit()
    return record.tenant_id


def _store_token(conn, token):
    conn.access_token_enc = _encrypt(str(token["access_token"]))
    if token.get("refresh_token"):
        conn.refresh_token_enc = _encrypt(str(token["refresh_token"]))
    expires_in = token.get("expires_in")
    conn.token_expires_at = (utc_now() + timedelta(seconds=int(expires_in))
                             if isinstance(expires_in, int) and expires_in > 0 else None)
    if token.get("user_id") is not None:
        conn.provider_user_id = str(token["user_id"])[:40]
    conn.live_mode = bool(token.get("live_mode", False))
    conn.scope = str(token.get("scope") or "")[:255] or None


def disconnect(tenant_id, user_id):
    conn = _connection(tenant_id, lock=True)
    if conn is None or conn.status == "revoked":
        db.session.rollback()
        raise OnlinePaymentError("not_connected", 404)
    token = None
    try:
        token = _decrypt(conn.access_token_enc)
    except OnlinePaymentError:
        pass
    open_links = db.session.scalars(select(ContractPaymentLink).where(
        ContractPaymentLink.tenant_id == tenant_id, ContractPaymentLink.status == "open")).all()
    for link in open_links:
        _expire_preference(link, token)
        link.status, link.cancelled_by, link.cancelled_at = "cancelled", user_id, utc_now()
    conn.status = "revoked"
    conn.access_token_enc = conn.refresh_token_enc = None
    conn.token_expires_at = None
    conn.disconnected_by, conn.disconnected_at = user_id, utc_now()
    from app.services.platform_service import record_audit
    record_audit(user_id, "payments.mercadopago_disconnected", tenant_id=tenant_id,
                 target_type="payment_connection", target_id=conn.provider_user_id,
                 details={"cancelled_links": len(open_links)})
    db.session.commit()
    return connection_status(tenant_id)


def _access_token(conn):
    """Token vigente de la empresa; lo renueva si caduca pronto."""
    if conn is None or conn.status == "revoked" or not conn.access_token_enc:
        raise OnlinePaymentError("not_connected", 409)
    if (conn.token_expires_at and conn.token_expires_at - REFRESH_MARGIN < utc_now()
            and conn.refresh_token_enc and is_configured()):
        try:
            token = call("POST", "/oauth/token", {
                "client_id": _cfg("MP_CONNECT_CLIENT_ID"),
                "client_secret": _cfg("MP_CONNECT_CLIENT_SECRET"),
                "grant_type": "refresh_token",
                "refresh_token": _decrypt(conn.refresh_token_enc),
            })
            if isinstance(token, dict) and token.get("access_token"):
                _store_token(conn, token)
                conn.status, conn.last_error = "active", None
        except MPError as exc:
            if exc.status_code in (400, 401, 403):
                conn.status, conn.last_error = "error", "refresh_rejected"
            logger.warning("No se pudo renovar el token de Mercado Pago de la empresa %s", conn.tenant_id)
    return _decrypt(conn.access_token_enc)


def _provider_call(conn, method, path, payload=None, idempotency_key=None):
    token = _access_token(conn)
    try:
        return call(method, path, payload, token=token, idempotency_key=idempotency_key)
    except MPError as exc:
        if exc.status_code in (401, 403):
            conn.status, conn.last_error = "error", "auth_error"
            db.session.commit()
            raise OnlinePaymentError("payment_connection_invalid", 409)
        if exc.status_code == 404:
            raise OnlinePaymentError("payment_not_found_at_provider", 404)
        if exc.status_code and 400 <= exc.status_code < 500 and exc.status_code != 429:
            raise OnlinePaymentError("payment_provider_rejected", 502)
        raise OnlinePaymentError("payment_provider_unavailable", 503)


# ---------------------------------------------------------------------------
# Enlaces de pago
# ---------------------------------------------------------------------------

def serialize_link(link):
    return {
        "id": link.id,
        "contract_id": link.contract_id,
        "payment_type": link.payment_type,
        "amount": str(link.amount),
        "currency": link.currency,
        "description": link.description,
        "status": link.status,
        "checkout_url": link.checkout_url if link.status == "open" else None,
        "live_mode": bool(link.live_mode),
        "provider_payment_id": link.provider_payment_id,
        "provider_status": link.provider_status,
        "contract_payment_id": link.contract_payment_id,
        "expires_at": link.expires_at.isoformat() if link.expires_at else None,
        "paid_at": link.paid_at.isoformat() if link.paid_at else None,
        "created_by": link.created_by,
        "created_at": link.created_at.isoformat() if link.created_at else None,
        "cancelled_at": link.cancelled_at.isoformat() if link.cancelled_at else None,
        "last_checked_at": link.last_checked_at.isoformat() if link.last_checked_at else None,
    }


def _contract(tenant_id, contract_id, lock=False):
    query = select(Contract).where(Contract.tenant_id == tenant_id, Contract.id == contract_id)
    contract = db.session.scalar(query.with_for_update() if lock else query)
    if contract is None:
        raise OnlinePaymentError("contract_not_found", 404)
    return contract


def _expire_open_links(links):
    now = utc_now()
    changed = False
    for link in links:
        if link.status == "open" and link.expires_at < now:
            link.status = "expired"
            changed = True
    if changed:
        db.session.commit()


def list_links(tenant_id, contract_id):
    _contract(tenant_id, contract_id)
    links = db.session.scalars(select(ContractPaymentLink).where(
        ContractPaymentLink.tenant_id == tenant_id, ContractPaymentLink.contract_id == contract_id
    ).order_by(ContractPaymentLink.created_at.desc(), ContractPaymentLink.id.desc())).all()
    _expire_open_links(links)
    return links


def _get_link(tenant_id, contract_id, link_id, lock=False):
    query = select(ContractPaymentLink).where(ContractPaymentLink.tenant_id == tenant_id,
                                              ContractPaymentLink.contract_id == contract_id,
                                              ContractPaymentLink.id == link_id)
    link = db.session.scalar(query.with_for_update() if lock else query)
    if link is None:
        raise OnlinePaymentError("payment_link_not_found", 404)
    return link


def _iso(dt):
    return dt.replace(tzinfo=timezone.utc).isoformat(timespec="milliseconds")


def create_link(tenant_id, contract_id, user_id, body):
    _require_available()
    if not isinstance(body, dict) or not set(body) <= {"amount", "payment_type", "description", "expires_in_days"}:
        raise OnlinePaymentError("invalid_fields", 422)
    try:
        amount = parse_amount(body.get("amount"))
    except PaymentError:
        raise OnlinePaymentError("invalid_amount", 422)
    payment_type = body.get("payment_type", "installment")
    if payment_type not in ("advance", "installment"):
        raise OnlinePaymentError("invalid_payment_type", 422)
    description = body.get("description")
    if description is not None and (not isinstance(description, str) or not description.strip()
                                    or len(description) > 200):
        raise OnlinePaymentError("invalid_description", 422)
    days = body.get("expires_in_days", 7)
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 30:
        raise OnlinePaymentError("invalid_expiration", 422)

    conn = _connection(tenant_id)
    if conn is None or conn.status != "active":
        raise OnlinePaymentError("not_connected", 409)
    contract = _contract(tenant_id, contract_id, lock=True)
    if contract.status != "active":
        db.session.rollback()
        raise OnlinePaymentError("contract_not_active", 409)
    if contract.currency not in ("MXN", "USD"):
        db.session.rollback()
        raise OnlinePaymentError("unsupported_currency", 422)
    balance = Decimal(str(contract.total)).quantize(CENT) - confirmed_total(tenant_id, contract_id)
    if amount > balance:
        db.session.rollback()
        raise OnlinePaymentError("payment_exceeds_balance", 409)

    label = "Anticipo" if payment_type == "advance" else "Abono"
    description = (description or f"{label} del contrato {contract.contract_number}").strip()[:200]
    now = utc_now()
    link = ContractPaymentLink(
        tenant_id=tenant_id, contract_id=contract_id, public_id=secrets.token_hex(16),
        external_reference="eac-" + secrets.token_hex(20), payment_type=payment_type, amount=amount,
        currency=contract.currency, description=description, live_mode=bool(conn.live_mode), status="open",
        expires_at=now + timedelta(days=days), created_by=user_id)
    db.session.add(link)
    db.session.flush()

    result_url = f"{(current_app.config.get('FRONTEND_PUBLIC_URL') or '').rstrip('/')}/pago/resultado"
    preference = {
        "items": [{
            "id": f"contract-{contract.id}",
            "title": description,
            "quantity": 1,
            "unit_price": float(amount),
            "currency_id": contract.currency,
        }],
        "external_reference": link.external_reference,
        "notification_url": f"{_cfg('MP_CONNECT_WEBHOOK_BASE_URL').rstrip('/')}/{link.public_id}",
        "expires": True,
        "expiration_date_from": _iso(now - timedelta(minutes=1)),
        "expiration_date_to": _iso(link.expires_at),
    }
    if result_url.startswith("https://"):
        preference["back_urls"] = {"success": result_url, "pending": result_url, "failure": result_url}
        preference["auto_return"] = "approved"
    try:
        result = _provider_call(conn, "POST", "/checkout/preferences", preference,
                                idempotency_key=link.external_reference)
    except OnlinePaymentError:
        db.session.rollback()
        raise
    if not isinstance(result, dict):
        result = {}
    url = result.get("init_point") if conn.live_mode else (result.get("sandbox_init_point")
                                                            or result.get("init_point"))
    if not result.get("id") or not isinstance(url, str) or not url.startswith("https://"):
        db.session.rollback()
        raise OnlinePaymentError("payment_provider_rejected", 502)
    link.preference_id, link.checkout_url = str(result["id"])[:120], url[:500]
    from app.services.platform_service import record_audit
    record_audit(user_id, "contract.payment_link_created", tenant_id=tenant_id, target_type="contract",
                 target_id=contract_id, details={"link_id": link.id, "amount": str(amount),
                                                 "currency": link.currency})
    db.session.commit()
    return link


def _expire_preference(link, token):
    if not link.preference_id or not token:
        return
    try:
        call("PUT", f"/checkout/preferences/{link.preference_id}",
             {"expires": True, "expiration_date_to": _iso(utc_now())}, token=token)
    except MPError:
        logger.warning("No se pudo expirar la preferencia del enlace %s", link.id)


def cancel_link(tenant_id, contract_id, link_id, user_id):
    link = _get_link(tenant_id, contract_id, link_id, lock=True)
    if link.status != "open":
        db.session.rollback()
        raise OnlinePaymentError("payment_link_not_open", 409)
    conn = _connection(tenant_id)
    token = None
    try:
        token = _access_token(conn)
    except OnlinePaymentError:
        pass
    _expire_preference(link, token)
    link.status, link.cancelled_by, link.cancelled_at = "cancelled", user_id, utc_now()
    from app.services.platform_service import record_audit
    record_audit(user_id, "contract.payment_link_cancelled", tenant_id=tenant_id, target_type="contract",
                 target_id=contract_id, details={"link_id": link.id})
    db.session.commit()
    return link


def sync_link(tenant_id, contract_id, link_id):
    """Busca en Mercado Pago los pagos del enlace (por si una notificación no llegó)."""
    link = _get_link(tenant_id, contract_id, link_id)
    conn = _connection(tenant_id)
    found = _provider_call(conn, "GET", "/v1/payments/search?" + urlencode({
        "external_reference": link.external_reference, "sort": "date_created", "criteria": "asc"}))
    results = found.get("results") if isinstance(found, dict) else None
    for payment in (results if isinstance(results, list) else []):
        if isinstance(payment, dict):
            _apply_payment(link.id, payment)
    link = _get_link(tenant_id, contract_id, link_id)
    link.last_checked_at = utc_now()
    db.session.commit()
    return link


# ---------------------------------------------------------------------------
# Notificaciones y conciliación
# ---------------------------------------------------------------------------

def process_notification(public_id, payment_id, signature, request_id):
    """Procesa una notificación de pago. Devuelve ``"processed"``, ``"ignored"`` o lanza error."""
    link = db.session.scalar(select(ContractPaymentLink).where(ContractPaymentLink.public_id == public_id))
    if link is None:
        raise OnlinePaymentError("payment_link_not_found", 404)
    secret = _cfg("MP_CONNECT_WEBHOOK_SECRET")
    if secret and signature and not signature_valid(signature, request_id, payment_id, secret=secret):
        raise OnlinePaymentError("invalid_signature", 401)
    conn = _connection(link.tenant_id)
    payment = _provider_call(conn, "GET", f"/v1/payments/{payment_id}")
    if not isinstance(payment, dict):
        raise OnlinePaymentError("payment_provider_rejected", 502)
    applied = _apply_payment(link.id, payment)
    db.session.commit()
    return "processed" if applied else "ignored"


def _parse_dt(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed


def _apply_payment(link_id, payment):
    """Aplica el estado de un pago de Mercado Pago a su enlace. No hace commit."""
    link = db.session.scalar(select(ContractPaymentLink).where(
        ContractPaymentLink.id == link_id).with_for_update())
    if link is None or payment.get("external_reference") != link.external_reference:
        return False
    provider_id = str(payment.get("id") or "")[:40]
    status = str(payment.get("status") or "")[:30]
    if not provider_id or not status:
        return False
    if link.provider_status in ("approved",) + REVERSED and link.provider_payment_id != provider_id:
        # El enlace ya tiene un pago aprobado; otros intentos (p. ej. rechazados) no lo reemplazan.
        return True
    link.provider_payment_id, link.provider_status, link.last_checked_at = provider_id, status, utc_now()

    if status == "approved":
        _record_approved(link, payment, provider_id)
    elif status in REVERSED:
        _record_reversal(link, provider_id, status)
    return True


def _record_approved(link, payment, provider_id):
    reference = f"MP-{provider_id}"
    contract = db.session.scalar(select(Contract).where(
        Contract.tenant_id == link.tenant_id, Contract.id == link.contract_id).with_for_update())
    existing = db.session.scalar(select(ContractPayment).where(
        ContractPayment.tenant_id == link.tenant_id, ContractPayment.contract_id == link.contract_id,
        ContractPayment.reference == reference))
    if existing is not None:
        link.contract_payment_id, link.status = existing.id, "paid"
        return
    try:
        amount = Decimal(str(payment.get("transaction_amount"))).quantize(CENT)
    except (InvalidOperation, ValueError):
        amount = Decimal("0")
    currency = str(payment.get("currency_id") or "")[:3]
    paid_at = _parse_dt(payment.get("date_approved")) or utc_now()

    problems = []
    if amount <= 0:
        problems.append("monto inválido")
        amount = link.amount
    if amount != link.amount or currency != link.currency:
        problems.append(f"Mercado Pago informó {amount} {currency}; el enlace era por {link.amount} {link.currency}")
    if contract is None or contract.status != "active":
        problems.append("el contrato no está activo")
    else:
        paid = confirmed_total(link.tenant_id, link.contract_id)
        if paid + amount > Decimal(str(contract.total)):
            problems.append("excede el saldo pendiente")

    confirmed = not problems
    note = "Pago en línea con Mercado Pago."
    if problems:
        note += " Requiere revisión: " + "; ".join(problems) + "."
    cp = ContractPayment(
        tenant_id=link.tenant_id, contract_id=link.contract_id, payment_type=link.payment_type,
        amount=amount, currency=currency if len(currency) == 3 else link.currency,
        payment_method="mercadopago", reference=reference, status="confirmed" if confirmed else "pending",
        notes=note, paid_at=paid_at, created_by=link.created_by,
        confirmed_at=utc_now() if confirmed else None)
    db.session.add(cp)
    db.session.flush()
    db.session.add(ContractPaymentAudit(tenant_id=link.tenant_id, payment_id=cp.id, action="created",
                                        previous_status=None, new_status="pending", changed_by=link.created_by,
                                        notes="Registrado por notificación de Mercado Pago."))
    if confirmed:
        db.session.add(ContractPaymentAudit(tenant_id=link.tenant_id, payment_id=cp.id, action="confirmed",
                                            previous_status="pending", new_status="confirmed",
                                            changed_by=link.created_by,
                                            notes="Confirmado automáticamente: pago aprobado en Mercado Pago."))
    link.contract_payment_id, link.status, link.paid_at = cp.id, "paid", paid_at
    _notify(link, "payment_online_received" if confirmed else "payment_online_review",
            "Pago en línea recibido" if confirmed else "Pago en línea por revisar",
            f"{amount} {cp.currency} — {link.description}", f"mp-paid-{provider_id}")


def _record_reversal(link, provider_id, status):
    if link.contract_payment_id is None:
        return
    cp = db.session.scalar(select(ContractPayment).where(
        ContractPayment.tenant_id == link.tenant_id, ContractPayment.id == link.contract_payment_id
    ).with_for_update())
    if cp is None or cp.reference != f"MP-{provider_id}" or cp.status in ("refunded", "cancelled"):
        return
    previous = cp.status
    cp.status = "refunded"
    label = "Contracargo" if status == "charged_back" else "Reembolso"
    db.session.add(ContractPaymentAudit(tenant_id=link.tenant_id, payment_id=cp.id, action="refunded",
                                        previous_status=previous, new_status="refunded",
                                        changed_by=link.created_by,
                                        notes=f"{label} informado por Mercado Pago."))
    _notify(link, "payment_online_reversed", f"{label} de un pago en línea",
            f"{cp.amount} {cp.currency} — {link.description}", f"mp-{status}-{provider_id}")


def _notify(link, kind, title, body, dedupe_key):
    from app.services.website_service import notify
    try:
        with db.session.begin_nested():
            notify(link.tenant_id, kind, title, body, f"/contracts/{link.contract_id}", dedupe_key,
                   permission="contracts.update")
    except Exception:  # la notificación nunca debe impedir registrar el pago
        logger.warning("No se pudo crear la notificación del enlace %s", link.id)


def balance_summary(tenant_id, contract_id):
    """Saldo y suma de enlaces abiertos (para la interfaz)."""
    contract = _contract(tenant_id, contract_id)
    paid = confirmed_total(tenant_id, contract_id)
    open_total = db.session.scalar(select(func.coalesce(func.sum(ContractPaymentLink.amount), 0)).where(
        ContractPaymentLink.tenant_id == tenant_id, ContractPaymentLink.contract_id == contract_id,
        ContractPaymentLink.status == "open", ContractPaymentLink.expires_at >= utc_now()))
    total = Decimal(str(contract.total)).quantize(CENT)
    return {"currency": contract.currency, "total": str(total), "paid": str(paid),
            "balance": str(total - paid), "open_links_total": str(Decimal(str(open_total)).quantize(CENT))}
