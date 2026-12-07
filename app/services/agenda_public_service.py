"""AGENDA-PUBLIC-01: página pública de reservas de EasiAcc Agenda y gestión de la cita por enlace privado.

Invariantes:

- La empresa se resuelve **solo por el slug** en el servidor. Todo lo público responde ``404 booking_page_not_found``
  si la página está apagada, la empresa no está activa o la empresa no tiene acceso a Agenda (bandera de plataforma
  ``suite.agenda`` + suscripción, igual que el panel). No se revela cuál de las tres causas aplica.
- La disponibilidad y la reserva usan el **mismo motor y la misma transacción** que el panel
  (``agenda_booking_service._book``), con ``online_only=True`` (servicio y profesional con reserva en línea) y las
  reglas de anticipación siempre aplicadas. Nunca se confía en precios ni horarios enviados por el visitante.
- El visitante nunca recibe datos de otros clientes: si su correo o teléfono coincide con un cliente existente, la
  cita se liga a ese cliente sin devolver ni modificar sus datos.
- El enlace privado de la cita es un token aleatorio (``secrets.token_urlsafe(32)``); en la base solo se guarda su
  SHA-256 (``agenda_appointments.public_token_hash``). Cancelar o reprogramar por enlace solo se permite en citas
  futuras y hasta el aviso previo de la política (AGENDA-PUBLIC-02: ``cancel_notice_minutes`` de la versión aceptada;
  por defecto la anticipación mínima de reservas), con un máximo de reprogramaciones en línea.
- AGENDA-PUBLIC-02: el negocio es el responsable de los datos de sus clientes; la página no se publica sin su aviso de
  privacidad y reservar exige ``accept_terms``. La cita guarda la versión exacta aceptada (``agenda_policy_versions``).
- Las funciones de escritura no hacen commit (la ruta confirma junto con la clave de idempotencia), salvo
  ``update_page``, que es una operación simple del panel.
"""
import hashlib
import re
import secrets
from datetime import timedelta
from decimal import Decimal

from flask import current_app
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.agenda_booking import (
    AgendaAppointment, AgendaAppointmentHistory, AgendaAppointmentItem, AgendaBookingPage, AgendaPolicyVersion,
)
from app.models.agenda_catalog import (
    AgendaProfessional, AgendaProfessionalBranch, AgendaProfessionalService, AgendaService, AgendaServiceBranch,
    AgendaServiceVariant,
)
from app.models.branches import Branch
from app.models.crm import Client
from app.models.tenant import Tenant
from app.services import agenda_availability_service as engine
from app.services import agenda_booking_service as booking
from app.services import agenda_payment_service as payments
from app.services import agenda_notification_service as notices
from app.services.agenda_catalog_service import CatalogError, deposit_for
from app.services.branch_service import _EMAIL_RE, _PHONE_RE, _audit, _text, zone

PAGE_FIELDS = {"slug", "enabled", "headline", "welcome_text", "auto_confirm", "show_prices",
               "privacy_url", "privacy_text", "policy_text", "cancel_notice_minutes", "max_online_reschedules",
               "online_deposits", "deposit_hold_minutes"}
POLICY_FIELDS = ("privacy_url", "privacy_text", "policy_text", "cancel_notice_minutes", "max_online_reschedules")
PRIVACY_TEXT_MAX = 10000
POLICY_TEXT_MAX = 3000
CANCEL_NOTICE_LIMITS = (0, 43200)  # hasta 30 días
RESCHEDULE_LIMITS = (0, 5)
BOOK_FIELDS = {"branch_id", "service_id", "variant_id", "professional_id", "start_at", "client", "notes",
               "form_token", "turnstile_token", "company_url", "accept_terms", "whatsapp_opt_in"}
CLIENT_FIELDS = {"first_name", "last_name", "phone", "email"}
PUBLIC_MAX_DAYS = 7
CANCELABLE = ("pending_confirmation", "pending_payment", "confirmed")
DEFAULT_CANCEL_REASON = "Cancelada por el cliente en línea"
SOURCE = "portal"
RESERVED_SLUGS = frozenset({
    "api", "admin", "app", "www", "cita", "citas", "static", "assets", "login", "registro", "register", "easiacc",
    "soporte", "support", "plataforma", "platform", "demo", "ayuda", "help", "legal", "privacidad", "terminos",
    "billing", "pago", "pagos", "status", "agenda", "reservar", "manage",
})
_SLUG_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{1,58}[a-z0-9])")


# ---------------------------------------------------------------------------------------------- utilidades

def _bool(value, field):
    if not isinstance(value, bool):
        raise CatalogError("invalid_boolean", field=field)
    return value


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def public_base_url():
    base = current_app.config.get("AGENDA_PUBLIC_BASE_URL") or \
        ((current_app.config.get("FRONTEND_PUBLIC_URL") or "").rstrip("/") + "/reservar")
    return base.rstrip("/")


def page_url(slug):
    return f"{public_base_url()}/{slug}"


def manage_url(token):
    return f"{public_base_url()}/cita#{token}"


def _default_slug(tenant):
    import unicodedata
    text = unicodedata.normalize("NFD", tenant.slug or tenant.name or "").encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:50].strip("-") or "mi-negocio"
    if len(base) < 3 or base in RESERVED_SLUGS:
        base = f"{base}-citas"[:50].strip("-")
    candidate, n = base, 2
    while db.session.scalar(select(AgendaBookingPage.tenant_id).where(AgendaBookingPage.slug == candidate)) \
            is not None:
        candidate = f"{base}-{n}"
        n += 1
    return candidate


# ---------------------------------------------------------------------------------------------- panel

def serialize_page(page, tenant):
    slug = page.slug if page else _default_slug(tenant)
    return {
        "configured": page is not None, "slug": slug, "enabled": bool(page and page.enabled),
        "headline": page.headline if page else None, "welcome_text": page.welcome_text if page else None,
        "auto_confirm": bool(page and page.auto_confirm), "show_prices": True if page is None else page.show_prices,
        "url": page_url(slug),
        "privacy_url": page.privacy_url if page else None, "privacy_text": page.privacy_text if page else None,
        "policy_text": page.policy_text if page else None,
        "cancel_notice_minutes": page.cancel_notice_minutes if page else None,
        "max_online_reschedules": page.max_online_reschedules if page else 2,
        "effective_cancel_notice_minutes": cancel_notice(page, tenant.id),
        "min_advance_minutes": engine.get_settings(tenant.id)["min_advance_minutes"],
        "has_privacy_notice": has_privacy_notice(page),
        # AGENDA-PAYMENTS-01: anticipo en línea con el Mercado Pago de la empresa (bandera de plataforma).
        "online_deposits": bool(page and page.online_deposits),
        "deposit_hold_minutes": page.deposit_hold_minutes if page else 30,
        "online_payments_available": payments.online_available(tenant.id),
        "updated_at": engine._iso(page.updated_at) if page and page.updated_at else None,
    }


# ---------------------------------------------------------------------------------------------- políticas

def has_privacy_notice(page):
    return bool(page and (page.privacy_url or page.privacy_text))


def cancel_notice(page, tenant_id):
    """Minutos antes del inicio hasta los que el cliente puede cancelar o reprogramar en línea."""
    if page is not None and page.cancel_notice_minutes is not None:
        return page.cancel_notice_minutes
    return engine.get_settings(tenant_id)["min_advance_minutes"]


def _long_text(value, field, max_len):
    """Texto largo que conserva saltos de línea (aviso de privacidad, política)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise CatalogError("invalid_field", field=field)
    lines = [" ".join(line.split()) for line in value.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if len(text) > max_len:
        raise CatalogError("field_too_long", field=field, max_length=max_len)
    return text


def _privacy_url(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str) or len(value.strip()) > 300:
        raise CatalogError("invalid_url", field="privacy_url")
    value = value.strip()
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc or any(c.isspace() for c in value):
        raise CatalogError("invalid_url", field="privacy_url")
    return value


def _int_range(value, field, limits, *, nullable=False):
    if value is None and nullable:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not limits[0] <= value <= limits[1]:
        raise CatalogError("invalid_number", field=field, min=limits[0], max=limits[1])
    return value


def policy_version(page, tenant_id):
    """Versión inmutable de lo que el cliente acepta (se crea la primera vez que se usa una combinación)."""
    content = {"privacy_url": page.privacy_url, "privacy_text": page.privacy_text, "policy_text": page.policy_text,
               "cancel_notice_minutes": cancel_notice(page, tenant_id),
               "max_online_reschedules": page.max_online_reschedules}
    import json
    digest = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    query = select(AgendaPolicyVersion).where(AgendaPolicyVersion.tenant_id == tenant_id,
                                              AgendaPolicyVersion.content_hash == digest)
    found = db.session.scalar(query)
    if found is not None:
        return found
    try:
        with db.session.begin_nested():
            version = AgendaPolicyVersion(tenant_id=tenant_id, content_hash=digest, **content)
            db.session.add(version)
        return version
    except IntegrityError:  # otra reserva la creó al mismo tiempo
        return db.session.scalar(query)


def serialize_version(version):
    return {"id": version.id, "content_hash": version.content_hash, "privacy_url": version.privacy_url,
            "privacy_text": version.privacy_text, "policy_text": version.policy_text,
            "cancel_notice_minutes": version.cancel_notice_minutes,
            "max_online_reschedules": version.max_online_reschedules, "created_at": engine._iso(version.created_at)}


def get_version(tenant_id, version_id):
    version = db.session.scalar(select(AgendaPolicyVersion).where(AgendaPolicyVersion.tenant_id == tenant_id,
                                                                  AgendaPolicyVersion.id == version_id))
    if version is None:
        raise CatalogError("policy_version_not_found", 404)
    return serialize_version(version)


def get_page(tenant_id):
    tenant = db.session.get(Tenant, tenant_id)
    return serialize_page(db.session.get(AgendaBookingPage, tenant_id), tenant)


def validate_slug(slug, tenant_id):
    if not isinstance(slug, str):
        raise CatalogError("invalid_slug", field="slug")
    slug = slug.strip().lower()
    if not _SLUG_RE.fullmatch(slug) or "--" in slug:
        raise CatalogError("invalid_slug", field="slug")
    if slug in RESERVED_SLUGS:
        raise CatalogError("slug_reserved", 409, field="slug")
    owner = db.session.scalar(select(AgendaBookingPage.tenant_id).where(AgendaBookingPage.slug == slug))
    if owner is not None and owner != tenant_id:
        raise CatalogError("slug_taken", 409, field="slug")
    return slug


def update_page(tenant_id, actor_id, payload):
    if not isinstance(payload, dict) or not payload or set(payload) - PAGE_FIELDS:
        raise CatalogError("invalid_fields")
    tenant = db.session.get(Tenant, tenant_id)
    page = db.session.get(AgendaBookingPage, tenant_id, with_for_update=True)
    before = serialize_page(page, tenant) if page else None
    values = {}
    if "slug" in payload:
        values["slug"] = validate_slug(payload["slug"], tenant_id)
    for key in ("enabled", "auto_confirm", "show_prices"):
        if key in payload:
            values[key] = _bool(payload[key], key)
    if "headline" in payload:
        values["headline"] = _text(payload["headline"], "headline", 120)
    if "welcome_text" in payload:
        values["welcome_text"] = _text(payload["welcome_text"], "welcome_text", 500)
    if "privacy_url" in payload:
        values["privacy_url"] = _privacy_url(payload["privacy_url"])
    if "privacy_text" in payload:
        values["privacy_text"] = _long_text(payload["privacy_text"], "privacy_text", PRIVACY_TEXT_MAX)
    if "policy_text" in payload:
        values["policy_text"] = _long_text(payload["policy_text"], "policy_text", POLICY_TEXT_MAX)
    if "cancel_notice_minutes" in payload:
        values["cancel_notice_minutes"] = _int_range(payload["cancel_notice_minutes"], "cancel_notice_minutes",
                                                     CANCEL_NOTICE_LIMITS, nullable=True)
    if "max_online_reschedules" in payload:
        values["max_online_reschedules"] = _int_range(payload["max_online_reschedules"], "max_online_reschedules",
                                                      RESCHEDULE_LIMITS)
    if "online_deposits" in payload:
        values["online_deposits"] = _bool(payload["online_deposits"], "online_deposits")
        if values["online_deposits"] and not payments.online_available(tenant_id):
            raise CatalogError("online_payments_unavailable", 409, field="online_deposits")
    if "deposit_hold_minutes" in payload:
        values["deposit_hold_minutes"] = _int_range(payload["deposit_hold_minutes"], "deposit_hold_minutes",
                                                    payments.HOLD_LIMITS)
    if page is None:
        page = AgendaBookingPage(tenant_id=tenant_id, slug=values.pop("slug", None) or _default_slug(tenant),
                                 enabled=False, auto_confirm=False, show_prices=True, max_online_reschedules=2)
        db.session.add(page)
    for key, value in values.items():
        setattr(page, key, value)
    if page.enabled and not has_privacy_notice(page):
        # El negocio es el responsable de los datos de sus clientes: debe dar su propio aviso de privacidad.
        raise CatalogError("privacy_notice_required", 409, field="privacy_text")
    page.updated_by = actor_id
    db.session.flush()
    after = serialize_page(page, tenant)
    changed = sorted(k for k in PAGE_FIELDS if before is None or before.get(k) != after.get(k))
    _audit(actor_id, "agenda.booking_page.updated", tenant_id, "agenda_booking_page", tenant_id,
           {"fields": changed, "enabled": page.enabled, "slug": page.slug})
    db.session.commit()
    return after


# ---------------------------------------------------------------------------------------------- acceso público

def _available(tenant):
    from app.services.suite_service import app_access
    if tenant is None or tenant.status != "active":
        return False
    allowed, _ = app_access(tenant.id, "agenda")
    return allowed


def resolve_page(slug):
    """Página y empresa por slug; ``404`` si no está publicada o la empresa no puede usar Agenda."""
    if not isinstance(slug, str) or not 3 <= len(slug) <= 60:
        raise CatalogError("booking_page_not_found", 404)
    row = db.session.execute(select(AgendaBookingPage, Tenant).join(Tenant, Tenant.id == AgendaBookingPage.tenant_id)
                             .where(AgendaBookingPage.slug == slug.lower())).first()
    if row is None or not row[0].enabled or not has_privacy_notice(row[0]) or not _available(row[1]):
        raise CatalogError("booking_page_not_found", 404)
    return row[0], row[1]


def _offered(tenant_id):
    """Sucursales activas → servicios en línea → profesionales en línea (solo combinaciones reservables)."""
    branches = db.session.scalars(select(Branch).where(Branch.tenant_id == tenant_id, Branch.status == "active")
                                  .order_by(Branch.name, Branch.id)).all()
    services = {s.id: s for s in db.session.scalars(select(AgendaService).where(
        AgendaService.tenant_id == tenant_id, AgendaService.status == "active",
        AgendaService.online_booking.is_(True)))}
    pros = {p.id: p for p in db.session.scalars(select(AgendaProfessional).where(
        AgendaProfessional.tenant_id == tenant_id, AgendaProfessional.status == "active",
        AgendaProfessional.online_booking.is_(True)))}
    service_branches = db.session.execute(select(AgendaServiceBranch.service_id, AgendaServiceBranch.branch_id)
                                          .where(AgendaServiceBranch.tenant_id == tenant_id)).all()
    pro_branches = set(db.session.execute(select(AgendaProfessionalBranch.professional_id,
                                                 AgendaProfessionalBranch.branch_id)
                                          .where(AgendaProfessionalBranch.tenant_id == tenant_id)).all())
    pro_services = db.session.execute(select(AgendaProfessionalService).where(
        AgendaProfessionalService.tenant_id == tenant_id)).scalars().all()
    variants = {}
    for v in db.session.scalars(select(AgendaServiceVariant).where(
            AgendaServiceVariant.tenant_id == tenant_id, AgendaServiceVariant.status == "active")
            .order_by(AgendaServiceVariant.sort_order, AgendaServiceVariant.name)):
        variants.setdefault(v.service_id, []).append(v)
    return branches, services, pros, service_branches, pro_branches, pro_services, variants


def page_data(slug, *, form_token):
    page, tenant = resolve_page(slug)
    branches, services, pros, service_branches, pro_branches, pro_services, variants = _offered(tenant.id)
    show = page.show_prices
    out = []
    for branch in branches:
        items = []
        offered = sorted((services[sid] for sid, bid in service_branches if bid == branch.id and sid in services),
                         key=lambda s: (s.sort_order, s.name))
        for service in offered:
            staff = [pros[link.professional_id] for link in pro_services
                     if link.service_id == service.id and link.professional_id in pros
                     and (link.professional_id, branch.id) in pro_branches]
            if not staff:
                continue
            staff.sort(key=lambda p: (p.sort_order, p.display_name))
            entry = {
                "id": service.id, "name": service.name, "description": service.description,
                "duration_minutes": service.duration_minutes, "currency": service.currency,
                "max_clients": service.max_clients,
                "variants": [{"id": v.id, "name": v.name, "duration_minutes": v.duration_minutes,
                              **({"price": str(v.price)} if show else {})} for v in variants.get(service.id, [])],
                "professionals": [{"id": p.id, "display_name": p.display_name, "color": p.color} for p in staff],
            }
            if show:
                # Rango real: precio especial por profesional (si hay) o el del servicio.
                links = {link.professional_id: link for link in pro_services
                         if link.service_id == service.id and link.professional_id in {p.id for p in staff}}
                prices = sorted({link.custom_price if link.custom_price is not None else service.price
                                 for link in links.values()})
                entry["price"] = str(prices[0])
                entry["price_max"] = str(prices[-1])
                entry["deposit_amount"] = str(deposit_for(service, prices[0]))
                entry["deposit_amount_max"] = str(deposit_for(service, prices[-1]))
            items.append(entry)
        if items:
            out.append({"id": branch.id, "name": branch.name, "timezone": branch.timezone,
                        "address": ", ".join(filter(None, [branch.address_line, branch.neighborhood, branch.city,
                                                           branch.state])) or None,
                        "phone": branch.phone, "services": items})
    settings = engine.get_settings(tenant.id)
    return {
        "slug": page.slug, "business_name": tenant.name, "headline": page.headline,
        "welcome_text": page.welcome_text, "show_prices": show, "auto_confirm": page.auto_confirm,
        "min_advance_minutes": settings["min_advance_minutes"], "max_advance_days": settings["max_advance_days"],
        "max_days_per_query": PUBLIC_MAX_DAYS, "branches": out, "form_token": form_token,
        "privacy": {"url": page.privacy_url, "text": page.privacy_text},
        "policy": {"text": page.policy_text, "cancel_notice_minutes": cancel_notice(page, tenant.id),
                   "max_online_reschedules": page.max_online_reschedules},
        "turnstile_site_key": current_app.config.get("TURNSTILE_SITE_KEY") or None,
        # AGENDA-NOTIF-01: el portal avisa que se enviará confirmación por correo y pide consentimiento de WhatsApp.
        "notifications": {"mail": notices.settings(tenant.id)["email_enabled"],
                          "whatsapp": notices.offers_whatsapp(tenant.id)},
    }


def _strip_prices(result, show):
    if not show:
        for day in result["days"]:
            for slot in day["slots"]:
                for p in slot["professionals"]:
                    p.pop("price", None)
                    p.pop("deposit_amount", None)
    return result


def _days(value):
    if value in (None, ""):
        return 1
    if isinstance(value, bool):
        raise CatalogError("invalid_days", max=PUBLIC_MAX_DAYS)
    try:
        days = int(value)
    except (TypeError, ValueError):
        raise CatalogError("invalid_days", max=PUBLIC_MAX_DAYS) from None
    if not 1 <= days <= PUBLIC_MAX_DAYS:
        raise CatalogError("invalid_days", max=PUBLIC_MAX_DAYS)
    return days


def public_availability(slug, args, *, now=None):
    page, tenant = resolve_page(slug)
    result = engine.availability(
        tenant.id, branch_id=args.get("branch_id"), service_id=args.get("service_id"),
        variant_id=args.get("variant_id") or None, professional_id=args.get("professional_id") or None,
        date_from=args.get("from") or None, days=_days(args.get("days")), apply_policy=True, online_only=True,
        now=now)
    _require_active_branch(tenant.id, result["branch_id"])
    result.pop("eligible_professionals", None)
    return _strip_prices(result, page.show_prices)


def _require_active_branch(tenant_id, branch_id):
    status = db.session.scalar(select(Branch.status).where(Branch.tenant_id == tenant_id, Branch.id == branch_id))
    if status != "active":
        raise CatalogError("branch_not_found", 404)


# ---------------------------------------------------------------------------------------------- reservar

def _public_client(tenant_id, data):
    """Liga la reserva a un cliente existente por correo o teléfono exactos; si no hay, crea uno nuevo."""
    if not isinstance(data, dict) or set(data) - CLIENT_FIELDS:
        raise CatalogError("invalid_field", field="client")
    first_name = _text(data.get("first_name"), "client.first_name", 100, required=True)
    last_name = _text(data.get("last_name"), "client.last_name", 150)
    email = _text(data.get("email"), "client.email", 180)
    phone = _text(data.get("phone"), "client.phone", 30)
    if email and not _EMAIL_RE.match(email):
        raise CatalogError("invalid_email", field="client.email")
    if phone and not _PHONE_RE.match(phone):
        raise CatalogError("invalid_phone", field="client.phone")
    if not email or not phone:
        raise CatalogError("client_contact_required", field="client.email" if not email else "client.phone")
    active = select(Client).where(Client.tenant_id == tenant_id, Client.status == "active")
    match = db.session.scalar(active.where(func.lower(Client.email) == email.lower()).order_by(Client.id)) or \
        db.session.scalar(active.where(Client.phone == phone).order_by(Client.id))
    if match is not None:
        return match, False
    return Client(tenant_id=tenant_id, client_type="individual", status="active", email=email, phone=phone,
                  first_name=first_name, last_name=last_name), True


def book(page, tenant, payload, *, now=None):
    """Crea la cita del visitante. Devuelve ``(cita, token)``; el token solo existe en esta respuesta."""
    if not isinstance(payload, dict) or set(payload) - BOOK_FIELDS:
        raise CatalogError("invalid_fields")
    now = booking._now(now)
    if payload.get("accept_terms") is not True:
        raise CatalogError("terms_not_accepted", field="accept_terms")
    start = booking.parse_start(payload.get("start_at"))
    notes = _text(payload.get("notes"), "notes", 500)
    client, created = _public_client(tenant.id, payload.get("client"))
    branch_id = engine._int_param(payload.get("branch_id"), "branch_id", required=True)
    _require_active_branch(tenant.id, branch_id)
    status = "confirmed" if page.auto_confirm else "pending_confirmation"
    whatsapp_opt_in = payload.get("whatsapp_opt_in", False)
    if not isinstance(whatsapp_opt_in, bool):
        raise CatalogError("invalid_field", field="whatsapp_opt_in")
    fields = {k: v for k, v in payload.items() if k not in ("accept_terms", "whatsapp_opt_in")}
    appointment = booking._book(
        tenant.id, None, fields, client=client, start=start, status=status, hold=None, notes=notes,
        apply_policy=True, now=now, source=SOURCE, online_only=True)
    version = policy_version(page, tenant.id)
    appointment.policy_version_id = version.id
    appointment.consent_at = now
    item = db.session.scalar(select(AgendaAppointmentItem).where(
        AgendaAppointmentItem.appointment_id == appointment.id))
    deposit = item.deposit_amount if item is not None else None
    if deposit and deposit > 0:
        # AGENDA-PAYMENTS-01: con anticipo en línea la cita queda apartada (``pending_payment``) mientras el cliente
        # paga; sin él, la empresa cobra en el negocio y confirma a mano.
        online = payments.wants_online_deposit(page, tenant.id, deposit)
        target = "pending_payment" if online else "pending_confirmation"
        if appointment.status != target:
            appointment.status = target
            history = db.session.scalar(select(AgendaAppointmentHistory).where(
                AgendaAppointmentHistory.appointment_id == appointment.id))
            history.to_status = target
        if online:
            appointment.hold_expires_at = now + timedelta(minutes=page.deposit_hold_minutes)
    token = secrets.token_urlsafe(32)
    appointment.public_token_hash = token_hash(token)
    # AGENDA-NOTIF-01: enlace cifrado para los avisos y consentimiento de WhatsApp (solo si se ofrece).
    notices.store_link(appointment, token)
    if whatsapp_opt_in and notices.offers_whatsapp(tenant.id):
        appointment.whatsapp_opt_in_at = now
    _audit(None, "agenda.appointment.booked_online", tenant.id, "agenda_appointment", appointment.id,
           {"source": SOURCE, "status": appointment.status, "new_client": created, "policy_version_id": version.id})
    db.session.flush()
    return appointment, token


# ---------------------------------------------------------------------------------------------- enlace privado

def by_token(token, *, lock=False):
    if not isinstance(token, str) or not 20 <= len(token) <= 100:
        raise CatalogError("booking_not_found", 404)
    query = select(AgendaAppointment).where(AgendaAppointment.public_token_hash == token_hash(token))
    appointment = db.session.scalar(query.with_for_update() if lock else query)
    if appointment is None:
        raise CatalogError("booking_not_found", 404)
    tenant = db.session.get(Tenant, appointment.tenant_id)
    if not _available(tenant):
        raise CatalogError("booking_not_found", 404)
    return appointment, tenant


def _terms(appointment):
    """Reglas que aplican a la cita: las de la versión que aceptó el cliente; si no hay, las vigentes."""
    if appointment.policy_version_id:
        version = db.session.get(AgendaPolicyVersion, appointment.policy_version_id)
        return version.cancel_notice_minutes, version.max_online_reschedules
    page = db.session.get(AgendaBookingPage, appointment.tenant_id)
    return cancel_notice(page, appointment.tenant_id), page.max_online_reschedules if page else 2


def _deadline(appointment):
    return appointment.start_at - timedelta(minutes=_terms(appointment)[0])


def _self_service(appointment, now):
    return appointment.status in CANCELABLE and not booking._hold_expired(appointment, now) \
        and now < _deadline(appointment)


def _reschedules_left(appointment):
    used = sum(1 for details in db.session.scalars(select(AgendaAppointmentHistory.details).where(
        AgendaAppointmentHistory.appointment_id == appointment.id, AgendaAppointmentHistory.event == "rescheduled"))
        if (details or {}).get("source") == SOURCE)
    return max(_terms(appointment)[1] - used, 0)


def serialize_public(appointment, tenant, *, now=None):
    """Resumen para el visitante: sin historial, sin notas internas y sin datos de contacto."""
    now = booking._now(now)
    page = db.session.get(AgendaBookingPage, tenant.id)
    data = booking.serialize_appointment(appointment, now=now)
    branch = db.session.get(Branch, appointment.branch_id)
    client = data.get("client") or {}
    allowed = _self_service(appointment, now)
    show = page.show_prices if page else True
    out = {
        "status": data["status"], "start_at": data["start_at"], "end_at": data["end_at"],
        "date_local": data["date_local"], "start_local": data["start_local"], "end_local": data["end_local"],
        "timezone": data["timezone"], "service_name": data["service_name"], "variant_name": data["variant_name"],
        "duration_minutes": data["duration_minutes"], "service_id": appointment.service_id,
        "variant_id": appointment.variant_id, "branch_id": appointment.branch_id,
        "professional": {"id": data["professional"]["id"], "display_name": data["professional"]["display_name"]},
        "branch": {"name": branch.name, "phone": branch.phone,
                   "address": ", ".join(filter(None, [branch.address_line, branch.neighborhood, branch.city,
                                                      branch.state])) or None},
        "business_name": tenant.name, "client_first_name": (client.get("name") or "").split(" ")[0] or None,
        "can_cancel": allowed,
        "can_reschedule": allowed and bool(page and page.enabled) and _reschedules_left(appointment) > 0,
        "reschedules_left": _reschedules_left(appointment),
        "self_service_until": engine._iso(_deadline(appointment)),
        "policy": _public_policy(appointment),
        "payment": payments.public_payment(appointment, now=now),
        "booking_page_slug": page.slug if page and page.enabled else None,
        "notifications": notices.public_state(appointment),
    }
    if show:
        out.update({"price": data["price"], "deposit_amount": data["deposit_amount"], "currency": data["currency"]})
    return out


def _public_policy(appointment):
    if not appointment.policy_version_id:
        return None
    version = db.session.get(AgendaPolicyVersion, appointment.policy_version_id)
    return {"text": version.policy_text, "privacy_url": version.privacy_url,
            "cancel_notice_minutes": version.cancel_notice_minutes,
            "max_online_reschedules": version.max_online_reschedules,
            "accepted_at": engine._iso(appointment.consent_at) if appointment.consent_at else None}


def cancel(token, payload, *, now=None):
    if payload is not None and (not isinstance(payload, dict) or set(payload) - {"reason"}):
        raise CatalogError("invalid_fields")
    now = booking._now(now)
    appointment, tenant = by_token(token, lock=True)
    if not _self_service(appointment, now):
        raise CatalogError("self_service_closed", 409)
    reason = _text((payload or {}).get("reason"), "reason", 300) or DEFAULT_CANCEL_REASON
    if len(reason) < 3:
        reason = DEFAULT_CANCEL_REASON
    previous = appointment.status
    appointment.status = "canceled"
    appointment.cancel_reason = reason
    booking._history(appointment, "status_changed", "canceled", None, from_status=previous, reason=reason,
                     details={"source": SOURCE})
    payments.close_open_links(appointment.id)
    _audit(None, "agenda.appointment.canceled_online", tenant.id, "agenda_appointment", appointment.id,
           {"source": SOURCE, "from_status": previous})
    if Decimal(payments.summary(appointment)["paid"]) > 0:
        payments.notify_paid_cancellation(appointment)
    db.session.flush()
    return appointment, tenant


def manage_availability(token, args, *, now=None):
    args = args or {}
    appointment, tenant = by_token(token)
    page = db.session.get(AgendaBookingPage, tenant.id)
    if page is None or not page.enabled or not _self_service(appointment, booking._now(now)):
        raise CatalogError("self_service_closed", 409)
    result = engine.availability(
        tenant.id, branch_id=appointment.branch_id, service_id=appointment.service_id,
        variant_id=appointment.variant_id, professional_id=args.get("professional_id") or None,
        date_from=args.get("from") or None, days=_days(args.get("days")), apply_policy=True, online_only=True,
        now=now, exclude_appointment_id=appointment.id)
    result.pop("eligible_professionals", None)
    return _strip_prices(result, page.show_prices)


def reschedule(token, payload, *, now=None):
    if not isinstance(payload, dict) or set(payload) - {"start_at", "professional_id"}:
        raise CatalogError("invalid_fields")
    now = booking._now(now)
    appointment, tenant = by_token(token, lock=True)
    page = db.session.get(AgendaBookingPage, tenant.id)
    if page is None or not page.enabled or not _self_service(appointment, now):
        raise CatalogError("self_service_closed", 409)
    if _reschedules_left(appointment) <= 0:
        raise CatalogError("reschedule_limit_reached", 409)
    body = {"start_at": payload.get("start_at"), "apply_policy": True}
    if payload.get("professional_id") is not None:
        body["professional_id"] = payload["professional_id"]
    booking.reschedule(tenant.id, appointment.id, None, body, now=now, online_only=True, source=SOURCE)
    _audit(None, "agenda.appointment.rescheduled_online", tenant.id, "agenda_appointment", appointment.id,
           {"source": SOURCE})
    db.session.flush()
    return appointment, tenant
