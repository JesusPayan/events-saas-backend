"""CFDI-01 (base, AGENDA-BILLING-01): datos fiscales de las empresas y facturas de los cobros de EasiAcc.

Flujo:
1. Un pago de suscripción verificado con Mercado Pago (``mercadopago_service``) encola su factura con
   ``queue_for_payment`` **solo si la bandera ``billing.cfdi`` está encendida**. Sin datos fiscales de la empresa la
   factura queda en ``needs_fiscal_data`` (la política para empresas sin RFC está pendiente: no se emite factura global).
2. ``process_due`` (cron ``flask billing cfdi-run``) timbra las pendientes con el PAC configurado. Sin bandera, sin PAC
   o sin datos del emisor no hace nada.
3. Un reembolso o contracargo posterior: si la factura no se ha timbrado se cancela en EasiAcc; si ya se timbró se marca
   para revisión (``review_reason``). Nunca se cancela ante el SAT automáticamente ni se emiten notas de crédito
   (pendiente de definir con el contador).

Nada de esto toca cobros ni suscripciones. La auditoría nunca guarda valores fiscales, solo qué campos cambiaron.
"""
from datetime import timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import current_app
from sqlalchemy import func, or_, select

from app.extensions import db
from app.models.cfdi import BillingInvoice, TenantFiscalProfile, utc_now
from app.services.billing import cfdi_provider, sat_catalogs

FLAG = "billing.cfdi"
MAX_ATTEMPTS = 5
RETRY_BASE_MINUTES = 15
PROFILE_FIELDS = ("rfc", "legal_name", "tax_regime", "postal_code", "cfdi_use", "email")
ISSUER_KEYS = ("CFDI_ISSUER_RFC", "CFDI_ISSUER_NAME", "CFDI_ISSUER_REGIME", "CFDI_ISSUER_POSTAL_CODE",
               "CFDI_PRODUCT_KEY", "CFDI_UNIT_KEY", "CFDI_PRICES_INCLUDE_TAX", "CFDI_TAX_RATE", "CFDI_PAYMENT_FORM")
CENT = Decimal("0.01")


class CfdiError(Exception):
    def __init__(self, code, status=422, field=None):
        super().__init__(code)
        self.code, self.status, self.field = code, status, field


def _iso(value):
    return value.isoformat() if value else None


def enabled():
    from app.services.capability_service import flag_enabled
    return bool(flag_enabled(FLAG))


# ----------------------------------------------------------------------------------------------------------------
# Datos fiscales de la empresa (receptor)
# ----------------------------------------------------------------------------------------------------------------
def _clean_text(value, field, max_len, *, required=True):
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise CfdiError("required", field=field)
        return None
    if not isinstance(value, str):
        raise CfdiError("invalid_value", field=field)
    value = " ".join(value.split())
    if len(value) > max_len or "<" in value or ">" in value:
        raise CfdiError("invalid_value", field=field)
    return value


def validate_profile(body):
    if not isinstance(body, dict):
        raise CfdiError("invalid_json", 400)
    unknown = set(body) - set(PROFILE_FIELDS)
    if unknown:
        raise CfdiError("invalid_fields", field=sorted(unknown)[0])
    rfc = (_clean_text(body.get("rfc"), "rfc", 13) or "").upper().replace(" ", "")
    if not sat_catalogs.RFC_RE.match(rfc):
        raise CfdiError("invalid_rfc", field="rfc")
    if rfc in sat_catalogs.GENERIC_RFCS:
        # RFC genérico = público en general / extranjero: la política aún no se define (factura global pendiente).
        raise CfdiError("generic_rfc_not_supported", field="rfc")
    # Razón social tal como aparece en la constancia de situación fiscal (sin régimen societario).
    legal_name = _clean_text(body.get("legal_name"), "legal_name", 254)
    regime = _clean_text(body.get("tax_regime"), "tax_regime", 3)
    if regime not in sat_catalogs.TAX_REGIMES:
        raise CfdiError("invalid_tax_regime", field="tax_regime")
    if not sat_catalogs.regime_allowed(regime, rfc):
        raise CfdiError("tax_regime_not_allowed_for_rfc", field="tax_regime")
    postal_code = _clean_text(body.get("postal_code"), "postal_code", 5)
    if not sat_catalogs.POSTAL_CODE_RE.match(postal_code):
        raise CfdiError("invalid_postal_code", field="postal_code")
    use = (_clean_text(body.get("cfdi_use"), "cfdi_use", 4) or "").upper()
    if use not in sat_catalogs.CFDI_USES:
        raise CfdiError("invalid_cfdi_use", field="cfdi_use")
    if not sat_catalogs.use_allowed(use, regime):
        raise CfdiError("cfdi_use_not_allowed_for_regime", field="cfdi_use")
    email = _clean_text(body.get("email"), "email", 254, required=False)
    if email is not None:
        email = email.lower()
        if " " in email or email.count("@") != 1 or "." not in email.split("@")[1]:
            raise CfdiError("invalid_email", field="email")
    return {"rfc": rfc, "legal_name": legal_name, "tax_regime": regime, "postal_code": postal_code,
            "cfdi_use": use, "email": email}


def serialize_profile(profile):
    if profile is None:
        return None
    return {"rfc": profile.rfc, "legal_name": profile.legal_name, "tax_regime": profile.tax_regime,
            "postal_code": profile.postal_code, "cfdi_use": profile.cfdi_use, "email": profile.email,
            "person_type": sat_catalogs.person_type(profile.rfc), "updated_at": _iso(profile.updated_at)}


def get_profile(tenant_id):
    return db.session.get(TenantFiscalProfile, tenant_id)


def save_profile(tenant_id, body, actor_id):
    from app.services.platform_service import record_audit
    data = validate_profile(body)
    try:
        profile = db.session.scalar(select(TenantFiscalProfile).where(
            TenantFiscalProfile.tenant_id == tenant_id).with_for_update())
        created = profile is None
        if created:
            profile = TenantFiscalProfile(tenant_id=tenant_id, **data)
            db.session.add(profile)
            changed = sorted(k for k, v in data.items() if v is not None)
        else:
            changed = sorted(k for k, v in data.items() if getattr(profile, k) != v)
            for key, value in data.items():
                setattr(profile, key, value)
        profile.updated_by = actor_id
        released = 0
        if changed:
            # Facturas que esperaban datos fiscales: vuelven a la cola (se timbran con los datos vigentes al timbrar).
            waiting = db.session.scalars(select(BillingInvoice).where(
                BillingInvoice.tenant_id == tenant_id, BillingInvoice.status == "needs_fiscal_data")
                .with_for_update()).all()
            for invoice in waiting:
                invoice.status, invoice.status_reason, invoice.next_attempt_at = "pending", None, None
            released = len(waiting)
            record_audit(actor_id, "billing.fiscal_profile_created" if created else "billing.fiscal_profile_updated",
                         tenant_id=tenant_id, target_type="tenant_fiscal_profile", target_id=tenant_id,
                         details={"fields": changed, "invoices_released": released})
        db.session.commit()
        return profile, changed
    except Exception:
        db.session.rollback()
        raise


# ----------------------------------------------------------------------------------------------------------------
# Emisor (EasiAcc) — lo define el contador; sin valores por defecto
# ----------------------------------------------------------------------------------------------------------------
def issuer_config():
    """Devuelve ``(config, faltantes)``. Con faltantes no se timbra."""
    cfg = current_app.config
    values = {key: (cfg.get(key) or "").strip() for key in ISSUER_KEYS}
    missing = [k for k, v in values.items() if not v]
    if not missing:
        if values["CFDI_PRICES_INCLUDE_TAX"].lower() not in ("true", "false", "1", "0"):
            missing.append("CFDI_PRICES_INCLUDE_TAX")
        try:
            rate = Decimal(values["CFDI_TAX_RATE"])
            if not rate.is_finite() or rate < 0 or rate >= 1:
                raise InvalidOperation
        except InvalidOperation:
            missing.append("CFDI_TAX_RATE")
    return values, missing


def status():
    """Estado de la configuración (para el panel de plataforma; sin valores del emisor)."""
    _, missing = issuer_config()
    return {"flag_enabled": enabled(), "provider": cfdi_provider.backend(),
            "issuer_configured": not missing, "missing_config": missing}


def _amounts(total, values):
    rate = Decimal(values["CFDI_TAX_RATE"])
    total = Decimal(total).quantize(CENT)
    if values["CFDI_PRICES_INCLUDE_TAX"].lower() in ("true", "1"):
        subtotal = (total / (1 + rate)).quantize(CENT, rounding=ROUND_HALF_UP)
        tax = total - subtotal
    else:
        subtotal = total
        tax = (total * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    return subtotal, tax, subtotal + tax, rate


def build_payload(invoice, recipient, values):
    subtotal, tax, total, rate = _amounts(invoice.amount, values)
    return {
        "tipo": "I", "moneda": invoice.currency, "forma_pago": values["CFDI_PAYMENT_FORM"], "metodo_pago": "PUE",
        "lugar_expedicion": values["CFDI_ISSUER_POSTAL_CODE"],
        "emisor": {"rfc": values["CFDI_ISSUER_RFC"], "nombre": values["CFDI_ISSUER_NAME"],
                   "regimen": values["CFDI_ISSUER_REGIME"]},
        "receptor": {"rfc": recipient["rfc"], "nombre": recipient["legal_name"], "regimen": recipient["tax_regime"],
                     "cp": recipient["postal_code"], "uso": recipient["cfdi_use"]},
        "conceptos": [{"clave_prod_serv": values["CFDI_PRODUCT_KEY"], "clave_unidad": values["CFDI_UNIT_KEY"],
                       "cantidad": 1, "descripcion": invoice.description, "valor_unitario": str(subtotal),
                       "importe": str(subtotal), "objeto_imp": "02",
                       "traslados": [{"impuesto": "002", "tipo_factor": "Tasa", "tasa": str(rate),
                                      "base": str(subtotal), "importe": str(tax)}]}],
        "subtotal": str(subtotal), "total": str(total), "referencia": f"easiacc-invoice-{invoice.id}",
    }


# ----------------------------------------------------------------------------------------------------------------
# Cola de facturas
# ----------------------------------------------------------------------------------------------------------------
def queue_for_payment(mp_payment, *, tenant_id, product_code, description):
    """Encola la factura de un pago verificado. Se llama dentro de la transacción del pago: usa un ``SAVEPOINT`` y
    nunca rompe el registro del pago. Devuelve la factura o ``None``."""
    if not enabled():
        return None
    # El pago se escribe en la transacción externa ANTES del SAVEPOINT: si la factura falla y se revierte el
    # SAVEPOINT, el pago y la suscripción no se pierden. Un error aquí es del pago y se propaga como antes.
    db.session.flush()
    try:
        with db.session.begin_nested():
            existing = db.session.scalar(select(BillingInvoice).where(BillingInvoice.mp_payment_id == mp_payment.id))
            if existing is not None:
                return existing
            has_profile = db.session.get(TenantFiscalProfile, tenant_id) is not None
            invoice = BillingInvoice(
                tenant_id=tenant_id, mp_payment_id=mp_payment.id, product_code=product_code or "events",
                status="pending" if has_profile else "needs_fiscal_data",
                status_reason=None if has_profile else "missing_fiscal_profile",
                amount=mp_payment.amount, currency=mp_payment.currency, description=description[:200])
            db.session.add(invoice)
        return invoice
    except Exception:  # pragma: no cover - el pago nunca se pierde por la factura
        current_app.logger.exception("cfdi_queue_failed payment=%s", getattr(mp_payment, "id", None))
        return None


def on_payment_reversed(mp_payment):
    """Reembolso o contracargo de un pago con factura. Sin cancelar ante el SAT (pendiente con el contador)."""
    try:
        with db.session.begin_nested():
            invoice = db.session.scalar(select(BillingInvoice).where(BillingInvoice.mp_payment_id == mp_payment.id))
            if invoice is None:
                return None
            if invoice.status in ("pending", "needs_fiscal_data", "failed"):
                invoice.status, invoice.status_reason, invoice.next_attempt_at = "canceled", "payment_reversed", None
                invoice.canceled_at = utc_now()
            elif invoice.status in ("stamped", "stamping"):
                invoice.review_reason = "payment_reversed"
        return invoice
    except Exception:  # pragma: no cover - el reverso del pago nunca se pierde por la factura
        current_app.logger.exception("cfdi_reversal_failed payment=%s", getattr(mp_payment, "id", None))
        return None


def _recipient_snapshot(profile):
    return {k: getattr(profile, k) for k in ("rfc", "legal_name", "tax_regime", "postal_code", "cfdi_use", "email")}


def process_due(*, limit=50, now=None):
    """Timbra las facturas pendientes. Devuelve un resumen; no hace nada si falta bandera, PAC o datos del emisor."""
    summary = {"processed": 0, "stamped": 0, "failed": 0, "retry": 0, "needs_fiscal_data": 0, "skipped": None}
    if not enabled():
        summary["skipped"] = "flag_disabled"
        return summary
    if not cfdi_provider.available():
        summary["skipped"] = "provider_disabled"
        return summary
    values, missing = issuer_config()
    if missing:
        summary["skipped"] = "issuer_not_configured"
        return summary
    now = now or utc_now()
    ids = db.session.scalars(select(BillingInvoice.id).where(
        BillingInvoice.status.in_(("pending", "failed")),
        BillingInvoice.attempts < MAX_ATTEMPTS,
        or_(BillingInvoice.next_attempt_at.is_(None), BillingInvoice.next_attempt_at <= now),
        # Un ``failed`` sin próxima fecha es definitivo (solo se reintenta a mano).
        or_(BillingInvoice.status == "pending", BillingInvoice.next_attempt_at.is_not(None)),
    ).order_by(BillingInvoice.id).limit(limit)).all()
    db.session.rollback()
    for invoice_id in ids:
        outcome = _stamp_one(invoice_id, values, now)
        if outcome:
            summary["processed"] += 1
            summary[outcome] += 1
    return summary


def _stamp_one(invoice_id, values, now):
    # 1) Reservar la factura (``stamping``) y fijar los datos del receptor; la llamada al PAC va fuera del bloqueo.
    invoice = db.session.scalar(select(BillingInvoice).where(BillingInvoice.id == invoice_id).with_for_update())
    if invoice is None or invoice.status not in ("pending", "failed"):
        db.session.rollback()
        return None
    profile = db.session.get(TenantFiscalProfile, invoice.tenant_id)
    if profile is None:
        invoice.status, invoice.status_reason, invoice.next_attempt_at = (
            "needs_fiscal_data", "missing_fiscal_profile", None)
        db.session.commit()
        return "needs_fiscal_data"
    invoice.recipient = _recipient_snapshot(profile)
    invoice.status, invoice.attempts = "stamping", invoice.attempts + 1
    invoice.provider = cfdi_provider.backend()
    payload = build_payload(invoice, invoice.recipient, values)
    db.session.commit()
    # 2) Timbrar.
    try:
        result = cfdi_provider.stamp(payload)
        error = None
    except cfdi_provider.CfdiProviderError as exc:
        result, error = None, exc
    except Exception as exc:  # error inesperado del adaptador: reintentable
        current_app.logger.exception("cfdi_stamp_error invoice=%s", invoice_id)
        result, error = None, cfdi_provider.CfdiProviderError(type(exc).__name__)
    # 3) Guardar el resultado.
    invoice = db.session.scalar(select(BillingInvoice).where(BillingInvoice.id == invoice_id).with_for_update())
    if result is not None:
        invoice.status, invoice.status_reason, invoice.last_error = "stamped", None, None
        invoice.uuid = result["uuid"]
        invoice.provider_invoice_id = result.get("provider_invoice_id")
        invoice.test_mode = bool(result.get("test_mode"))
        invoice.stamped_at, invoice.next_attempt_at = utc_now(), None
        outcome = "stamped"
    else:
        invoice.status, invoice.last_error = "failed", str(error)[:300]
        if error.retryable and invoice.attempts < MAX_ATTEMPTS:
            invoice.status_reason = "retry_scheduled"
            invoice.next_attempt_at = now + timedelta(minutes=RETRY_BASE_MINUTES * 2 ** (invoice.attempts - 1))
            outcome = "retry"
        else:
            invoice.status_reason = "max_attempts" if error.retryable else "rejected"
            invoice.next_attempt_at = None
            outcome = "failed"
    db.session.commit()
    return outcome


def retry(invoice_id, actor_id):
    """Reintento manual (plataforma) de una factura fallida."""
    from app.services.platform_service import record_audit
    try:
        invoice = db.session.scalar(select(BillingInvoice).where(BillingInvoice.id == invoice_id).with_for_update())
        if invoice is None:
            raise CfdiError("invoice_not_found", 404)
        if invoice.status != "failed":
            raise CfdiError("invoice_not_retryable", 409)
        invoice.status, invoice.status_reason, invoice.attempts, invoice.next_attempt_at = "pending", None, 0, None
        record_audit(actor_id, "billing.invoice_retry", tenant_id=invoice.tenant_id, target_type="billing_invoice",
                     target_id=invoice.id)
        db.session.commit()
        return invoice
    except Exception:
        db.session.rollback()
        raise


def serialize_invoice(invoice, *, admin=False):
    data = {"id": invoice.id, "product_code": invoice.product_code, "status": invoice.status,
            "status_reason": invoice.status_reason, "amount": str(invoice.amount), "currency": invoice.currency,
            "description": invoice.description, "uuid": invoice.uuid, "test_mode": bool(invoice.test_mode),
            "review_reason": invoice.review_reason, "stamped_at": _iso(invoice.stamped_at),
            "canceled_at": _iso(invoice.canceled_at), "created_at": _iso(invoice.created_at)}
    if admin:
        data.update({"tenant_id": invoice.tenant_id, "mp_payment_id": invoice.mp_payment_id,
                     "provider": invoice.provider, "provider_invoice_id": invoice.provider_invoice_id,
                     "attempts": invoice.attempts, "last_error": invoice.last_error,
                     "next_attempt_at": _iso(invoice.next_attempt_at),
                     "recipient_rfc": (invoice.recipient or {}).get("rfc")})
    return data


def list_invoices(*, tenant_id=None, status=None, page=1, page_size=25):
    query = select(BillingInvoice)
    if tenant_id is not None:
        query = query.where(BillingInvoice.tenant_id == tenant_id)
    if status:
        if status == "review":
            query = query.where(BillingInvoice.review_reason.is_not(None))
        elif status in ("pending", "needs_fiscal_data", "stamping", "stamped", "failed", "canceled"):
            query = query.where(BillingInvoice.status == status)
        else:
            raise CfdiError("invalid_status")
    total = db.session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.session.scalars(query.order_by(BillingInvoice.id.desc())
                              .offset((page - 1) * page_size).limit(page_size)).all()
    return total, rows
