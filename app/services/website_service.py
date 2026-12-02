"""WEB-01 (EasiAcc Web): reglas de negocio de la página pública de cada empresa.

- Acceso Premium: derecho ``website`` del plan (Empresarial) o acceso especial otorgado por la
  plataforma. Se valida SIEMPRE en el servidor, independientemente de BILLING_ENFORCE_ENTITLEMENTS.
- La visibilidad pública se calcula en cada petición: publicada + acceso vigente + empresa activa +
  sin suspensión de plataforma. Nada se borra por vencimiento.
- Nunca se exponen costos, proveedores internos, existencias ni identificadores internos.
"""
from __future__ import annotations

import copy
import hashlib
import io
import re
import secrets
import unicodedata
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse

from flask import current_app
from sqlalchemy import func, select

from app.extensions import db
from app.models import Tenant
from app.models.catalog import CatalogCategory, CatalogOffer
from app.models.identity import Membership, Permission, RolePermission, User
from app.models.inventory_item import InventoryItem
from app.models.website import (
    SOURCES, NotificationDelivery, TenantNotification, WebLead, WebLeadActivity,
    WebQuoteRequest, WebQuoteRequestItem, Website, WebsiteCatalogItem, WebsiteDailyStat, WebsiteFaq,
    WebsiteMedia, utc_now,
)

FONTS = {
    "modern": "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif",
    "elegant": "Georgia, 'Times New Roman', serif",
    "classic": "'Trebuchet MS', 'Lucida Grande', Verdana, sans-serif",
    "rounded": "'Avenir Next', 'Nunito', 'Segoe UI', system-ui, sans-serif",
}
SECTION_KEYS = ("about", "catalog", "packages", "gallery", "faq", "contact")
SECTION_LABELS = {"about": "Nosotros", "catalog": "Servicios", "packages": "Paquetes", "gallery": "Galería",
                  "faq": "Preguntas frecuentes", "contact": "Contacto"}
RESERVED_SLUGS = frozenset({
    "api", "admin", "app", "www", "e", "static", "assets", "web-media", "web-assets", "sitemap", "robots",
    "login", "registro", "register", "easiacc", "soporte", "support", "plataforma", "platform", "demo",
    "blog", "ayuda", "help", "legal", "privacidad", "terminos", "billing", "pagos", "status",
})
_SLUG_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{1,58}[a-z0-9])")
_COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}")
_TIME_RE = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
_EMAIL_RE = re.compile(r"[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}")
SOCIAL_HOSTS = {
    "facebook": ("facebook.com", "fb.com"), "instagram": ("instagram.com",), "tiktok": ("tiktok.com",),
    "youtube": ("youtube.com", "youtu.be"), "website": None,
}
MAP_HOSTS = ("google.com", "maps.google.com", "goo.gl", "maps.app.goo.gl", "openstreetmap.org", "waze.com")
SIZES = {"lg": 1600, "md": 800, "sm": 400}
IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}


class WebsiteError(Exception):
    def __init__(self, code, status=400, **extra):
        super().__init__(code)
        self.code, self.status, self.extra = code, status, extra


# ----------------------------------------------------------------------------
# Acceso Premium
# ----------------------------------------------------------------------------

def website_access(tenant_id, website=None):
    """{'allowed', 'via': 'plan'|'grant'|None, 'reason'}. Falla cerrado."""
    from app.services.billing.entitlements_service import entitlement
    decision = entitlement(tenant_id, "website")
    if decision.get("allowed"):
        return {"allowed": True, "via": "plan", "reason": None}
    if website is None:
        website = db.session.scalar(select(Website).where(Website.tenant_id == tenant_id))
    if website is not None and website.grant_until and website.grant_until > utc_now():
        return {"allowed": True, "via": "grant", "reason": None, "grant_until": website.grant_until.isoformat()}
    return {"allowed": False, "via": None, "reason": "plan_upgrade_required"}


def require_access(tenant_id, website=None):
    access = website_access(tenant_id, website)
    if not access["allowed"]:
        raise WebsiteError("plan_upgrade_required", 403, feature="website")
    return access


def public_state(website, tenant=None):
    """published | draft | suspended_platform | suspended_plan | tenant_inactive"""
    tenant = tenant or db.session.get(Tenant, website.tenant_id)
    if tenant is None or tenant.status != "active":
        return "tenant_inactive"
    if website.platform_suspended_at is not None:
        return "suspended_platform"
    if website.status != "published" or not website.published:
        return "draft"
    if not website_access(website.tenant_id, website)["allowed"]:
        return "suspended_plan"
    return "published"


# ----------------------------------------------------------------------------
# Contenido
# ----------------------------------------------------------------------------

def default_content(tenant):
    return {
        "brand": {"business_name": tenant.name[:120], "tagline": "", "logo": None, "favicon": None, "cover": None,
                  "primary_color": "#1D4ED8", "secondary_color": "#0F172A", "font": "modern"},
        "hero": {"title": tenant.name[:120], "subtitle": "", "cta_text": "Solicitar cotización"},
        "about": {"text": "", "experience": "", "specialties": "", "coverage": "", "differentiators": ""},
        "contact": {"phone": "", "whatsapp": "", "email": "", "address": "", "hours": "", "map_url": ""},
        "social": {k: "" for k in SOCIAL_HOSTS},
        "sections": [{"key": k, "enabled": True} for k in SECTION_KEYS],
        "seo": {"title": "", "description": "", "og_image": None},
        "legal": {"privacy_notice": "", "terms": ""},
        "quotes": {"enabled": True, "whatsapp_text": "Hola, me interesa cotizar un evento."},
        "notifications": {"email_enabled": True, "emails": []},
    }


# Especificación: (tipo, longitud máxima)
SPEC = {
    "brand": {"business_name": ("text", 120), "tagline": ("text", 160), "logo": ("media", 0),
              "favicon": ("media", 0), "cover": ("media", 0), "primary_color": ("color", 0),
              "secondary_color": ("color", 0), "font": ("font", 0)},
    "hero": {"title": ("text", 120), "subtitle": ("text", 300), "cta_text": ("text", 40)},
    "about": {"text": ("long", 3000), "experience": ("text", 200), "specialties": ("long", 1000),
              "coverage": ("text", 300), "differentiators": ("long", 1000)},
    "contact": {"phone": ("phone", 0), "whatsapp": ("phone", 0), "email": ("email", 0), "address": ("text", 300),
                "hours": ("text", 200), "map_url": ("map", 0)},
    "social": {k: ("social", 0) for k in SOCIAL_HOSTS},
    "seo": {"title": ("text", 70), "description": ("text", 170), "og_image": ("media", 0)},
    "legal": {"privacy_notice": ("long", 20000), "terms": ("long", 20000)},
    "quotes": {"enabled": ("bool", 0), "whatsapp_text": ("text", 200)},
    "notifications": {"email_enabled": ("bool", 0), "emails": ("emails", 0)},
}


def _https_url(value, hosts=None):
    if len(value) > 300:
        raise ValueError
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError
    host = parsed.hostname.lower()
    if hosts and not any(host == h or host.endswith("." + h) for h in hosts):
        raise ValueError
    return value


def _clean_value(kind, limit, value, tenant_id, field):
    if kind == "bool":
        if not isinstance(value, bool):
            raise WebsiteError("invalid_field", 422, field=field)
        return value
    if kind == "media":
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or db.session.scalar(select(WebsiteMedia.id).where(
                WebsiteMedia.id == value, WebsiteMedia.tenant_id == tenant_id)) is None:
            raise WebsiteError("invalid_media", 422, field=field)
        return value
    if kind == "emails":
        if not isinstance(value, list) or len(value) > 5:
            raise WebsiteError("invalid_field", 422, field=field)
        out = []
        for item in value:
            if not isinstance(item, str) or not _EMAIL_RE.fullmatch(item.strip()) or len(item) > 254:
                raise WebsiteError("invalid_email", 422, field=field)
            out.append(item.strip().lower())
        return out
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise WebsiteError("invalid_field", 422, field=field)
    value = value.strip()
    if kind in ("text", "long"):
        if len(value) > limit:
            raise WebsiteError("too_long", 422, field=field, max=limit)
        if kind == "text":
            value = " ".join(value.split())
        return value
    if value == "":
        return ""
    try:
        if kind == "color":
            if not _COLOR_RE.fullmatch(value):
                raise ValueError
            return value.upper()
        if kind == "font":
            if value not in FONTS:
                raise ValueError
            return value
        if kind == "phone":
            digits = re.sub(r"\D", "", value)
            if not 10 <= len(digits) <= 15 or len(value) > 25:
                raise ValueError
            return value
        if kind == "email":
            if not _EMAIL_RE.fullmatch(value) or len(value) > 254:
                raise ValueError
            return value.lower()
        if kind == "map":
            return _https_url(value, MAP_HOSTS)
        if kind == "social":
            return _https_url(value, SOCIAL_HOSTS[field.split(".")[-1]])
    except ValueError:
        raise WebsiteError("invalid_field", 422, field=field)
    raise WebsiteError("invalid_field", 422, field=field)


def clean_content(data, current, tenant_id):
    """Aplica una actualización parcial validada sobre el contenido actual."""
    if not isinstance(data, dict):
        raise WebsiteError("invalid_body", 400)
    out = copy.deepcopy(current)
    for group, fields in data.items():
        if group == "sections":
            if not isinstance(fields, list) or len(fields) != len(SECTION_KEYS):
                raise WebsiteError("invalid_sections", 422)
            keys = [s.get("key") if isinstance(s, dict) else None for s in fields]
            if sorted(keys) != sorted(SECTION_KEYS) or any(not isinstance(s.get("enabled"), bool) for s in fields):
                raise WebsiteError("invalid_sections", 422)
            out["sections"] = [{"key": s["key"], "enabled": s["enabled"]} for s in fields]
            continue
        spec = SPEC.get(group)
        if spec is None or not isinstance(fields, dict):
            raise WebsiteError("unknown_field", 422, field=group)
        for name, value in fields.items():
            if name not in spec:
                raise WebsiteError("unknown_field", 422, field=f"{group}.{name}")
            kind, limit = spec[name]
            out.setdefault(group, {})[name] = _clean_value(kind, limit, value, tenant_id, f"{group}.{name}")
    if not out["brand"].get("business_name"):
        raise WebsiteError("business_name_required", 422, field="brand.business_name")
    return out


def _slugify(text):
    text = unicodedata.normalize("NFD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60] or "mi-empresa"


def validate_slug(slug, website_id=None):
    if not isinstance(slug, str):
        raise WebsiteError("invalid_slug", 422)
    slug = slug.strip().lower()
    if not _SLUG_RE.fullmatch(slug) or "--" in slug:
        raise WebsiteError("invalid_slug", 422)
    if slug in RESERVED_SLUGS:
        raise WebsiteError("slug_reserved", 409)
    query = select(Website.id).where(Website.slug == slug)
    if website_id:
        query = query.where(Website.id != website_id)
    if db.session.scalar(query) is not None:
        raise WebsiteError("slug_taken", 409)
    return slug


def _unique_slug(base):
    base = base if _SLUG_RE.fullmatch(base) and base not in RESERVED_SLUGS else f"{base}-eventos"[:60].strip("-")
    candidate, n = base, 2
    while db.session.scalar(select(Website.id).where(Website.slug == candidate)) is not None \
            or candidate in RESERVED_SLUGS:
        candidate = f"{base[:55]}-{n}"
        n += 1
    return candidate


def get_or_create(tenant_id, actor_id=None, *, create=True):
    website = db.session.scalar(select(Website).where(Website.tenant_id == tenant_id))
    if website is None and create:
        tenant = db.session.get(Tenant, tenant_id)
        website = Website(tenant_id=tenant_id, slug=_unique_slug(_slugify(tenant.slug or tenant.name)),
                          status="draft", template="classic", draft=default_content(tenant), created_by=actor_id)
        db.session.add(website)
        db.session.flush()
    return website


def _audit(actor_id, action, website, details=None):
    from app.services.platform_service import record_audit
    record_audit(actor_id, action, tenant_id=website.tenant_id, target_type="website", target_id=website.id,
                 details=details)


def update_settings(website, actor_id, data):
    if not isinstance(data, dict):
        raise WebsiteError("invalid_body", 400)
    unknown = set(data) - {"slug", "content"}
    if unknown:
        raise WebsiteError("unknown_field", 422, field=sorted(unknown)[0])
    changes = {}
    if "slug" in data:
        slug = validate_slug(data["slug"], website.id)
        if slug != website.slug:
            changes["slug"] = {"from": website.slug, "to": slug}
            website.slug = slug
    if "content" in data:
        website.draft = clean_content(data["content"], website.draft, website.tenant_id)
        changes["content"] = sorted(data["content"].keys()) if isinstance(data["content"], dict) else []
    website.updated_at = utc_now()
    if changes:
        _audit(actor_id, "website.updated", website, changes)
    return website


def publish(website, actor_id):
    require_access(website.tenant_id, website)
    content = website.draft
    missing = []
    if not content["brand"].get("business_name"):
        missing.append("brand.business_name")
    if not any(content["contact"].get(k) for k in ("phone", "whatsapp", "email")):
        missing.append("contact")
    if content["quotes"].get("enabled") and not content["legal"].get("privacy_notice"):
        missing.append("legal.privacy_notice")
    if missing:
        raise WebsiteError("incomplete_website", 422, missing=missing)
    website.published = copy.deepcopy(content)
    website.status = "published"
    website.published_at, website.published_by = utc_now(), actor_id
    _audit(actor_id, "website.published", website, {"slug": website.slug})
    return website


def unpublish(website, actor_id):
    if website.status == "draft":
        return website, False
    website.status = "draft"
    _audit(actor_id, "website.unpublished", website, {"slug": website.slug})
    return website, True


# ----------------------------------------------------------------------------
# Imágenes
# ----------------------------------------------------------------------------

def media_root():
    root = Path(current_app.config["UPLOAD_FOLDER"]) / "web"
    root.mkdir(parents=True, exist_ok=True)
    return root


def media_path(tenant_id, file_key, size):
    return media_root() / str(int(tenant_id)) / f"{file_key}_{size}.webp"


def media_url(media, size="md"):
    if media is None:
        return None
    return f"/web-media/{media.tenant_id}/{media.file_key}_{size}.webp"


def storage_used(tenant_id):
    used = db.session.execute(select(func.coalesce(func.sum(WebsiteMedia.bytes_total), 0), func.count(WebsiteMedia.id))
                              .where(WebsiteMedia.tenant_id == tenant_id)).one()
    return int(used[0] or 0), int(used[1] or 0)


def quota():
    return {"bytes": int(current_app.config.get("WEBSITE_STORAGE_MB", 150)) * 1024 * 1024,
            "images": int(current_app.config.get("WEBSITE_MAX_IMAGES", 80))}


def save_image(tenant_id, actor_id, file_storage, kind):
    """Valida el contenido real con Pillow, elimina metadatos y guarda WebP en 3 tamaños."""
    from PIL import Image, ImageOps, UnidentifiedImageError
    if kind not in ("brand", "gallery", "item"):
        raise WebsiteError("invalid_kind", 422)
    raw = file_storage.read(int(current_app.config.get("WEBSITE_MAX_UPLOAD_MB", 8)) * 1024 * 1024 + 1)
    if len(raw) > int(current_app.config.get("WEBSITE_MAX_UPLOAD_MB", 8)) * 1024 * 1024:
        raise WebsiteError("file_too_large", 413)
    if not raw:
        raise WebsiteError("empty_file", 422)
    Image.MAX_IMAGE_PIXELS = 40_000_000
    try:
        probe = Image.open(io.BytesIO(raw))
        if probe.format not in IMAGE_FORMATS:
            raise WebsiteError("unsupported_image", 415)
        probe.verify()
        image = Image.open(io.BytesIO(raw))
        image.load()
    except WebsiteError:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
        raise WebsiteError("invalid_image", 415)
    image = ImageOps.exif_transpose(image)
    image = image.convert("RGBA" if image.mode in ("RGBA", "LA", "P") else "RGB")
    used_bytes, used_images = storage_used(tenant_id)
    limits = quota()
    if used_images >= limits["images"]:
        raise WebsiteError("image_limit_reached", 409, limit=limits["images"])
    file_key = secrets.token_hex(16)
    folder = media_root() / str(int(tenant_id))
    folder.mkdir(parents=True, exist_ok=True)
    total, written = 0, []
    try:
        for size, width in SIZES.items():
            copy_img = image.copy()
            if copy_img.width > width:
                copy_img.thumbnail((width, width * 4))
            buf = io.BytesIO()
            # Sin exif/icc: se eliminan metadatos (incluida la ubicación GPS).
            copy_img.save(buf, "WEBP", quality=80, method=4)
            data = buf.getvalue()
            total += len(data)
            path = media_path(tenant_id, file_key, size)
            path.write_bytes(data)
            written.append(path)
        if used_bytes + total > limits["bytes"]:
            raise WebsiteError("storage_limit_reached", 409, limit_mb=limits["bytes"] // (1024 * 1024))
    except Exception:
        for path in written:
            path.unlink(missing_ok=True)
        raise
    media = WebsiteMedia(tenant_id=tenant_id, kind=kind, file_key=file_key, width=image.width, height=image.height,
                         bytes_total=total, created_by=actor_id, published=True)
    db.session.add(media)
    db.session.flush()
    return media


def media_dict(m):
    return {"id": m.id, "kind": m.kind, "url": media_url(m, "md"), "url_sm": media_url(m, "sm"),
            "url_lg": media_url(m, "lg"), "width": m.width, "height": m.height, "bytes": m.bytes_total,
            "caption": m.caption, "category": m.category, "sort_order": m.sort_order, "published": m.published}


def _media_in_use(website, media_id):
    refs = []
    for content in (website.draft, website.published or {}):
        for group in ("brand", "seo"):
            for key, value in (content.get(group) or {}).items():
                if value == media_id:
                    refs.append(f"{group}.{key}")
    items = db.session.scalars(select(WebsiteCatalogItem).where(WebsiteCatalogItem.tenant_id == website.tenant_id)).all()
    if any(media_id in (i.media_ids or []) for i in items):
        refs.append("catalog")
    return sorted(set(refs))


def delete_media(website, actor_id, media_id):
    media = db.session.scalar(select(WebsiteMedia).where(WebsiteMedia.id == media_id,
                                                         WebsiteMedia.tenant_id == website.tenant_id))
    if media is None:
        raise WebsiteError("media_not_found", 404)
    refs = _media_in_use(website, media_id)
    if refs:
        raise WebsiteError("media_in_use", 409, used_in=refs)
    key = media.file_key
    db.session.delete(media)
    _audit(actor_id, "website.media_deleted", website, {"media_id": media_id})
    return key


def remove_files(tenant_id, file_key):
    for size in SIZES:
        media_path(tenant_id, file_key, size).unlink(missing_ok=True)


def cleanup_orphan_files():
    """Borra archivos en disco sin registro (p. ej. tras un fallo). Devuelve cuántos."""
    root = media_root()
    known = set(db.session.scalars(select(WebsiteMedia.file_key)).all())
    removed = 0
    for path in root.glob("*/*.webp"):
        key = path.stem.rsplit("_", 1)[0]
        if key not in known:
            path.unlink(missing_ok=True)
            removed += 1
    return removed


# ----------------------------------------------------------------------------
# Catálogo público y preguntas frecuentes
# ----------------------------------------------------------------------------

def _money(value):
    return None if value is None else format(Decimal(value).quantize(Decimal("0.01")), "f")


def catalog_sources(tenant_id):
    """Ofertas y artículos de la empresa disponibles para publicar (vista interna)."""
    selected = db.session.scalars(select(WebsiteCatalogItem).where(WebsiteCatalogItem.tenant_id == tenant_id)).all()
    offers_used = {i.offer_id for i in selected if i.offer_id}
    items_used = {i.inventory_item_id for i in selected if i.inventory_item_id}
    offers = db.session.execute(select(CatalogOffer, CatalogCategory.name).join(
        CatalogCategory, CatalogCategory.id == CatalogOffer.category_id).where(
        CatalogOffer.tenant_id == tenant_id, CatalogOffer.status != "archived").order_by(CatalogOffer.name)).all()
    inventory = db.session.scalars(select(InventoryItem).where(
        InventoryItem.tenant_id == tenant_id, InventoryItem.is_active.is_(True)).order_by(InventoryItem.name)).all()
    return {
        "offers": [{"id": o.id, "name": o.name, "category": cat, "status": o.status,
                    "internal_price": _money(o.unit_price), "selected": o.id in offers_used} for o, cat in offers],
        "inventory": [{"id": i.id, "name": i.name, "unit": i.unit, "internal_price": _money(i.rental_price),
                       "selected": i.id in items_used} for i in inventory],
    }


ITEM_FIELDS = {"public_name", "public_description", "category_label", "public_price", "price_prefix", "unit_label",
               "media_ids", "is_package", "package_includes", "featured", "quotable", "max_quantity", "sort_order",
               "published"}


def _clean_item(data, tenant_id, *, partial):
    if not isinstance(data, dict):
        raise WebsiteError("invalid_body", 400)
    allowed = ITEM_FIELDS | ({"source_type", "offer_id", "inventory_item_id"} if not partial else set())
    unknown = set(data) - allowed
    if unknown:
        raise WebsiteError("unknown_field", 422, field=sorted(unknown)[0])
    out = {}
    for key in ("public_name", "public_description", "category_label", "price_prefix", "unit_label",
                "package_includes"):
        if key in data:
            limit = {"public_name": 180, "public_description": 2000, "category_label": 80, "price_prefix": 20,
                     "unit_label": 40, "package_includes": 2000}[key]
            value = data[key]
            if value is not None and (not isinstance(value, str) or len(value.strip()) > limit):
                raise WebsiteError("invalid_field", 422, field=key)
            out[key] = (value or "").strip() or None
    if not partial and not out.get("public_name"):
        raise WebsiteError("invalid_field", 422, field="public_name")
    if "public_name" in out and not out["public_name"]:
        raise WebsiteError("invalid_field", 422, field="public_name")
    if "public_price" in data:
        raw = data["public_price"]
        if raw in (None, ""):
            out["public_price"] = None
        else:
            try:
                price = Decimal(str(raw))
            except InvalidOperation:
                raise WebsiteError("invalid_field", 422, field="public_price")
            if isinstance(raw, bool) or not price.is_finite() or price < 0 or price > Decimal("99999999.99") \
                    or price != price.quantize(Decimal("0.01")):
                raise WebsiteError("invalid_field", 422, field="public_price")
            out["public_price"] = price
    for key in ("is_package", "featured", "quotable", "published"):
        if key in data:
            if not isinstance(data[key], bool):
                raise WebsiteError("invalid_field", 422, field=key)
            out[key] = data[key]
    for key, lo, hi in (("max_quantity", 1, 100000), ("sort_order", 0, 100000)):
        if key in data:
            value = data[key]
            if value is None and key == "max_quantity":
                out[key] = None
                continue
            if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
                raise WebsiteError("invalid_field", 422, field=key)
            out[key] = value
    if "media_ids" in data:
        ids = data["media_ids"] or []
        if not isinstance(ids, list) or len(ids) > 4 or any(isinstance(i, bool) or not isinstance(i, int) for i in ids):
            raise WebsiteError("invalid_media", 422, field="media_ids")
        if ids:
            found = set(db.session.scalars(select(WebsiteMedia.id).where(
                WebsiteMedia.id.in_(ids), WebsiteMedia.tenant_id == tenant_id)).all())
            if found != set(ids):
                raise WebsiteError("invalid_media", 422, field="media_ids")
        out["media_ids"] = ids
    return out


def create_item(website, actor_id, data):
    clean = _clean_item(data, website.tenant_id, partial=False)
    source = data.get("source_type")
    tenant_id = website.tenant_id
    if source == "offer":
        ref = data.get("offer_id")
        exists = isinstance(ref, int) and not isinstance(ref, bool) and db.session.scalar(select(CatalogOffer.id).where(
            CatalogOffer.id == ref, CatalogOffer.tenant_id == tenant_id)) is not None
        fields = {"offer_id": ref, "inventory_item_id": None}
    elif source == "inventory":
        ref = data.get("inventory_item_id")
        exists = isinstance(ref, int) and not isinstance(ref, bool) and db.session.scalar(select(InventoryItem.id).where(
            InventoryItem.id == ref, InventoryItem.tenant_id == tenant_id)) is not None
        fields = {"offer_id": None, "inventory_item_id": ref}
    else:
        raise WebsiteError("invalid_source", 422)
    if not exists:
        raise WebsiteError("source_not_found", 404)
    dup = select(WebsiteCatalogItem.id).where(WebsiteCatalogItem.tenant_id == tenant_id)
    dup = dup.where(WebsiteCatalogItem.offer_id == ref) if source == "offer" \
        else dup.where(WebsiteCatalogItem.inventory_item_id == ref)
    if db.session.scalar(dup) is not None:
        raise WebsiteError("already_selected", 409)
    item = WebsiteCatalogItem(tenant_id=tenant_id, source_type=source, **fields, **clean)
    db.session.add(item)
    db.session.flush()
    _audit(actor_id, "website.catalog_item_added", website, {"item_id": item.id, "source": source})
    return item


def get_item(tenant_id, item_id):
    item = db.session.scalar(select(WebsiteCatalogItem).where(WebsiteCatalogItem.id == item_id,
                                                              WebsiteCatalogItem.tenant_id == tenant_id))
    if item is None:
        raise WebsiteError("item_not_found", 404)
    return item


def update_item(website, actor_id, item_id, data):
    item = get_item(website.tenant_id, item_id)
    for key, value in _clean_item(data, website.tenant_id, partial=True).items():
        setattr(item, key, value)
    item.updated_at = utc_now()
    return item


def delete_item(website, actor_id, item_id):
    item = get_item(website.tenant_id, item_id)
    db.session.delete(item)
    _audit(actor_id, "website.catalog_item_removed", website, {"item_id": item_id})


def item_dict(item, media_map=None, *, public=False):
    media_map = media_map or {}
    images = [media_map[i] for i in (item.media_ids or []) if i in media_map]
    data = {
        "id": item.id, "name": item.public_name, "description": item.public_description,
        "category": item.category_label, "price": _money(item.public_price), "price_prefix": item.price_prefix,
        "unit": item.unit_label, "images": [{"url": media_url(m, "md"), "url_lg": media_url(m, "lg")} for m in images],
        "is_package": item.is_package, "includes": item.package_includes, "featured": item.featured,
        "quotable": item.quotable, "max_quantity": item.max_quantity,
    }
    if not public:
        data.update({"source_type": item.source_type, "offer_id": item.offer_id,
                     "inventory_item_id": item.inventory_item_id, "media_ids": item.media_ids or [],
                     "sort_order": item.sort_order, "published": item.published})
    return data


def _media_map(tenant_id, ids):
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {m.id: m for m in db.session.scalars(select(WebsiteMedia).where(
        WebsiteMedia.id.in_(ids), WebsiteMedia.tenant_id == tenant_id)).all()}


def list_items(tenant_id, *, public=False):
    query = select(WebsiteCatalogItem).where(WebsiteCatalogItem.tenant_id == tenant_id)
    if public:
        query = query.where(WebsiteCatalogItem.published.is_(True))
    items = db.session.scalars(query.order_by(WebsiteCatalogItem.featured.desc(), WebsiteCatalogItem.sort_order,
                                              WebsiteCatalogItem.id)).all()
    media = _media_map(tenant_id, [i for item in items for i in (item.media_ids or [])])
    return [item_dict(i, media, public=public) for i in items]


def faq_dict(f):
    return {"id": f.id, "question": f.question, "answer": f.answer, "sort_order": f.sort_order,
            "published": f.published}


def save_faq(website, data, faq_id=None):
    if not isinstance(data, dict) or set(data) - {"question", "answer", "sort_order", "published"}:
        raise WebsiteError("invalid_body", 400)
    if faq_id is None:
        faq = WebsiteFaq(tenant_id=website.tenant_id)
        db.session.add(faq)
    else:
        faq = db.session.scalar(select(WebsiteFaq).where(WebsiteFaq.id == faq_id,
                                                         WebsiteFaq.tenant_id == website.tenant_id))
        if faq is None:
            raise WebsiteError("faq_not_found", 404)
    for key, limit in (("question", 300), ("answer", 2000)):
        if key in data or faq_id is None:
            value = data.get(key)
            if not isinstance(value, str) or not 2 <= len(value.strip()) <= limit:
                raise WebsiteError("invalid_field", 422, field=key)
            setattr(faq, key, value.strip())
    if "sort_order" in data:
        if isinstance(data["sort_order"], bool) or not isinstance(data["sort_order"], int):
            raise WebsiteError("invalid_field", 422, field="sort_order")
        faq.sort_order = data["sort_order"]
    if "published" in data:
        if not isinstance(data["published"], bool):
            raise WebsiteError("invalid_field", 422, field="published")
        faq.published = data["published"]
    db.session.flush()
    return faq


def delete_faq(website, faq_id):
    faq = db.session.scalar(select(WebsiteFaq).where(WebsiteFaq.id == faq_id, WebsiteFaq.tenant_id == website.tenant_id))
    if faq is None:
        raise WebsiteError("faq_not_found", 404)
    db.session.delete(faq)


# ----------------------------------------------------------------------------
# Datos públicos (lista blanca de campos)
# ----------------------------------------------------------------------------

def public_payload(website, content):
    tenant_id = website.tenant_id
    media_ids = [content["brand"].get(k) for k in ("logo", "favicon", "cover")] + [content["seo"].get("og_image")]
    gallery = db.session.scalars(select(WebsiteMedia).where(
        WebsiteMedia.tenant_id == tenant_id, WebsiteMedia.kind == "gallery", WebsiteMedia.published.is_(True))
        .order_by(WebsiteMedia.sort_order, WebsiteMedia.id).limit(60)).all()
    media = _media_map(tenant_id, media_ids)
    items = list_items(tenant_id, public=True)
    faqs = db.session.scalars(select(WebsiteFaq).where(WebsiteFaq.tenant_id == tenant_id,
                                                       WebsiteFaq.published.is_(True))
                              .order_by(WebsiteFaq.sort_order, WebsiteFaq.id)).all()
    brand = content["brand"]

    def url(key, size="lg"):
        return media_url(media.get(brand.get(key)), size)

    whatsapp_digits = re.sub(r"\D", "", content["contact"].get("whatsapp") or "")
    return {
        "slug": website.slug,
        "brand": {"business_name": brand["business_name"], "tagline": brand.get("tagline"),
                  "logo": url("logo", "md"), "favicon": url("favicon", "sm"), "cover": url("cover", "lg"),
                  "primary_color": brand.get("primary_color") or "#1D4ED8",
                  "secondary_color": brand.get("secondary_color") or "#0F172A",
                  "font": FONTS.get(brand.get("font") or "modern", FONTS["modern"])},
        "hero": content["hero"], "about": content["about"], "contact": content["contact"],
        "social": {k: v for k, v in content["social"].items() if v},
        "sections": [s["key"] for s in content["sections"] if s["enabled"]],
        "seo": {"title": content["seo"].get("title") or f"{brand['business_name']} | Eventos",
                "description": content["seo"].get("description") or (content["hero"].get("subtitle") or "")[:170],
                "image": media_url(media.get(content["seo"].get("og_image")), "lg") or url("cover", "lg")},
        "legal": {"privacy_notice": content["legal"].get("privacy_notice"), "terms": content["legal"].get("terms")},
        "quotes_enabled": bool(content["quotes"].get("enabled")),
        "whatsapp_link": (f"https://wa.me/{whatsapp_digits}" if whatsapp_digits else None),
        "whatsapp_text": content["quotes"].get("whatsapp_text") or "",
        "catalog": [i for i in items if not i["is_package"]],
        "packages": [i for i in items if i["is_package"]],
        "gallery": [{"url": media_url(m, "md"), "url_lg": media_url(m, "lg"), "caption": m.caption,
                     "category": m.category} for m in gallery],
        "faqs": [{"question": f.question, "answer": f.answer} for f in faqs],
    }


# ----------------------------------------------------------------------------
# Solicitudes públicas de cotización
# ----------------------------------------------------------------------------

def norm_email(value):
    return value.strip().lower() if value else None


def norm_phone(value):
    digits = re.sub(r"\D", "", value or "")
    return digits[-10:] if len(digits) >= 10 else None


def _next_folio(website):
    """Folio por empresa y año, serializado con el bloqueo de la fila ``websites``."""
    locked = db.session.scalar(select(Website).where(Website.id == website.id).with_for_update())
    year = utc_now().year
    if locked.folio_year != year:
        locked.folio_year, locked.folio_seq = year, 0
    locked.folio_seq += 1
    return f"SOL-WEB-{year}-{locked.folio_seq:06d}"


def _text(data, key, limit, *, required=False):
    value = data.get(key)
    if value in (None, ""):
        if required:
            raise WebsiteError("required", 422, field=key)
        return None
    if not isinstance(value, str) or len(value.strip()) > limit:
        raise WebsiteError("invalid_field", 422, field=key)
    value = " ".join(value.split()) if limit <= 300 else value.strip()
    if required and not value:
        raise WebsiteError("required", 422, field=key)
    return value or None


def clean_request(website, data, tz):
    if not isinstance(data, dict):
        raise WebsiteError("invalid_body", 400)
    out = {"full_name": _text(data, "full_name", 180, required=True),
           "email": _text(data, "email", 254), "phone": _text(data, "phone", 25), "whatsapp": _text(data, "whatsapp", 25),
           "event_type": _text(data, "event_type", 60), "location": _text(data, "location", 255),
           "comments": _text(data, "comments", 2000)}
    if out["email"] and not _EMAIL_RE.fullmatch(out["email"]):
        raise WebsiteError("invalid_field", 422, field="email")
    for key in ("phone", "whatsapp"):
        if out[key] and not 10 <= len(re.sub(r"\D", "", out[key])) <= 15:
            raise WebsiteError("invalid_field", 422, field=key)
    if not (out["email"] or out["phone"] or out["whatsapp"]):
        raise WebsiteError("contact_required", 422, field="email")
    raw_date = data.get("event_date")
    out["event_date"] = None
    if raw_date:
        try:
            out["event_date"] = date.fromisoformat(str(raw_date))
        except ValueError:
            raise WebsiteError("invalid_field", 422, field="event_date")
        today = datetime.now(tz).date()
        if out["event_date"] < today or out["event_date"] > today + timedelta(days=3 * 365):
            raise WebsiteError("invalid_event_date", 422, field="event_date")
    for key in ("start_time", "end_time"):
        value = data.get(key) or None
        if value is not None and (not isinstance(value, str) or not _TIME_RE.fullmatch(value)):
            raise WebsiteError("invalid_field", 422, field=key)
        out[key] = value
    guests = data.get("guests")
    if guests in (None, ""):
        out["guests"] = None
    else:
        try:
            guests = int(guests)
        except (TypeError, ValueError):
            raise WebsiteError("invalid_field", 422, field="guests")
        if not 1 <= guests <= 100000:
            raise WebsiteError("invalid_field", 422, field="guests")
        out["guests"] = guests
    budget = data.get("budget")
    out["budget"] = None
    if budget not in (None, ""):
        try:
            value = Decimal(str(budget))
        except InvalidOperation:
            raise WebsiteError("invalid_field", 422, field="budget")
        if not value.is_finite() or value < 0 or value > Decimal("99999999"):
            raise WebsiteError("invalid_field", 422, field="budget")
        out["budget"] = value.quantize(Decimal("0.01"))
    preferred = data.get("preferred_contact") or None
    if preferred not in (None, "whatsapp", "phone", "email"):
        raise WebsiteError("invalid_field", 422, field="preferred_contact")
    out["preferred_contact"] = preferred
    if data.get("privacy_accepted") not in (True, "true", "on", "1"):
        raise WebsiteError("privacy_required", 422, field="privacy_accepted")
    out["marketing_consent"] = data.get("marketing_consent") in (True, "true", "on", "1")
    # Partidas: solo productos publicados y cotizables de ESTA empresa; nunca precios del visitante.
    raw_items = data.get("items") or []
    if not isinstance(raw_items, list) or len(raw_items) > 50:
        raise WebsiteError("invalid_items", 422)
    published = {i.id: i for i in db.session.scalars(select(WebsiteCatalogItem).where(
        WebsiteCatalogItem.tenant_id == website.tenant_id, WebsiteCatalogItem.published.is_(True),
        WebsiteCatalogItem.quotable.is_(True))).all()}
    items, seen = [], set()
    for index, raw in enumerate(raw_items):
        if not isinstance(raw, dict) or set(raw) - {"id", "quantity"}:
            raise WebsiteError("invalid_items", 422, index=index)
        try:
            item_id, quantity = int(raw.get("id")), int(raw.get("quantity", 1))
        except (TypeError, ValueError):
            raise WebsiteError("invalid_items", 422, index=index)
        item = published.get(item_id)
        if item is None or item_id in seen:
            raise WebsiteError("item_unavailable", 422, index=index)
        if quantity < 1 or quantity > (item.max_quantity or 10000):
            raise WebsiteError("invalid_quantity", 422, index=index, max=item.max_quantity or 10000)
        seen.add(item_id)
        items.append((item, quantity))
    out["items"] = items
    return out


def _utm(data):
    raw = data.get("utm") if isinstance(data.get("utm"), dict) else {}
    out = {}
    for key in ("utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content"):
        value = raw.get(key) or data.get(key)
        if isinstance(value, str) and value.strip():
            out[key] = re.sub(r"[^\w.\- ]", "", value.strip())[:80]
    return out or None


def detect_source(data, utm, referrer_host):
    explicit = data.get("source")
    if explicit in SOURCES:
        return explicit
    text = " ".join([(utm or {}).get("utm_source", ""), (utm or {}).get("utm_medium", ""), referrer_host or ""]).lower()
    for key, words in (("qr", ("qr",)), ("whatsapp", ("whatsapp", "wa.me")), ("facebook", ("facebook", "fb")),
                       ("instagram", ("instagram",)), ("google", ("google",))):
        if any(w in text for w in words):
            return key
    if utm:
        return "campaign"
    return "direct" if not referrer_host else "other"


def create_public_request(website, data, *, referrer_host=None):
    """Registra la oportunidad comercial. No reserva inventario ni crea eventos o contratos."""
    from app.services.finance_service import tenant_zone
    tz = tenant_zone(website.tenant_id)
    clean = clean_request(website, data, tz)
    utm = _utm(data)
    content = website.published or website.draft
    privacy_hash = hashlib.sha256((content["legal"].get("privacy_notice") or "").encode()).hexdigest()
    email_norm, phone_norm = norm_email(clean["email"]), norm_phone(clean["phone"] or clean["whatsapp"])
    fingerprint = hashlib.sha256("|".join([
        email_norm or "", phone_norm or "", str(clean["event_date"] or ""),
        ",".join(f"{i.id}x{q}" for i, q in sorted(clean["items"], key=lambda t: t[0].id)),
        (clean["comments"] or "")[:200]]).encode()).hexdigest()
    window = utc_now() - timedelta(minutes=int(current_app.config.get("WEBSITE_DUPLICATE_MINUTES", 10)))
    duplicate = db.session.scalar(select(WebQuoteRequest).where(
        WebQuoteRequest.tenant_id == website.tenant_id, WebQuoteRequest.dedupe_hash == fingerprint,
        WebQuoteRequest.created_at >= window))
    if duplicate is not None:
        return duplicate, False
    lead = None
    if email_norm:
        lead = db.session.scalar(select(WebLead).where(WebLead.tenant_id == website.tenant_id,
                                                       WebLead.email_norm == email_norm))
    if lead is None and phone_norm:
        lead = db.session.scalar(select(WebLead).where(WebLead.tenant_id == website.tenant_id,
                                                       WebLead.phone_norm == phone_norm))
    now = utc_now()
    if lead is None:
        lead = WebLead(tenant_id=website.tenant_id, full_name=clean["full_name"], email=clean["email"],
                       email_norm=email_norm, phone=clean["phone"], phone_norm=phone_norm,
                       whatsapp=clean["whatsapp"], created_at=now, updated_at=now)
        db.session.add(lead)
    else:
        lead.full_name = clean["full_name"]
        lead.phone = clean["phone"] or lead.phone
        lead.whatsapp = clean["whatsapp"] or lead.whatsapp
        if email_norm and not lead.email_norm:
            lead.email, lead.email_norm = clean["email"], email_norm
        if phone_norm and not lead.phone_norm:
            lead.phone_norm = phone_norm
        lead.updated_at = now
    if clean["marketing_consent"]:
        lead.marketing_consent, lead.marketing_consent_at = True, now
    db.session.flush()
    folio = _next_folio(website)
    request = WebQuoteRequest(
        tenant_id=website.tenant_id, lead_id=lead.id, folio=folio, status="new",
        event_type=clean["event_type"], event_date=clean["event_date"], start_time=clean["start_time"],
        end_time=clean["end_time"], guests=clean["guests"], location=clean["location"], budget=clean["budget"],
        comments=clean["comments"], preferred_contact=clean["preferred_contact"],
        source=detect_source(data, utm, referrer_host), utm=utm,
        referrer_host=(referrer_host or None) and referrer_host[:120], privacy_accepted_at=now,
        privacy_hash=privacy_hash, dedupe_hash=fingerprint, created_at=now, updated_at=now)
    db.session.add(request)
    db.session.flush()
    for item, quantity in clean["items"]:
        db.session.add(WebQuoteRequestItem(request_id=request.id, tenant_id=website.tenant_id,
                                           catalog_item_id=item.id, name_snapshot=item.public_name,
                                           quantity=quantity))
    db.session.add(WebLeadActivity(tenant_id=website.tenant_id, request_id=request.id, kind="system",
                                   body="Solicitud recibida desde la página web.",
                                   data={"source": request.source}))
    bump_stat(website.tenant_id, "requests", request.source)
    queue_request_notifications(website, request, lead, content)
    return request, True


# ----------------------------------------------------------------------------
# Notificaciones
# ----------------------------------------------------------------------------

def _recipients(tenant_id, permission="website.requests"):
    rows = db.session.execute(select(User.id, User.email).join(Membership, Membership.user_id == User.id).join(
        RolePermission, RolePermission.role_id == Membership.role_id).join(
        Permission, Permission.id == RolePermission.permission_id).where(
        Membership.tenant_id == tenant_id, Membership.status == "active", User.is_active.is_(True),
        Permission.code == permission).distinct()).all()
    return rows


def notify(tenant_id, kind, title, body, link, dedupe_key, permission="website.requests"):
    created = 0
    for user_id, _ in _recipients(tenant_id, permission):
        exists = db.session.scalar(select(TenantNotification.id).where(
            TenantNotification.user_id == user_id, TenantNotification.dedupe_key == dedupe_key))
        if exists is None:
            db.session.add(TenantNotification(tenant_id=tenant_id, user_id=user_id, kind=kind, title=title[:200],
                                              body=(body or "")[:500], link=link, dedupe_key=dedupe_key))
            created += 1
    return created


def queue_email(tenant_id, recipient, subject, body, dedupe_key):
    if db.session.scalar(select(NotificationDelivery.id).where(NotificationDelivery.dedupe_key == dedupe_key)):
        return None
    delivery = NotificationDelivery(tenant_id=tenant_id, channel="email", recipient=recipient, subject=subject[:200],
                                    body=body, dedupe_key=dedupe_key, status="pending", next_attempt_at=utc_now())
    db.session.add(delivery)
    return delivery


def queue_request_notifications(website, request, lead, content):
    from app.branding import PRODUCT_NAME
    name = content["brand"]["business_name"]
    link = f"/website/requests/{request.id}"
    summary = " · ".join(x for x in (request.event_type, request.event_date and request.event_date.isoformat(),
                                     request.guests and f"{request.guests} invitados") if x)
    notify(website.tenant_id, "website.request_new", f"Nueva solicitud {request.folio}",
           f"{lead.full_name}{' · ' + summary if summary else ''}", link, f"request:{request.id}:new")
    prefs = content.get("notifications") or {}
    if prefs.get("email_enabled", True):
        emails = prefs.get("emails") or [e for _, e in _recipients(website.tenant_id)]
        base = current_app.config.get("FRONTEND_PUBLIC_URL", "").rstrip("/")
        for email in sorted(set(emails))[:5]:
            queue_email(website.tenant_id, email, f"Nueva solicitud de cotización {request.folio}",
                        f"Recibiste una solicitud desde tu página web.\n\nFolio: {request.folio}\n"
                        f"Nombre: {lead.full_name}\n{summary}\n\nAtiéndela en {PRODUCT_NAME}: {base}{link}",
                        f"request:{request.id}:company:{email}")
    if lead.email:
        queue_email(website.tenant_id, lead.email, f"Recibimos tu solicitud {request.folio} — {name}",
                    f"Hola {lead.full_name}:\n\n{name} recibió tu solicitud de cotización con folio {request.folio}. "
                    "Te contactarán pronto.\n\nLa disponibilidad de fechas y productos está sujeta a confirmación.",
                    f"request:{request.id}:prospect")


def send_pending_deliveries(limit=20):
    """Envía correos pendientes. Un fallo nunca afecta la solicitud: se reintenta con espera creciente."""
    from app.services.email_service import EmailDeliveryError, send_email
    now = utc_now()
    pending = db.session.scalars(select(NotificationDelivery).where(
        NotificationDelivery.status == "pending", NotificationDelivery.next_attempt_at <= now)
        .order_by(NotificationDelivery.id).limit(limit)).all()
    sent = 0
    for delivery in pending:
        delivery.attempts += 1
        try:
            send_email(to_email=delivery.recipient, subject=delivery.subject, text_body=delivery.body)
            delivery.status, delivery.sent_at, delivery.last_error = "sent", utc_now(), None
            sent += 1
        except (EmailDeliveryError, OSError, RuntimeError) as exc:
            delivery.last_error = str(exc)[:300]
            if delivery.attempts >= 5:
                delivery.status = "failed"
            else:
                delivery.next_attempt_at = utc_now() + timedelta(minutes=5 * (2 ** delivery.attempts))
        db.session.commit()
    return sent


def queue_reminders(now=None):
    """Recordatorios idempotentes: seguimientos que vencen hoy y solicitudes nuevas sin atender (24 h)."""
    now = now or utc_now()
    created = 0
    due = db.session.scalars(select(WebQuoteRequest).where(
        WebQuoteRequest.next_contact_at.is_not(None), WebQuoteRequest.next_contact_at <= now + timedelta(hours=24),
        WebQuoteRequest.status.notin_(("won", "lost", "cancelled")))).all()
    for r in due:
        created += notify(r.tenant_id, "website.followup_due", f"Seguimiento pendiente {r.folio}",
                          f"Próximo contacto: {r.next_contact_at:%d/%m %H:%M} UTC", f"/website/requests/{r.id}",
                          f"request:{r.id}:followup:{r.next_contact_at:%Y%m%d%H%M}")
    stale = db.session.scalars(select(WebQuoteRequest).where(
        WebQuoteRequest.status == "new", WebQuoteRequest.created_at <= now - timedelta(hours=24))).all()
    for r in stale:
        created += notify(r.tenant_id, "website.request_pending", f"Solicitud sin atender {r.folio}",
                          "Lleva más de 24 horas sin contacto.", f"/website/requests/{r.id}",
                          f"request:{r.id}:stale")
    db.session.commit()
    return created


# ----------------------------------------------------------------------------
# Estadísticas
# ----------------------------------------------------------------------------

def bump_stat(tenant_id, field, source=None):
    day = utc_now().date()
    stat = db.session.get(WebsiteDailyStat, (tenant_id, day))
    if stat is None:
        stat = WebsiteDailyStat(tenant_id=tenant_id, day=day, page_views=0, catalog_views=0, requests=0, sources={})
        db.session.add(stat)
    setattr(stat, field, (getattr(stat, field) or 0) + 1)
    if source and field == "page_views":
        sources = dict(stat.sources or {})
        sources[source] = sources.get(source, 0) + 1
        stat.sources = sources


def record_view(tenant_id, source):
    try:
        bump_stat(tenant_id, "page_views", source)
        db.session.commit()
    except Exception:  # noqa: BLE001 — la estadística nunca debe romper la página
        db.session.rollback()


def analytics(tenant_id, start, end):
    """Indicadores del periodo. Distingue importes cotizados, aceptados y cobrados."""
    from app.models.contract import Contract
    from app.models.contract_payment import ContractPayment
    from app.models.quote import Quote
    stats = db.session.scalars(select(WebsiteDailyStat).where(
        WebsiteDailyStat.tenant_id == tenant_id, WebsiteDailyStat.day >= start, WebsiteDailyStat.day <= end)).all()
    sources = {}
    for s in stats:
        for key, value in (s.sources or {}).items():
            sources[key] = sources.get(key, 0) + value
    from app.services.finance_service import _utc_bounds, tenant_zone
    lo, hi = _utc_bounds(start, end, tenant_zone(tenant_id))
    reqs = db.session.scalars(select(WebQuoteRequest).where(
        WebQuoteRequest.tenant_id == tenant_id, WebQuoteRequest.created_at >= lo,
        WebQuoteRequest.created_at < hi)).all()
    quote_ids = [r.quote_id for r in reqs if r.quote_id]
    quotes = db.session.scalars(select(Quote).where(Quote.id.in_(quote_ids), Quote.tenant_id == tenant_id)).all() \
        if quote_ids else []
    accepted = [q for q in quotes if q.status in ("accepted", "converted")]
    collected = Decimal("0")
    if quote_ids:
        collected = db.session.scalar(select(func.coalesce(func.sum(ContractPayment.amount), 0)).join(
            Contract, (Contract.id == ContractPayment.contract_id) & (Contract.tenant_id == ContractPayment.tenant_id)
        ).where(Contract.tenant_id == tenant_id, Contract.quote_id.in_(quote_ids),
                ContractPayment.status == "confirmed")) or Decimal("0")
    top = db.session.execute(select(WebQuoteRequestItem.name_snapshot, func.sum(WebQuoteRequestItem.quantity),
                                    func.count(WebQuoteRequestItem.id)).join(
        WebQuoteRequest, WebQuoteRequest.id == WebQuoteRequestItem.request_id).where(
        WebQuoteRequest.tenant_id == tenant_id, WebQuoteRequest.created_at >= lo, WebQuoteRequest.created_at < hi)
        .group_by(WebQuoteRequestItem.name_snapshot).order_by(func.count(WebQuoteRequestItem.id).desc()).limit(5)).all()
    total = len(reqs)
    by_status = {}
    for r in reqs:
        by_status[r.status] = by_status.get(r.status, 0) + 1
    return {
        "from": start.isoformat(), "to": end.isoformat(),
        "page_views": sum(s.page_views for s in stats), "requests": total,
        "pending": sum(by_status.get(k, 0) for k in ("new", "pending_contact")),
        "contacted": sum(1 for r in reqs if r.first_contact_at), "by_status": by_status,
        "clients": sum(1 for r in reqs if r.client_id), "events": sum(1 for r in reqs if r.event_id),
        "quotes": len(quotes), "quotes_accepted": len(accepted),
        "quoted_amount": _money(sum((Decimal(q.total) for q in quotes), Decimal("0"))),
        "accepted_amount": _money(sum((Decimal(q.total) for q in accepted), Decimal("0"))),
        "collected_amount": _money(collected),
        "conversion_rate": round(len(accepted) * 100 / total, 1) if total else 0.0,
        "top_items": [{"name": n, "quantity": int(q or 0), "requests": c} for n, q, c in top],
        "sources": dict(sorted(sources.items(), key=lambda kv: -kv[1])),
        "request_sources": {s: sum(1 for r in reqs if r.source == s) for s in {r.source for r in reqs}},
        "note": "Las visitas son conteos aproximados sin cookies. Cobrado = pagos confirmados de contratos "
                "originados en cotizaciones de la página web.",
    }
