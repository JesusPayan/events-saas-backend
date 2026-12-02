"""WEB-01: páginas públicas de las empresas, generadas en el servidor (HTML completo para SEO).

Rutas:
- ``/e/<slug>``: en cualquier host (demo y dominio principal).
- ``/<slug>``: solo en el host público dedicado (``WEBSITE_PUBLIC_HOST``, p. ej. eventos.easiacc.com).
- ``/web-media/<tenant>/<archivo>.webp`` y ``/web-assets/<archivo>``: imágenes y recursos estáticos.
- ``/api/v1/public/websites/<slug>`` (+ ``/catalog`` y ``/quote-requests``): API pública JSON.

La empresa se resuelve SOLO por el slug en el servidor; nunca por datos del visitante.
"""
import re
import time
from pathlib import Path
from urllib.parse import urlparse

from flask import (
    Blueprint, Response, abort, current_app, jsonify, redirect, render_template, request, send_file,
)
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import select

from app.extensions import db, limiter
from app.models import Tenant
from app.models.website import Website
from app.services import website_service as web
from app.services.website_service import WebsiteError

bp = Blueprint("public_site", __name__)

_MEDIA_RE = re.compile(r"[0-9a-f]{32}_(lg|md|sm)\.webp")
_ASSETS = {"site.css": "text/css", "site.js": "application/javascript"}
_ASSET_DIR = Path(__file__).resolve().parent.parent / "web_assets"
SOURCE_LABELS = {"landing": "Página web"}


def _public_host():
    return (current_app.config.get("WEBSITE_PUBLIC_HOST") or "").lower()


def _on_public_host():
    host = (request.host or "").split(":")[0].lower()
    return bool(_public_host()) and host == _public_host()


def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="web-quote-form")


def form_token(slug):
    return _serializer().dumps({"s": slug, "t": int(time.time())})


def check_form_token(slug, token):
    """Token firmado: liga el envío a la página y exige un tiempo mínimo de llenado (anti-bots)."""
    try:
        data = _serializer().loads(token or "", max_age=4 * 3600)
    except (BadSignature, SignatureExpired):
        raise WebsiteError("form_expired", 400)
    if data.get("s") != slug:
        raise WebsiteError("form_expired", 400)
    if time.time() - int(data.get("t", 0)) < int(current_app.config.get("WEBSITE_MIN_FILL_SECONDS", 3)):
        raise WebsiteError("too_fast", 429)


def _turnstile_ok(token):
    secret = current_app.config.get("TURNSTILE_SECRET_KEY")
    if not secret:
        return True
    import requests
    try:
        result = requests.post("https://challenges.cloudflare.com/turnstile/v0/siteverify",
                               data={"secret": secret, "response": token or "", "remoteip": request.remote_addr},
                               timeout=5).json()
    except (requests.RequestException, ValueError):
        return False
    return bool(result.get("success"))


def _csp():
    cf = " https://challenges.cloudflare.com" if current_app.config.get("TURNSTILE_SITE_KEY") else ""
    frame = f"frame-src{cf}" if cf else "frame-src 'none'"
    return ("default-src 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            f"script-src 'self'{cf}; connect-src 'self'; form-action 'self'; base-uri 'none'; "
            f"{frame}; frame-ancestors 'none'; manifest-src 'self'")


def _site_by_slug(slug):
    if not isinstance(slug, str) or len(slug) > 60:
        return None, None
    row = db.session.execute(select(Website, Tenant).join(Tenant, Tenant.id == Website.tenant_id)
                             .where(Website.slug == slug.lower())).first()
    return (row[0], row[1]) if row else (None, None)


def _not_available(state):
    html = render_template("website/unavailable.html", state=state)
    return Response(html, status=404, mimetype="text/html",
                    headers={"X-Robots-Tag": "noindex", "Cache-Control": "no-store", "Content-Security-Policy": _csp()})


def base_path(slug):
    return f"/{slug}" if _on_public_host() else f"/e/{slug}"


def render_site(website, tenant, content, *, preview=False, form_state=None):
    data = web.public_payload(website, content)
    base = current_app.config.get("WEBSITE_PUBLIC_BASE_URL") or \
        (current_app.config.get("FRONTEND_PUBLIC_URL", "").rstrip("/") + "/e")
    canonical = f"{base.rstrip('/')}/{website.slug}"
    parsed = urlparse(canonical)
    origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.netloc else ""
    return render_template(
        "website/classic.html", site=data, preview=preview, canonical=canonical,
        form_token=form_token(website.slug), action=None if preview else f"{base_path(website.slug)}/solicitud",
        form=form_state or {}, turnstile_site_key=current_app.config.get("TURNSTILE_SITE_KEY"),
        powered_url="https://easiacc.com", year=time.gmtime().tm_year,
        schema=_schema(data, canonical), origin=origin)


def _schema(data, canonical):
    """Datos estructurados Schema.org (LocalBusiness) con solo información pública."""
    import json
    contact = data["contact"]
    node = {"@context": "https://schema.org", "@type": "LocalBusiness", "name": data["brand"]["business_name"],
            "url": canonical}
    if data["seo"].get("description"):
        node["description"] = data["seo"]["description"]
    if data["seo"].get("image"):
        parsed = urlparse(canonical)
        node["image"] = f"{parsed.scheme}://{parsed.netloc}{data['seo']['image']}" if parsed.netloc \
            else data["seo"]["image"]
    if contact.get("phone"):
        node["telephone"] = contact["phone"]
    if contact.get("email"):
        node["email"] = contact["email"]
    if contact.get("address"):
        node["address"] = contact["address"]
    if data["social"]:
        node["sameAs"] = list(data["social"].values())
    # Evita cerrar la etiqueta <script> desde el contenido.
    return json.dumps(node, ensure_ascii=False).replace("</", "<\\/")


def _detect_source():
    return web.detect_source(request.args, web._utm(request.args), _referrer_host())


def _referrer_host():
    ref = request.headers.get("Referer") or ""
    host = (urlparse(ref).hostname or "").lower()
    own = (request.host or "").split(":")[0].lower()
    return host[:120] if host and host != own else None


def _is_bot():
    agent = (request.headers.get("User-Agent") or "").lower()
    return any(w in agent for w in ("bot", "crawler", "spider", "preview", "facebookexternalhit", "whatsapp"))


def _page(slug, form_state=None, status=200):
    website, tenant = _site_by_slug(slug)
    if website is None:
        return _not_available("not_found")
    state = web.public_state(website, tenant)
    if state != "published":
        return _not_available(state)
    if request.method == "GET" and not _is_bot():
        web.record_view(website.tenant_id, _detect_source())
    html = render_site(website, tenant, website.published, form_state=form_state)
    return Response(html, status=status, mimetype="text/html", headers={
        "Content-Security-Policy": _csp(), "Cache-Control": "no-cache", "X-Frame-Options": "DENY"})


# ----------------------------------------------------------------------------
# Páginas HTML
# ----------------------------------------------------------------------------

@bp.get("/e/<slug>")
@limiter.limit(lambda: current_app.config.get("RATELIMIT_WEBSITE_PAGE", "120 per minute"))
def page_by_path(slug):
    return _page(slug)


@bp.get("/<slug>")
@limiter.limit(lambda: current_app.config.get("RATELIMIT_WEBSITE_PAGE", "120 per minute"))
def page_by_host(slug):
    if not _on_public_host():
        abort(404)
    return _page(slug)


@bp.get("/")
def public_root():
    if not _on_public_host():
        abort(404)
    return redirect("https://easiacc.com", code=302)


def _submit_form(slug):
    website, tenant = _site_by_slug(slug)
    if website is None or web.public_state(website, tenant) != "published":
        return _not_available("not_found" if website is None else web.public_state(website, tenant))
    form = request.form
    if not (website.published or {}).get("quotes", {}).get("enabled"):
        return _page(slug, {"error": "Las solicitudes en línea no están disponibles."}, 400)
    # Trampa para bots: un campo invisible que las personas no llenan.
    if form.get("company_url"):
        return _page(slug, {"ok": True, "folio": None})
    items = []
    for key, value in form.items():
        if key.startswith("qty_") and value.strip():
            try:
                quantity = int(value)
            except ValueError:
                continue
            if quantity > 0:
                items.append({"id": key[4:], "quantity": quantity})
    payload = {k: form.get(k) for k in ("full_name", "email", "phone", "whatsapp", "event_type", "event_date",
                                        "start_time", "end_time", "guests", "location", "budget", "comments",
                                        "preferred_contact", "privacy_accepted", "marketing_consent",
                                        "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
                                        "source")}
    payload["items"] = items
    try:
        check_form_token(slug, form.get("form_token"))
        if not _turnstile_ok(form.get("cf-turnstile-response")):
            raise WebsiteError("captcha_failed", 400)
        req, _ = web.create_public_request(website, payload, referrer_host=_referrer_host())
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _page(slug, {"error": FORM_ERRORS.get(exc.code, "Revisa los datos del formulario."),
                            "field": exc.extra.get("field"), "values": payload}, 422)
    web.send_pending_deliveries(limit=5)
    return _page(slug, {"ok": True, "folio": req.folio})


FORM_ERRORS = {
    "required": "Completa los campos obligatorios.", "invalid_field": "Revisa los datos marcados.",
    "contact_required": "Escribe al menos un medio de contacto (correo, teléfono o WhatsApp).",
    "privacy_required": "Debes aceptar el aviso de privacidad para enviar tu solicitud.",
    "invalid_event_date": "La fecha del evento debe ser futura.", "item_unavailable": "Un producto ya no está disponible.",
    "invalid_quantity": "Revisa las cantidades solicitadas.", "form_expired": "El formulario expiró; recarga la página.",
    "too_fast": "Espera unos segundos e intenta de nuevo.", "captcha_failed": "No pudimos verificar que no eres un robot.",
}


@bp.post("/e/<slug>/solicitud")
@limiter.limit(lambda: current_app.config.get("RATELIMIT_WEBSITE_REQUEST", "5 per minute;20 per hour"))
@limiter.limit(lambda: current_app.config.get("RATELIMIT_WEBSITE_REQUEST_TENANT", "200 per day"),
               key_func=lambda: "web-req:" + (request.view_args or {}).get("slug", ""))
def submit_by_path(slug):
    return _submit_form(slug)


@bp.post("/<slug>/solicitud")
@limiter.limit(lambda: current_app.config.get("RATELIMIT_WEBSITE_REQUEST", "5 per minute;20 per hour"))
@limiter.limit(lambda: current_app.config.get("RATELIMIT_WEBSITE_REQUEST_TENANT", "200 per day"),
               key_func=lambda: "web-req:" + (request.view_args or {}).get("slug", ""))
def submit_by_host(slug):
    if not _on_public_host():
        abort(404)
    return _submit_form(slug)


# ----------------------------------------------------------------------------
# Imágenes, recursos, sitemap y robots
# ----------------------------------------------------------------------------

@bp.get("/web-media/<int:tenant_id>/<name>")
def web_media(tenant_id, name):
    if not _MEDIA_RE.fullmatch(name):
        abort(404)
    path = web.media_root() / str(tenant_id) / name
    if not path.is_file():
        abort(404)
    response = send_file(path, mimetype="image/webp", max_age=31536000)
    response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


@bp.get("/web-assets/<name>")
def web_assets(name):
    if name not in _ASSETS:
        abort(404)
    response = send_file(_ASSET_DIR / name, mimetype=_ASSETS[name], max_age=3600)
    return response


@bp.get("/robots.txt")
def robots():
    if not _on_public_host():
        abort(404)
    body = f"User-agent: *\nAllow: /\nSitemap: https://{_public_host()}/sitemap.xml\n"
    return Response(body, mimetype="text/plain")


@bp.get("/sitemap.xml")
def sitemap():
    if not _on_public_host():
        abort(404)
    return _sitemap(f"https://{_public_host()}")


@bp.get("/e-sitemap.xml")
def sitemap_path():
    base = current_app.config.get("FRONTEND_PUBLIC_URL", "").rstrip("/") + "/e"
    return _sitemap(base)


def _sitemap(base):
    from xml.sax.saxutils import escape
    rows = db.session.execute(select(Website, Tenant).join(Tenant, Tenant.id == Website.tenant_id)
                              .where(Website.status == "published")).all()
    urls = []
    for website, tenant in rows:
        if web.public_state(website, tenant) == "published":
            lastmod = (website.published_at or website.updated_at).date().isoformat()
            urls.append(f"<url><loc>{escape(base)}/{escape(website.slug)}</loc><lastmod>{lastmod}</lastmod></url>")
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
           + "".join(urls) + "</urlset>")
    return Response(xml, mimetype="application/xml")


# ----------------------------------------------------------------------------
# API pública JSON
# ----------------------------------------------------------------------------

def _published_or_404(slug):
    website, tenant = _site_by_slug(slug)
    if website is None or web.public_state(website, tenant) != "published":
        return None
    return website


@bp.get("/api/v1/public/websites/<slug>")
@limiter.limit(lambda: current_app.config.get("RATELIMIT_WEBSITE_PAGE", "120 per minute"))
def public_website(slug):
    website = _published_or_404(slug)
    if website is None:
        return jsonify(error="not_found"), 404
    data = web.public_payload(website, website.published)
    data["form_token"] = form_token(website.slug)
    return jsonify(data), 200


@bp.get("/api/v1/public/websites/<slug>/catalog")
@limiter.limit(lambda: current_app.config.get("RATELIMIT_WEBSITE_PAGE", "120 per minute"))
def public_catalog(slug):
    website = _published_or_404(slug)
    if website is None:
        return jsonify(error="not_found"), 404
    items = web.list_items(website.tenant_id, public=True)
    category = request.args.get("category")
    search = (request.args.get("search") or "").strip().lower()[:80]
    if category:
        items = [i for i in items if i["category"] == category]
    if search:
        items = [i for i in items if search in (i["name"] or "").lower() or search in (i["description"] or "").lower()]
    return jsonify(items=items), 200


@bp.post("/api/v1/public/websites/<slug>/quote-requests")
@limiter.limit(lambda: current_app.config.get("RATELIMIT_WEBSITE_REQUEST", "5 per minute;20 per hour"))
@limiter.limit(lambda: current_app.config.get("RATELIMIT_WEBSITE_REQUEST_TENANT", "200 per day"),
               key_func=lambda: "web-req:" + (request.view_args or {}).get("slug", ""))
def public_quote_request(slug):
    website = _published_or_404(slug)
    if website is None:
        return jsonify(error="not_found"), 404
    if not (website.published or {}).get("quotes", {}).get("enabled"):
        return jsonify(error="quotes_disabled"), 403
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="invalid_body"), 400
    if data.get("company_url"):
        return jsonify(received=True), 201
    try:
        check_form_token(website.slug, data.get("form_token"))
        if not _turnstile_ok(data.get("captcha_token")):
            raise WebsiteError("captcha_failed", 400)
        req, created = web.create_public_request(website, data, referrer_host=_referrer_host())
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return jsonify(error=exc.code, **exc.extra), exc.status
    web.send_pending_deliveries(limit=5)
    return jsonify(received=True, folio=req.folio, duplicate=not created,
                   message="Recibimos tu solicitud. La disponibilidad está sujeta a confirmación."), 201
