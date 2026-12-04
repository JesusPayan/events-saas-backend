"""AGENDA-CORE-01: EasiAcc Suite — catálogo de apps, acceso por app y terminología configurable.

El acceso a una app se decide **siempre en el servidor**:
- ``events``: abierta para cualquier organización activa (comportamiento previo; sus límites siguen en
  ``billing_plan_entitlements`` y MOD-01).
- Apps en vista previa (``agenda``): bandera de plataforma encendida **y** derecho ``<app>.access`` concedido por una
  suscripción vigente del producto. Sin suscripción no hay acceso (no existe nivel gratuito de Agenda).
- Apps «próximamente»: nunca accesibles ni contratables.
"""
import re
from functools import wraps

from flask import g, jsonify
from sqlalchemy import select

from app.extensions import db
from app.models.suite import TenantTerminology
from app.suite_registry import (
    APPS_BY_CODE, AVAILABLE, COMING_SOON, PREVIEW, SUITE_APPS, TERM_MAX_LENGTH, TERMINOLOGY, TERMINOLOGY_PRESETS,
)

# Letras (incluidos acentos y ñ), espacios, guion y punto. Sin HTML ni símbolos de plantilla.
_TERM_RE = re.compile(r"^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ][A-Za-zÁÉÍÓÚÜÑáéíóúüñ .\-]*$")


class SuiteError(Exception):
    def __init__(self, code, status=400, **extra):
        super().__init__(code)
        self.code, self.status, self.extra = code, status, extra


def _flag_enabled(code):
    from app.services.capability_service import flag_enabled
    return flag_enabled(code)


def _subscription_state(tenant_id, product):
    from app.services.billing.subscription_service import get_tenant_subscription
    state = get_tenant_subscription(tenant_id, product)
    sub = state["subscription"]
    if sub is None:
        return None
    return {key: sub[key] for key in ("plan_code", "plan_name", "status", "current_period_end", "trial_ends_at")}


def visible(app):
    """Una app en vista previa solo se muestra si su bandera está encendida."""
    return app.status != PREVIEW or (app.feature_flag is not None and _flag_enabled(app.feature_flag))


def app_access(tenant_id, app_code):
    """Devuelve ``(allowed, reason)``. Fail-closed ante cualquier app desconocida o no lanzada."""
    app = APPS_BY_CODE.get(app_code)
    if app is None:
        return False, "app_not_found"
    if app.status == COMING_SOON:
        return False, "app_coming_soon"
    if not visible(app):
        return False, "app_unavailable"
    if app.access_feature is None:
        return True, "allowed"
    from app.services.billing.entitlements_service import entitlement
    decision = entitlement(tenant_id, app.access_feature)
    return (True, "allowed") if decision["allowed"] else (False, decision["reason"])


def list_apps(tenant_id):
    items = []
    for app in sorted(SUITE_APPS, key=lambda a: a.sort_order):
        if not visible(app):
            continue
        allowed, reason = app_access(tenant_id, app.code)
        subscription = _subscription_state(tenant_id, app.code) if app.status != COMING_SOON else None
        items.append({
            "code": app.code, "name": app.name, "description": app.description, "icon": app.icon,
            "status": app.status,
            "route": app.route if allowed else None,
            "access": {"allowed": allowed, "reason": reason},
            "subscription": subscription,
            # Solo las apps lanzadas se contratan por autoservicio; las de vista previa las habilita la plataforma.
            "purchasable": app.status == AVAILABLE,
        })
    return items


def require_app(app_code):
    """Decorador para rutas de una app de la suite. Úsalo **debajo** de ``tenant_permission``."""
    def outer(fn):
        @wraps(fn)
        def inner(*args, **kwargs):
            allowed, reason = app_access(g.tenant_id, app_code)
            if not allowed:
                return jsonify(error="app_access_denied", app=app_code, reason=reason), 403
            return fn(*args, **kwargs)
        return inner
    return outer


# ----------------------------------------------------------------------------------------------------------------
# Terminología
# ----------------------------------------------------------------------------------------------------------------

def _terms_for(app_code):
    terms = TERMINOLOGY.get(app_code)
    if terms is None:
        raise SuiteError("terminology_not_supported", 404)
    return terms


def get_terminology(tenant_id, app_code):
    defaults = _terms_for(app_code)
    rows = {r.term_key: r for r in db.session.scalars(select(TenantTerminology).where(
        TenantTerminology.tenant_id == tenant_id, TenantTerminology.app_code == app_code)).all()}
    terms = {}
    for key, (singular, plural) in defaults.items():
        row = rows.get(key)
        terms[key] = {
            "singular": row.singular if row else singular,
            "plural": row.plural if row else plural,
            "default_singular": singular, "default_plural": plural,
            "customized": row is not None,
        }
    presets = sorted(TERMINOLOGY_PRESETS.get(app_code, {}))
    return {"app": app_code, "terms": terms, "presets": presets}


def _clean_term(value, field):
    if not isinstance(value, str):
        raise SuiteError("invalid_term", 422, field=field)
    value = " ".join(value.split())
    if not 1 <= len(value) <= TERM_MAX_LENGTH or not _TERM_RE.fullmatch(value):
        raise SuiteError("invalid_term", 422, field=field)
    return value


def set_terminology(tenant_id, app_code, actor_id, payload):
    """Reemplaza los términos indicados. ``null`` restablece el valor por defecto. Lista cerrada de claves.

    Formatos aceptados: ``{"terms": {"professional": {"singular": "Barbero", "plural": "Barberos"}}}`` o
    ``{"preset": "barbershop"}`` (aplica la sugerencia del giro sobre los términos que define).
    """
    defaults = _terms_for(app_code)
    if not isinstance(payload, dict) or not payload or set(payload) - {"terms", "preset"}:
        raise SuiteError("invalid_fields", 422)
    changes = {}
    if "preset" in payload:
        preset = TERMINOLOGY_PRESETS.get(app_code, {}).get(payload["preset"]) if isinstance(payload["preset"], str) else None
        if preset is None:
            raise SuiteError("invalid_preset", 422)
        changes.update({key: {"singular": s, "plural": p} for key, (s, p) in preset.items()})
    if "terms" in payload:
        terms = payload["terms"]
        if not isinstance(terms, dict) or not terms:
            raise SuiteError("invalid_fields", 422)
        for key, value in terms.items():
            if key not in defaults:
                raise SuiteError("unknown_term", 422, field=key)
            if value is None:
                changes[key] = None
                continue
            if not isinstance(value, dict) or set(value) != {"singular", "plural"}:
                raise SuiteError("invalid_term", 422, field=key)
            changes[key] = {"singular": _clean_term(value["singular"], f"{key}.singular"),
                            "plural": _clean_term(value["plural"], f"{key}.plural")}

    from app.services.platform_service import record_audit
    rows = {r.term_key: r for r in db.session.scalars(select(TenantTerminology).where(
        TenantTerminology.tenant_id == tenant_id, TenantTerminology.app_code == app_code)
        .with_for_update()).all()}
    audit = {}
    for key, value in changes.items():
        row = rows.get(key)
        default_singular, default_plural = defaults[key]
        is_default = value is None or (value["singular"] == default_singular and value["plural"] == default_plural)
        if is_default:
            if row is not None:
                db.session.delete(row)
                audit[key] = None
            continue
        if row is None:
            db.session.add(TenantTerminology(tenant_id=tenant_id, app_code=app_code, term_key=key,
                                             singular=value["singular"], plural=value["plural"], updated_by=actor_id))
        else:
            row.singular, row.plural, row.updated_by = value["singular"], value["plural"], actor_id
        audit[key] = value
    if audit:
        record_audit(actor_id, "suite.terminology.updated", tenant_id=tenant_id, target_type="terminology",
                     target_id=app_code, details={"terms": audit})
    db.session.commit()
    return get_terminology(tenant_id, app_code)
