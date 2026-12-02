"""WEB-01: API administrativa de «Mi página web», notificaciones y panel de plataforma.

- Empresa: la empresa se resuelve con ``tenant_permission`` (sesión + membresía).
  ``website.manage`` configura y publica; ``website.requests`` atiende solicitudes.
- Configurar, subir imágenes y publicar exige además el acceso Premium vigente (plan o acceso
  especial). Consultar y atender solicitudes existentes sigue permitido sin él (los datos se conservan).
"""
import io
from datetime import datetime, timedelta

from flask import Blueprint, Response, current_app, g, jsonify, request
from sqlalchemy import func, select

from app.extensions import db
from app.models import Tenant
from app.models.website import (
    TenantNotification, WebQuoteRequest, Website, WebsiteDailyStat, WebsiteMedia, utc_now,
)
from app.security import platform_permission, tenant_permission
from app.services import website_crm_service as crm
from app.services import website_service as web
from app.services.website_service import WebsiteError

bp = Blueprint("website", __name__)


def _error(exc):
    return jsonify(error=exc.code, **exc.extra), exc.status


def public_base():
    base = current_app.config.get("WEBSITE_PUBLIC_BASE_URL") or \
        (current_app.config.get("FRONTEND_PUBLIC_URL", "").rstrip("/") + "/e")
    return base.rstrip("/")


def public_url(website):
    return f"{public_base()}/{website.slug}"


def _website_payload(website):
    access = web.website_access(website.tenant_id, website)
    used_bytes, used_images = web.storage_used(website.tenant_id)
    limits = web.quota()
    return {
        "id": website.id, "slug": website.slug, "status": website.status, "template": website.template,
        "public_state": web.public_state(website), "public_url": public_url(website),
        "access": access, "content": website.draft,
        "has_unpublished_changes": website.status == "published" and website.draft != website.published,
        "published_at": website.published_at.isoformat() if website.published_at else None,
        "platform_suspended_reason": website.platform_suspended_reason,
        "storage": {"used_bytes": used_bytes, "used_images": used_images, "limit_bytes": limits["bytes"],
                    "limit_images": limits["images"]},
        "options": {"fonts": list(web.FONTS), "sections": [{"key": k, "label": web.SECTION_LABELS[k]}
                                                             for k in web.SECTION_KEYS]},
    }


def _site(create=True):
    return web.get_or_create(g.tenant_id, g.user.id, create=create)


def _managed():
    website = _site()
    web.require_access(g.tenant_id, website)
    return website


# ----------------------------------------------------------------------------
# Configuración y publicación
# ----------------------------------------------------------------------------

@bp.get("/website")
@tenant_permission("website.manage")
def get_website():
    access = web.website_access(g.tenant_id)
    website = _site(create=access["allowed"])
    if website is None:
        return jsonify(website=None, access=access), 200
    db.session.commit()
    return jsonify(website=_website_payload(website)), 200


@bp.patch("/website")
@tenant_permission("website.manage")
def update_website():
    try:
        website = _managed()
        web.update_settings(website, g.user.id, request.get_json(silent=True))
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(website=_website_payload(website)), 200


@bp.post("/website/publish")
@tenant_permission("website.manage")
def publish_website():
    try:
        website = _site()
        web.publish(website, g.user.id)
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(website=_website_payload(website)), 200


@bp.post("/website/unpublish")
@tenant_permission("website.manage")
def unpublish_website():
    website = _site()
    _, changed = web.unpublish(website, g.user.id)
    db.session.commit()
    return jsonify(website=_website_payload(website), changed=changed), 200


@bp.get("/website/preview")
@tenant_permission("website.manage")
def preview_website():
    website = _site()
    db.session.commit()
    tenant = db.session.get(Tenant, g.tenant_id)
    from app.api.public_site import render_site
    html = render_site(website, tenant, website.draft, preview=True)
    return Response(html, mimetype="text/html", headers={"Cache-Control": "no-store"})


@bp.get("/website/qr.<fmt>")
@tenant_permission("website.manage")
def website_qr(fmt):
    if fmt not in ("png", "svg"):
        return jsonify(error="invalid_format"), 404
    import segno
    website = _site()
    db.session.commit()
    source = request.args.get("source", "qr")
    url = public_url(website) + ("?utm_source=qr&utm_medium=print" if source == "qr" else "")
    qr = segno.make(url, error="m")
    buf = io.BytesIO()
    if fmt == "png":
        qr.save(buf, kind="png", scale=12, border=4, dark="#0F172A")
        mimetype = "image/png"
    else:
        qr.save(buf, kind="svg", scale=10, border=4, dark="#0F172A", xmldecl=False)
        mimetype = "image/svg+xml"
    return Response(buf.getvalue(), mimetype=mimetype, headers={
        "Content-Disposition": f'attachment; filename="qr-{website.slug}.{fmt}"', "Cache-Control": "no-store"})


# ----------------------------------------------------------------------------
# Imágenes
# ----------------------------------------------------------------------------

@bp.get("/website/media")
@tenant_permission("website.manage")
def list_media():
    query = select(WebsiteMedia).where(WebsiteMedia.tenant_id == g.tenant_id)
    kind = request.args.get("kind")
    if kind:
        query = query.where(WebsiteMedia.kind == kind[:10])
    rows = db.session.scalars(query.order_by(WebsiteMedia.sort_order, WebsiteMedia.id.desc())).all()
    return jsonify(items=[web.media_dict(m) for m in rows]), 200


@bp.post("/website/media")
@tenant_permission("website.manage")
def upload_media():
    file = request.files.get("file")
    if file is None:
        return jsonify(error="file_required"), 422
    try:
        website = _managed()
        media = web.save_image(g.tenant_id, g.user.id, file, request.form.get("kind", "gallery"))
        for key in ("caption", "category"):
            value = (request.form.get(key) or "").strip()
            if value:
                setattr(media, key, value[:200 if key == "caption" else 60])
        web._audit(g.user.id, "website.media_uploaded", website, {"media_id": media.id, "bytes": media.bytes_total})
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(media=web.media_dict(media)), 201


@bp.patch("/website/media/<int:media_id>")
@tenant_permission("website.manage")
def update_media(media_id):
    data = request.get_json(silent=True)
    media = db.session.scalar(select(WebsiteMedia).where(WebsiteMedia.id == media_id,
                                                         WebsiteMedia.tenant_id == g.tenant_id))
    if media is None:
        return jsonify(error="media_not_found"), 404
    if not isinstance(data, dict) or set(data) - {"caption", "category", "sort_order", "published"}:
        return jsonify(error="invalid_body"), 400
    for key, limit in (("caption", 200), ("category", 60)):
        if key in data:
            value = data[key]
            if value is not None and (not isinstance(value, str) or len(value) > limit):
                return jsonify(error="invalid_field", field=key), 422
            setattr(media, key, (value or "").strip() or None)
    if "sort_order" in data:
        if isinstance(data["sort_order"], bool) or not isinstance(data["sort_order"], int):
            return jsonify(error="invalid_field", field="sort_order"), 422
        media.sort_order = data["sort_order"]
    if "published" in data:
        if not isinstance(data["published"], bool):
            return jsonify(error="invalid_field", field="published"), 422
        media.published = data["published"]
    db.session.commit()
    return jsonify(media=web.media_dict(media)), 200


@bp.delete("/website/media/<int:media_id>")
@tenant_permission("website.manage")
def delete_media(media_id):
    website = _site()
    try:
        key = web.delete_media(website, g.user.id, media_id)
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    web.remove_files(g.tenant_id, key)
    return jsonify(deleted=True), 200


# ----------------------------------------------------------------------------
# Catálogo público y preguntas frecuentes
# ----------------------------------------------------------------------------

@bp.get("/website/catalog")
@tenant_permission("website.manage")
def get_catalog():
    return jsonify(items=web.list_items(g.tenant_id), sources=web.catalog_sources(g.tenant_id)), 200


@bp.post("/website/catalog")
@tenant_permission("website.manage")
def add_catalog_item():
    try:
        website = _managed()
        item = web.create_item(website, g.user.id, request.get_json(silent=True))
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(item=web.item_dict(item, web._media_map(g.tenant_id, item.media_ids or []))), 201


@bp.patch("/website/catalog/<int:item_id>")
@tenant_permission("website.manage")
def update_catalog_item(item_id):
    try:
        website = _managed()
        item = web.update_item(website, g.user.id, item_id, request.get_json(silent=True))
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(item=web.item_dict(item, web._media_map(g.tenant_id, item.media_ids or []))), 200


@bp.delete("/website/catalog/<int:item_id>")
@tenant_permission("website.manage")
def delete_catalog_item(item_id):
    try:
        web.delete_item(_site(), g.user.id, item_id)
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(deleted=True), 200


@bp.get("/website/faqs")
@tenant_permission("website.manage")
def list_faqs():
    from app.models.website import WebsiteFaq
    rows = db.session.scalars(select(WebsiteFaq).where(WebsiteFaq.tenant_id == g.tenant_id)
                              .order_by(WebsiteFaq.sort_order, WebsiteFaq.id)).all()
    return jsonify(items=[web.faq_dict(f) for f in rows]), 200


@bp.post("/website/faqs")
@tenant_permission("website.manage")
def create_faq():
    try:
        faq = web.save_faq(_managed(), request.get_json(silent=True))
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(faq=web.faq_dict(faq)), 201


@bp.patch("/website/faqs/<int:faq_id>")
@tenant_permission("website.manage")
def update_faq(faq_id):
    try:
        faq = web.save_faq(_managed(), request.get_json(silent=True), faq_id)
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(faq=web.faq_dict(faq)), 200


@bp.delete("/website/faqs/<int:faq_id>")
@tenant_permission("website.manage")
def delete_faq(faq_id):
    try:
        web.delete_faq(_site(), faq_id)
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(deleted=True), 200


# ----------------------------------------------------------------------------
# Estadísticas
# ----------------------------------------------------------------------------

@bp.get("/website/analytics")
@tenant_permission("website.manage")
def website_analytics():
    from app.services.finance_service import tenant_zone
    today = datetime.now(tenant_zone(g.tenant_id)).date()
    period = request.args.get("period", "30d")
    ranges = {"today": (today, today), "7d": (today - timedelta(days=6), today),
              "30d": (today - timedelta(days=29), today), "month": (today.replace(day=1), today)}
    if period == "custom":
        try:
            start = datetime.strptime(request.args.get("from", ""), "%Y-%m-%d").date()
            end = datetime.strptime(request.args.get("to", ""), "%Y-%m-%d").date()
        except ValueError:
            return jsonify(error="invalid_date"), 422
        if start > end or (end - start).days > 366:
            return jsonify(error="invalid_range"), 422
    elif period in ranges:
        start, end = ranges[period]
    else:
        return jsonify(error="invalid_period"), 422
    return jsonify(web.analytics(g.tenant_id, start, end)), 200


# ----------------------------------------------------------------------------
# Solicitudes y prospectos
# ----------------------------------------------------------------------------

@bp.get("/website/quote-requests")
@tenant_permission("website.requests")
def list_requests():
    try:
        args = dict(request.args)
        args["user_id"] = g.user.id
        return jsonify(crm.list_requests(g.tenant_id, args)), 200
    except (WebsiteError, ValueError) as exc:
        if isinstance(exc, WebsiteError):
            return _error(exc)
        return jsonify(error="invalid_page"), 422


@bp.get("/website/quote-requests/<int:request_id>")
@tenant_permission("website.requests")
def get_request(request_id):
    try:
        return jsonify(request=crm.request_detail(g.tenant_id, request_id)), 200
    except WebsiteError as exc:
        return _error(exc)


@bp.patch("/website/quote-requests/<int:request_id>")
@tenant_permission("website.requests")
def update_request(request_id):
    try:
        crm.update_request(g.tenant_id, g.user.id, request_id, request.get_json(silent=True))
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(request=crm.request_detail(g.tenant_id, request_id)), 200


@bp.post("/website/quote-requests/<int:request_id>/activities")
@tenant_permission("website.requests")
def add_activity(request_id):
    try:
        crm.add_activity(g.tenant_id, g.user.id, request_id, request.get_json(silent=True))
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(request=crm.request_detail(g.tenant_id, request_id)), 201


@bp.post("/website/quote-requests/<int:request_id>/convert-to-client")
@tenant_permission("clients.create")
def convert_to_client(request_id):
    if not g.membership or not _has(g.membership.role_id, "website.requests"):
        return jsonify(error="forbidden"), 403
    try:
        client, created = crm.convert_to_client(g.tenant_id, g.user.id, request_id, request.get_json(silent=True) or {})
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(client_id=client.id, created=created, request=crm.request_detail(g.tenant_id, request_id)), 200


@bp.post("/website/quote-requests/<int:request_id>/quote-draft")
@tenant_permission("quotes.create")
def quote_draft(request_id):
    """Prepara el borrador para el formulario de cotización existente (no crea la cotización)."""
    if not g.membership or not (_has(g.membership.role_id, "website.requests") and
                                _has(g.membership.role_id, "clients.create") and
                                _has(g.membership.role_id, "events.create")):
        return jsonify(error="forbidden"), 403
    try:
        draft = crm.quote_draft(g.tenant_id, g.user.id, request_id)
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(draft=draft), 200


def _has(role_id, code):
    from app.security import _role_allows
    return _role_allows(role_id, code)


# ----------------------------------------------------------------------------
# Notificaciones dentro de la aplicación (por usuario y empresa)
# ----------------------------------------------------------------------------

@bp.get("/notifications")
@tenant_permission("tenant.read")
def list_notifications():
    rows = db.session.scalars(select(TenantNotification).where(
        TenantNotification.tenant_id == g.tenant_id, TenantNotification.user_id == g.user.id)
        .order_by(TenantNotification.id.desc()).limit(30)).all()
    unread = db.session.scalar(select(func.count(TenantNotification.id)).where(
        TenantNotification.tenant_id == g.tenant_id, TenantNotification.user_id == g.user.id,
        TenantNotification.read_at.is_(None))) or 0
    return jsonify(unread=unread, items=[{
        "id": n.id, "kind": n.kind, "title": n.title, "body": n.body, "link": n.link,
        "read": n.read_at is not None, "created_at": n.created_at.isoformat()} for n in rows]), 200


@bp.post("/notifications/<int:notification_id>/read")
@tenant_permission("tenant.read")
def read_notification(notification_id):
    row = db.session.scalar(select(TenantNotification).where(
        TenantNotification.id == notification_id, TenantNotification.tenant_id == g.tenant_id,
        TenantNotification.user_id == g.user.id))
    if row is None:
        return jsonify(error="not_found"), 404
    row.read_at = row.read_at or utc_now()
    db.session.commit()
    return jsonify(read=True), 200


@bp.post("/notifications/read-all")
@tenant_permission("tenant.read")
def read_all_notifications():
    rows = db.session.scalars(select(TenantNotification).where(
        TenantNotification.tenant_id == g.tenant_id, TenantNotification.user_id == g.user.id,
        TenantNotification.read_at.is_(None))).all()
    now = utc_now()
    for row in rows:
        row.read_at = now
    db.session.commit()
    return jsonify(updated=len(rows)), 200


# ----------------------------------------------------------------------------
# Plataforma
# ----------------------------------------------------------------------------

def _platform_row(website, tenant, stats):
    used_bytes, used_images = web.storage_used(website.tenant_id)
    return {
        "tenant_id": tenant.id, "tenant_name": tenant.name, "slug": website.slug, "status": website.status,
        "public_state": web.public_state(website, tenant), "public_url": public_url(website),
        "access": web.website_access(website.tenant_id, website),
        "grant_until": website.grant_until.isoformat() if website.grant_until else None,
        "platform_suspended_reason": website.platform_suspended_reason,
        "storage_bytes": used_bytes, "images": used_images,
        "views_30d": stats.get(website.tenant_id, (0, 0))[0], "requests_30d": stats.get(website.tenant_id, (0, 0))[1],
        "published_at": website.published_at.isoformat() if website.published_at else None,
    }


@bp.get("/platform/websites")
@platform_permission("platform.orgs.manage")
def platform_websites():
    since = utc_now().date() - timedelta(days=29)
    stats = {t: (int(v or 0), int(r or 0)) for t, v, r in db.session.execute(select(
        WebsiteDailyStat.tenant_id, func.sum(WebsiteDailyStat.page_views), func.sum(WebsiteDailyStat.requests))
        .where(WebsiteDailyStat.day >= since).group_by(WebsiteDailyStat.tenant_id)).all()}
    rows = db.session.execute(select(Website, Tenant).join(Tenant, Tenant.id == Website.tenant_id)
                              .order_by(Website.id.desc())).all()
    items = [_platform_row(w, t, stats) for w, t in rows]
    summary = {
        "websites": len(items), "published": sum(1 for i in items if i["public_state"] == "published"),
        "suspended": sum(1 for i in items if i["public_state"].startswith("suspended")),
        "storage_bytes": sum(i["storage_bytes"] for i in items),
        "views_30d": sum(i["views_30d"] for i in items), "requests_30d": sum(i["requests_30d"] for i in items),
        "total_requests": db.session.scalar(select(func.count(WebQuoteRequest.id))) or 0,
    }
    return jsonify(items=items, summary=summary), 200


def _platform_site(tenant_id):
    website = db.session.scalar(select(Website).where(Website.tenant_id == tenant_id).with_for_update())
    if website is None:
        if db.session.get(Tenant, tenant_id) is None:
            raise WebsiteError("organization_not_found", 404)
        website = web.get_or_create(tenant_id, None)
    return website


def _reason(body, required=True):
    reason = (body or {}).get("reason")
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise WebsiteError("reason_required", 422)
    return reason.strip()


@bp.post("/platform/websites/<int:tenant_id>/suspend")
@platform_permission("platform.orgs.manage")
def platform_suspend(tenant_id):
    try:
        reason = _reason(request.get_json(silent=True))
        website = _platform_site(tenant_id)
        website.platform_suspended_at, website.platform_suspended_reason = utc_now(), reason
        web._audit(g.user.id, "website.platform_suspended", website, {"reason": reason})
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(suspended=True), 200


@bp.post("/platform/websites/<int:tenant_id>/reactivate")
@platform_permission("platform.orgs.manage")
def platform_reactivate(tenant_id):
    try:
        reason = _reason(request.get_json(silent=True))
        website = _platform_site(tenant_id)
        website.platform_suspended_at = website.platform_suspended_reason = None
        web._audit(g.user.id, "website.platform_reactivated", website, {"reason": reason})
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(suspended=False), 200


@bp.post("/platform/websites/<int:tenant_id>/grant")
@platform_permission("platform.plans.manage")
def platform_grant(tenant_id):
    """Acceso comercial especial (sin cambiar el plan ni los precios)."""
    body = request.get_json(silent=True) or {}
    days = body.get("days")
    try:
        reason = _reason(body)
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 366:
            raise WebsiteError("invalid_days", 422)
        website = _platform_site(tenant_id)
        website.grant_until = utc_now() + timedelta(days=days)
        website.grant_reason, website.grant_by = reason, g.user.id
        web._audit(g.user.id, "website.access_granted", website, {"days": days, "reason": reason})
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(grant_until=website.grant_until.isoformat()), 200


@bp.post("/platform/websites/<int:tenant_id>/revoke-grant")
@platform_permission("platform.plans.manage")
def platform_revoke_grant(tenant_id):
    try:
        reason = _reason(request.get_json(silent=True))
        website = _platform_site(tenant_id)
        website.grant_until = None
        web._audit(g.user.id, "website.access_revoked", website, {"reason": reason})
        db.session.commit()
    except WebsiteError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(grant_until=None), 200
