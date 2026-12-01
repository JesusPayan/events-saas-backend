"""WEB-01 (EasiAcc Web): página pública, catálogo, imágenes, solicitudes, prospectos y plataforma."""
import io
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from PIL import Image
from sqlalchemy import func, select

from app.extensions import db
from app.models.billing import BillingPlan, BillingPlanEntitlement, BillingPlanPrice, TenantSubscription
from app.models.event import Event
from app.models.inventory_item import InventoryItem
from app.models.inventory_reservation import InventoryReservation
from app.models.website import (
    NotificationDelivery, TenantNotification, WebLead, WebQuoteRequest,
)
from app.services.catalog_service import seed_categories
from tests.test_identity import client  # noqa: F401
from tests.test_roles_catalog import audit_actions, categories, grant, login, make_owner, owner

FUTURE = (datetime.now(timezone.utc).date() + timedelta(days=60)).isoformat()


@pytest.fixture
def app_client(client):
    client.application.config["WEBSITE_MIN_FILL_SECONDS"] = 0
    with client.application.app_context():
        seed_categories()
    return client


def premium(client, tenant_id, plan_code="enterprise", website=1):
    """Suscripción vigente al plan indicado con el derecho ``website``."""
    with client.application.app_context():
        plan = db.session.scalar(select(BillingPlan).where(BillingPlan.code == plan_code))
        if plan is None:
            plan = BillingPlan(code=plan_code, name=plan_code.title(), active=True)
            db.session.add(plan)
            db.session.flush()
            db.session.add(BillingPlanEntitlement(plan_id=plan.id, feature_code="website", limit_value=website))
            db.session.add(BillingPlanPrice(plan_id=plan.id, currency="MXN", billing_interval="month",
                                            amount=Decimal("1499.00"), active=True))
            db.session.flush()
        price = db.session.scalar(select(BillingPlanPrice).where(BillingPlanPrice.plan_id == plan.id))
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        sub = TenantSubscription(tenant_id=tenant_id, plan_price_id=price.id, status="active",
                                 current_period_start=now - timedelta(days=1),
                                 current_period_end=now + timedelta(days=29), created_at=now)
        db.session.add(sub)
        db.session.commit()
        return sub.id


def company(client, email, slug, *, paid=True):
    tenant_id, h = owner(client, email, slug)
    if paid:
        premium(client, tenant_id)
    return tenant_id, h


def complete(client, h, **content):
    body = {"content": {
        "brand": {"business_name": "Eventos Premier", "tagline": "Bodas y XV años"},
        "hero": {"title": "Hacemos tu evento inolvidable", "subtitle": "Mobiliario y decoración en Mazatlán"},
        "contact": {"phone": "669 123 4567", "whatsapp": "+52 669 123 4567", "email": "hola@premier.test"},
        "legal": {"privacy_notice": "Eventos Premier usa tus datos solo para cotizar tu evento."},
        **content}}
    r = client.patch("/api/v1/website", json=body, headers=h)
    assert r.status_code == 200, r.json
    return r.json["website"]


def published(client, h, **content):
    site = complete(client, h, **content)
    r = client.post("/api/v1/website/publish", headers=h)
    assert r.status_code == 200, r.json
    return r.json["website"] if site else site


def png(size=(1200, 900), color=(200, 30, 60), with_gps=False):
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    if with_gps:
        exif = Image.Exif()
        exif[0x8825] = {1: "N", 2: (23.0, 13.0, 0.0)}
        exif[0x010F] = "CamaraSecreta"
        img.save(buf, "JPEG", exif=exif)
    else:
        img.save(buf, "PNG")
    buf.seek(0)
    return buf


def offer(client, h, name="Mesa imperial", price="350.00"):
    cats = categories(client, h)
    r = client.post("/api/v1/catalog/offers", json={
        "name": name, "category_id": cats["renta-de-mobiliario"], "pricing_mode": "unit", "unit_price": price,
        "fulfillment_type": "manual", "status": "published"}, headers=h)
    assert r.status_code == 201, r.json
    return r.json["offer"]["id"]


def publish_item(client, h, offer_id, **extra):
    r = client.post("/api/v1/website/catalog", json={
        "source_type": "offer", "offer_id": offer_id, "public_name": "Mesa imperial", "public_price": "420.00",
        "price_prefix": "Desde", "unit_label": "por mesa", "published": True, "max_quantity": 20, **extra}, headers=h)
    assert r.status_code == 201, r.json
    return r.json["item"]["id"]


def token(client, slug):
    r = client.get(f"/api/v1/public/websites/{slug}")
    assert r.status_code == 200, r.json
    return r.json["form_token"]


def send(client, slug, **data):
    body = {"full_name": "Ana López", "email": "ana@cliente.test", "phone": "6691112233", "event_type": "Boda",
            "event_date": FUTURE, "guests": 150, "privacy_accepted": True, "form_token": token(client, slug), **data}
    return client.post(f"/api/v1/public/websites/{slug}/quote-requests", json=body)


def setup_site(client, email="premier@example.test", slug="premier"):
    tenant_id, h = company(client, email, slug)
    site = published(client, h)
    item_id = publish_item(client, h, offer(client, h))
    return tenant_id, h, site["slug"], item_id


# ----------------------------------------------------------------------------
# Acceso Premium, publicación y página pública
# ----------------------------------------------------------------------------

def test_premium_company_creates_and_publishes_page_without_auth_access(app_client):
    tenant_id, h = company(app_client, "web-a@example.test", "web-a")
    site = app_client.get("/api/v1/website", headers=h).json["website"]
    assert site["slug"] == "web-a" and site["status"] == "draft" and site["access"]["via"] == "plan"
    # Publicar exige datos mínimos (nombre, un contacto y aviso de privacidad si hay formulario).
    incomplete = app_client.post("/api/v1/website/publish", headers=h)
    assert incomplete.status_code == 422 and "contact" in incomplete.json["missing"]
    assert app_client.get("/e/web-a").status_code == 404           # borrador: no visible
    published(app_client, h)
    page = app_client.get("/e/web-a")
    assert page.status_code == 200 and "Eventos Premier" in page.get_data(as_text=True)
    html = page.get_data(as_text=True)
    assert 'rel="canonical"' in html and 'og:title' in html and '"@type": "LocalBusiness"' in html
    assert "Powered by EasiAcc" in html and "noindex" not in html
    assert "default-src 'none'" in page.headers["Content-Security-Policy"]
    assert "website.published" in audit_actions(app_client, tenant_id)
    # Despublicar: la página deja de verse (y no se indexa).
    assert app_client.post("/api/v1/website/unpublish", headers=h).json["changed"] is True
    gone = app_client.get("/e/web-a")
    assert gone.status_code == 404 and gone.headers["X-Robots-Tag"] == "noindex"


def test_company_without_premium_cannot_configure_or_publish(app_client):
    tenant_id, h = company(app_client, "web-free@example.test", "web-free", paid=False)
    r = app_client.get("/api/v1/website", headers=h).json
    assert r["website"] is None and r["access"]["allowed"] is False
    for method, url, body in (("patch", "/api/v1/website", {"slug": "x-y-z"}), ("post", "/api/v1/website/publish", None),
                              ("post", "/api/v1/website/faqs", {"question": "¿Qué?", "answer": "Esto"})):
        resp = getattr(app_client, method)(url, json=body, headers=h)
        assert resp.status_code == 403 and resp.json["error"] == "plan_upgrade_required", url
    # Un plan inferior con el derecho en 0 tampoco habilita.
    premium(app_client, tenant_id, plan_code="professional", website=0)
    assert app_client.post("/api/v1/website/publish", headers=h).status_code == 403


def test_slug_rules_and_content_validation(app_client):
    _, h_a = company(app_client, "slug-a@example.test", "slug-a")
    _, h_b = company(app_client, "slug-b@example.test", "slug-b")
    app_client.get("/api/v1/website", headers=h_a)
    app_client.get("/api/v1/website", headers=h_b)
    assert app_client.patch("/api/v1/website", json={"slug": "salon-los-arcos"}, headers=h_a).status_code == 200
    taken = app_client.patch("/api/v1/website", json={"slug": "salon-los-arcos"}, headers=h_b)
    assert taken.status_code == 409 and taken.json["error"] == "slug_taken"
    assert app_client.patch("/api/v1/website", json={"slug": "api"}, headers=h_b).json["error"] == "slug_reserved"
    for bad in ("Con Espacios", "-x", "a", "x" * 61, "dos--guiones"):
        assert app_client.patch("/api/v1/website", json={"slug": bad}, headers=h_b).status_code == 422, bad
    for content, field in ((({"social": {"facebook": "javascript:alert(1)"}}), "social.facebook"),
                           ({"social": {"instagram": "https://evil.test/x"}}, "social.instagram"),
                           ({"brand": {"primary_color": "red"}}, "brand.primary_color"),
                           ({"brand": {"font": "Comic"}}, "brand.font"),
                           ({"brand": {"logo": 999999}}, "brand.logo"),
                           ({"contact": {"map_url": "http://maps.google.com"}}, "contact.map_url"),
                           ({"hacker": {"x": 1}}, "hacker")):
        r = app_client.patch("/api/v1/website", json={"content": content}, headers=h_b)
        assert r.status_code == 422 and r.json["field"] == field, (content, r.json)


def test_public_page_escapes_content_and_exposes_only_public_fields(app_client):
    _, h = company(app_client, "xss@example.test", "xss")
    published(app_client, h, brand={"business_name": "<script>alert(1)</script>Fiestas"},
              about={"text": "<img src=x onerror=alert(1)>Somos expertos"})
    oid = offer(app_client, h, price="350.00")
    publish_item(app_client, h, oid)
    hidden = app_client.post("/api/v1/website/catalog", json={
        "source_type": "offer", "offer_id": offer(app_client, h, "Silla privada"), "public_name": "Silla privada",
        "published": False}, headers=h)
    assert hidden.status_code == 201
    html = app_client.get("/e/xss").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    assert "<img src=x" not in html and "Silla privada" not in html
    data = app_client.get("/api/v1/public/websites/xss").json
    item = data["catalog"][0]
    assert set(item) == {"id", "name", "description", "category", "price", "price_prefix", "unit", "images",
                         "is_package", "includes", "featured", "quotable", "max_quantity"}
    assert item["price"] == "420.00" and "350" not in str(data)          # nunca el precio interno
    assert "tenant_id" not in str(data) and "offer_id" not in str(data)


# ----------------------------------------------------------------------------
# Catálogo e imágenes
# ----------------------------------------------------------------------------

def test_catalog_reuses_offers_and_inventory_without_crossing_companies(app_client):
    tenant_a, h_a = company(app_client, "cat-a@example.test", "cat-a")
    _, h_b = company(app_client, "cat-b@example.test", "cat-b")
    app_client.get("/api/v1/website", headers=h_a)
    app_client.get("/api/v1/website", headers=h_b)
    oid = offer(app_client, h_a)
    with app_client.application.app_context():
        item = InventoryItem(tenant_id=tenant_a, sku="SILLA-01", name="Silla Tiffany", quantity_total=200,
                             rental_price=Decimal("45.00"), replacement_cost=Decimal("900.00"))
        db.session.add(item)
        db.session.commit()
        inv_id = item.id
    sources = app_client.get("/api/v1/website/catalog", headers=h_a).json["sources"]
    assert {o["id"] for o in sources["offers"]} == {oid} and {i["id"] for i in sources["inventory"]} == {inv_id}
    assert "replacement_cost" not in str(sources)
    assert app_client.post("/api/v1/website/catalog", json={"source_type": "inventory", "inventory_item_id": inv_id,
                                                            "public_name": "Silla Tiffany", "published": True},
                           headers=h_a).status_code == 201
    dup = app_client.post("/api/v1/website/catalog", json={"source_type": "inventory", "inventory_item_id": inv_id,
                                                           "public_name": "Otra"}, headers=h_a)
    assert dup.status_code == 409
    # La empresa B no puede publicar ofertas ni artículos de A.
    for body in ({"source_type": "offer", "offer_id": oid, "public_name": "Robada"},
                 {"source_type": "inventory", "inventory_item_id": inv_id, "public_name": "Robada"}):
        assert app_client.post("/api/v1/website/catalog", json=body, headers=h_b).status_code == 404
    items_a = app_client.get("/api/v1/website/catalog", headers=h_a).json["items"]
    assert app_client.patch(f"/api/v1/website/catalog/{items_a[0]['id']}", json={"published": False},
                            headers=h_b).status_code == 404
    bad = app_client.post("/api/v1/website/catalog", json={"source_type": "offer", "offer_id": oid,
                                                           "public_name": "X", "public_price": "-1"}, headers=h_a)
    assert bad.status_code == 422


def test_image_upload_validates_content_strips_metadata_and_enforces_quota(app_client, tmp_path):
    tenant_id, h = company(app_client, "img@example.test", "img")
    app_client.get("/api/v1/website", headers=h)
    up = app_client.post("/api/v1/website/media", data={"file": (png(with_gps=True), "foto.jpg"), "kind": "gallery",
                                                        "caption": "Boda en la playa"},
                         headers=h, content_type="multipart/form-data")
    assert up.status_code == 201, up.json
    media = up.json["media"]
    assert media["url"].endswith("_md.webp") and media["width"] == 1200
    served = app_client.get(media["url_lg"])
    assert served.status_code == 200 and served.mimetype == "image/webp"
    assert "immutable" in served.headers["Cache-Control"]
    stored = Image.open(io.BytesIO(served.data))
    assert stored.format == "WEBP" and not stored.getexif()                # sin metadatos (GPS, cámara)
    assert b"CamaraSecreta" not in served.data
    fake = app_client.post("/api/v1/website/media", data={"file": (io.BytesIO(b"<?php echo 1; ?>"), "x.png")},
                           headers=h, content_type="multipart/form-data")
    assert fake.status_code == 415
    # Imagen en uso no se puede borrar; sin uso, sí.
    complete(app_client, h, brand={"cover": media["id"]})
    assert app_client.delete(f"/api/v1/website/media/{media['id']}", headers=h).status_code == 409
    complete(app_client, h, brand={"cover": None})
    assert app_client.delete(f"/api/v1/website/media/{media['id']}", headers=h).status_code == 200
    assert app_client.get(media["url_lg"]).status_code == 404
    app_client.application.config["WEBSITE_MAX_IMAGES"] = 1
    assert app_client.post("/api/v1/website/media", data={"file": (png(), "a.png")}, headers=h,
                           content_type="multipart/form-data").status_code == 201
    over = app_client.post("/api/v1/website/media", data={"file": (png(), "b.png")}, headers=h,
                           content_type="multipart/form-data")
    assert over.status_code == 409 and over.json["error"] == "image_limit_reached"
    assert app_client.get("/web-media/1/../../etc/passwd").status_code == 404
    _, h_other = company(app_client, "img2@example.test", "img2")
    app_client.get("/api/v1/website", headers=h_other)
    other_media = app_client.get("/api/v1/website/media", headers=h_other).json["items"]
    assert other_media == []


# ----------------------------------------------------------------------------
# Solicitudes de cotización
# ----------------------------------------------------------------------------

def test_quote_request_registers_opportunity_without_reserving_or_confirming(app_client):
    tenant_id, h, slug, item_id = setup_site(app_client)
    with app_client.application.app_context():
        reservations = db.session.scalar(select(func.count(InventoryReservation.id)))
        events = db.session.scalar(select(func.count(Event.id)))
    r = send(app_client, slug, items=[{"id": item_id, "quantity": 10}], utm_source="facebook", utm_campaign="bodas")
    assert r.status_code == 201, r.json
    year = datetime.now(timezone.utc).year
    assert r.json["folio"] == f"SOL-WEB-{year}-000001" and "sujeta a confirmación" in r.json["message"]
    second = send(app_client, slug, email="otro@cliente.test", phone="6699998888")
    assert second.json["folio"] == f"SOL-WEB-{year}-000002"
    with app_client.application.app_context():
        assert db.session.scalar(select(func.count(InventoryReservation.id))) == reservations
        assert db.session.scalar(select(func.count(Event.id))) == events
        req = db.session.scalar(select(WebQuoteRequest).where(WebQuoteRequest.folio == r.json["folio"]))
        assert req.tenant_id == tenant_id and req.source == "facebook" and req.utm["utm_campaign"] == "bodas"
        assert req.status == "new" and req.privacy_hash
        notes = db.session.scalars(select(TenantNotification).where(TenantNotification.tenant_id == tenant_id)).all()
        assert any(n.title.startswith("Nueva solicitud") for n in notes)
        recipients = {d.recipient for d in db.session.scalars(select(NotificationDelivery)).all()}
        assert {"premier@example.test", "ana@cliente.test"} <= recipients
    detail = app_client.get(f"/api/v1/website/quote-requests/{req.id}", headers=h).json["request"]
    assert detail["items"] == [{"name": "Mesa imperial", "quantity": 10, "catalog_item_id": item_id,
                                "public_price": "420.00"}]
    assert detail["activities"][0]["kind"] == "system"


def test_duplicates_validation_and_price_or_tenant_manipulation(app_client):
    tenant_a, _, slug, item_id = setup_site(app_client, "dup@example.test", "dup")
    tenant_b, h_b = company(app_client, "dup-b@example.test", "dup-b")
    first = send(app_client, slug, items=[{"id": item_id, "quantity": 2}])
    again = send(app_client, slug, items=[{"id": item_id, "quantity": 2}])
    assert again.status_code == 201 and again.json["folio"] == first.json["folio"] and again.json["duplicate"]
    cases = [
        ({"privacy_accepted": False}, "privacy_required"),
        ({"email": None, "phone": None}, "contact_required"),
        ({"event_date": "2020-01-01"}, "invalid_event_date"),
        ({"items": [{"id": item_id, "quantity": 21}]}, "invalid_quantity"),
        ({"items": [{"id": item_id, "quantity": 1, "price": "1.00"}]}, "invalid_items"),
        ({"items": [{"id": 999999, "quantity": 1}]}, "item_unavailable"),
        ({"guests": "muchos"}, "invalid_field"),
        ({"full_name": ""}, "required"),
    ]
    for extra, code in cases:
        r = send(app_client, slug, **extra)
        assert r.status_code == 422 and r.json["error"] == code, (extra, r.json)
    # Un tenant_id del visitante se ignora: la empresa sale SOLO del slug.
    forged = send(app_client, slug, tenant_id=tenant_b, email="forged@cliente.test")
    with app_client.application.app_context():
        req = db.session.scalar(select(WebQuoteRequest).where(WebQuoteRequest.folio == forged.json["folio"]))
        assert req.tenant_id == tenant_a
    # Un producto de otra empresa no se puede pedir en esta página.
    other_item = publish_item(app_client, h_b, offer(app_client, h_b)) if app_client.get(
        "/api/v1/website", headers=h_b).status_code == 200 else None
    assert send(app_client, slug, items=[{"id": other_item, "quantity": 1}]).json["error"] == "item_unavailable"


def test_anti_spam_token_honeypot_and_html_form_without_javascript(app_client):
    _, h, slug, item_id = setup_site(app_client, "spam@example.test", "spam")
    bad = app_client.post(f"/api/v1/public/websites/{slug}/quote-requests",
                          json={"full_name": "Bot", "email": "b@b.test", "privacy_accepted": True,
                                "form_token": "falso"})
    assert bad.status_code == 400 and bad.json["error"] == "form_expired"
    trap = send(app_client, slug, company_url="http://spam.test")
    assert trap.status_code == 201 and "folio" not in trap.json
    app_client.application.config["WEBSITE_MIN_FILL_SECONDS"] = 30
    fast = send(app_client, slug)
    assert fast.status_code == 429 and fast.json["error"] == "too_fast"
    app_client.application.config["WEBSITE_MIN_FILL_SECONDS"] = 0
    form = {"form_token": token(app_client, slug), "full_name": "Luis Pérez", "whatsapp": "6692223344",
            "event_date": FUTURE, "privacy_accepted": "true", f"qty_{item_id}": "3", "company_url": ""}
    page = app_client.post(f"/e/{slug}/solicitud", data=form)
    assert page.status_code == 200 and "SOL-WEB-" in page.get_data(as_text=True)
    with app_client.application.app_context():
        assert db.session.scalar(select(func.count(WebQuoteRequest.id))) == 1
    invalid = app_client.post(f"/e/{slug}/solicitud", data={**form, "privacy_accepted": "", "full_name": "Otra"})
    assert invalid.status_code == 422 and "aviso de privacidad" in invalid.get_data(as_text=True)


def test_rate_limit_on_public_requests():
    from app import create_app
    from app.extensions import limiter
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:", "SECRET_KEY": "k",
                      "JWT_SECRET_KEY": "k", "CHECK_DB_ON_STARTUP": False, "RATELIMIT_ENABLED": True,
                      "RATELIMIT_WEBSITE_REQUEST": "2 per minute"})
    limiter.init_app(app)
    with app.app_context():
        db.create_all()
        c = app.test_client()
        codes = [c.post("/api/v1/public/websites/no-existe/quote-requests", json={}).status_code for _ in range(3)]
        db.session.remove()
        db.drop_all()
    assert codes[:2] == [404, 404] and codes[2] == 429


# ----------------------------------------------------------------------------
# Prospectos, conversión y aislamiento
# ----------------------------------------------------------------------------

def test_crm_flow_status_activities_and_isolation(app_client):
    tenant_id, h, slug, item_id = setup_site(app_client, "crm@example.test", "crm")
    _, h_other = company(app_client, "crm-b@example.test", "crm-b")
    rid = None
    send(app_client, slug)
    rows = app_client.get("/api/v1/website/quote-requests?status=pending", headers=h).json
    assert rows["total"] == 1 and rows["counts"] == {"new": 1}
    rid = rows["items"][0]["id"]
    # Otra empresa: ni listado, ni detalle, ni cambios.
    assert app_client.get("/api/v1/website/quote-requests", headers=h_other).json["total"] == 0
    assert app_client.get(f"/api/v1/website/quote-requests/{rid}", headers=h_other).status_code == 404
    assert app_client.patch(f"/api/v1/website/quote-requests/{rid}", json={"status": "won"},
                            headers=h_other).status_code == 404
    call = app_client.post(f"/api/v1/website/quote-requests/{rid}/activities",
                           json={"kind": "call", "body": "Llamé, quiere visita"}, headers=h)
    assert call.status_code == 201 and call.json["request"]["status"] == "contacted"
    assert call.json["request"]["first_contact_at"]
    lost = app_client.patch(f"/api/v1/website/quote-requests/{rid}", json={"status": "lost"}, headers=h)
    assert lost.status_code == 422 and lost.json["error"] == "lost_reason_required"
    assert app_client.patch(f"/api/v1/website/quote-requests/{rid}", json={"assigned_to": 999999},
                            headers=h).status_code == 422
    nxt = app_client.patch(f"/api/v1/website/quote-requests/{rid}", json={
        "status": "negotiation", "next_contact_at": "2030-01-02T10:00:00-06:00"}, headers=h)
    assert nxt.status_code == 200 and nxt.json["request"]["next_contact_at"].startswith("2030-01-02T16:00")
    search = app_client.get("/api/v1/website/quote-requests?search=Ana", headers=h).json
    assert search["total"] == 1


def test_convert_to_client_reuses_existing_and_quote_draft_uses_existing_quote_flow(app_client):
    tenant_id, h, slug, item_id = setup_site(app_client, "conv@example.test", "conv")
    existing = app_client.post("/api/v1/clients", json={"first_name": "Ana", "last_name": "López",
                                                       "email": "ANA@cliente.test"}, headers=h)
    assert existing.status_code == 201
    send(app_client, slug, items=[{"id": item_id, "quantity": 4}])
    rid = app_client.get("/api/v1/website/quote-requests", headers=h).json["items"][0]["id"]
    detail = app_client.get(f"/api/v1/website/quote-requests/{rid}", headers=h).json["request"]
    assert [m["id"] for m in detail["client_matches"]] == [existing.json["id"]]
    linked = app_client.post(f"/api/v1/website/quote-requests/{rid}/convert-to-client",
                             json={"client_id": existing.json["id"]}, headers=h)
    assert linked.status_code == 200 and linked.json["created"] is False
    draft = app_client.post(f"/api/v1/website/quote-requests/{rid}/quote-draft", headers=h)
    assert draft.status_code == 200, draft.json
    d = draft.json["draft"]
    assert d["client_id"] == existing.json["id"] and d["items"][0]["offer_id"] and d["items"][0]["quantity"] == 4
    with app_client.application.app_context():
        event = db.session.get(Event, d["event_id"])
        assert event.status == "draft" and event.tenant_id == tenant_id
    # La cotización se crea con el flujo EXISTENTE (precios y totales calculados en el backend).
    quote = app_client.post("/api/v1/quotes", json={"client_id": d["client_id"], "event_id": d["event_id"],
                                                    "valid_until": d["valid_until"], "notes": d["notes"],
                                                    "items": d["items"]}, headers=h)
    assert quote.status_code == 201, quote.json
    quote_id = quote.json.get("id") or quote.json.get("quote", {}).get("id")
    linked_quote = app_client.patch(f"/api/v1/website/quote-requests/{rid}", json={"quote_id": quote_id}, headers=h)
    assert linked_quote.status_code == 200 and linked_quote.json["request"]["quote_id"] == quote_id
    stats = app_client.get("/api/v1/website/analytics?period=30d", headers=h).json
    assert stats["requests"] == 1 and stats["quotes"] == 1 and stats["clients"] == 1
    assert Decimal(stats["quoted_amount"]) > 0 and stats["collected_amount"] == "0.00"
    # Otra empresa no puede ligar cotizaciones ajenas.
    _, h_b = company(app_client, "conv-b@example.test", "conv-b")
    assert app_client.post(f"/api/v1/website/quote-requests/{rid}/quote-draft", headers=h_b).status_code == 404


# ----------------------------------------------------------------------------
# Suscripción, plataforma, notificaciones y SEO
# ----------------------------------------------------------------------------

def test_expired_subscription_suspends_page_keeps_data_and_reactivates(app_client):
    tenant_id, h, slug, item_id = setup_site(app_client, "exp@example.test", "exp")
    send(app_client, slug)
    with app_client.application.app_context():
        sub = db.session.scalar(select(TenantSubscription).where(TenantSubscription.tenant_id == tenant_id))
        sub.current_period_end = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
        db.session.commit()
    assert app_client.get(f"/e/{slug}").status_code == 404
    assert app_client.post(f"/api/v1/public/websites/{slug}/quote-requests", json={}).status_code == 404
    site = app_client.get("/api/v1/website", headers=h).json
    assert site["website"]["public_state"] == "suspended_plan" and site["website"]["content"]["brand"]
    assert app_client.get("/api/v1/website/quote-requests", headers=h).json["total"] == 1     # datos conservados
    with app_client.application.app_context():
        assert db.session.scalar(select(func.count(WebLead.id))) == 1
    premium(app_client, tenant_id)                                                          # regulariza
    assert app_client.get(f"/e/{slug}").status_code == 200


def test_platform_suspend_grant_and_role_boundaries(app_client):
    tenant_id, h = company(app_client, "plat@example.test", "plat", paid=False)
    owner(app_client, "plat-root@example.test", "plat-root")
    make_owner(app_client, "plat-root@example.test")
    h_root = login(app_client, "plat-root@example.test")
    owner(app_client, "plat-adm@example.test", "plat-adm")
    grant(app_client, h_root, "plat-adm@example.test", "platform_admin")
    h_adm = login(app_client, "plat-adm@example.test")
    url = f"/api/v1/platform/websites/{tenant_id}"
    assert app_client.post(f"{url}/grant", json={"days": 30, "reason": "Demo"}, headers=h_adm).status_code == 403
    assert app_client.post(f"{url}/grant", json={"days": 30}, headers=h_root).status_code == 422
    assert app_client.post(f"{url}/grant", json={"days": 30, "reason": "Prueba comercial"},
                           headers=h_root).status_code == 200
    assert app_client.get("/api/v1/website", headers=h).json["website"]["access"]["via"] == "grant"
    published(app_client, h)
    assert app_client.get("/e/plat").status_code == 200
    assert app_client.post(f"{url}/suspend", json={"reason": "Contenido indebido"}, headers=h_adm).status_code == 200
    assert app_client.get("/e/plat").status_code == 404
    listed = app_client.get("/api/v1/platform/websites", headers=h_adm).json
    row = next(i for i in listed["items"] if i["tenant_id"] == tenant_id)
    assert row["public_state"] == "suspended_platform" and listed["summary"]["suspended"] >= 1
    assert app_client.post(f"{url}/reactivate", json={"reason": "Corregido"}, headers=h_adm).status_code == 200
    assert app_client.get("/e/plat").status_code == 200
    actions = audit_actions(app_client, tenant_id)
    for action in ("website.access_granted", "website.platform_suspended", "website.platform_reactivated"):
        assert action in actions
    assert app_client.get("/api/v1/platform/websites", headers=h).status_code == 403


def test_notifications_inbox_retries_and_reminders(app_client, monkeypatch):
    tenant_id, h, slug, _ = setup_site(app_client, "noti@example.test", "noti")
    from app.services import email_service
    calls = []

    def failing(**kwargs):
        calls.append(kwargs["to_email"])
        raise email_service.EmailDeliveryError("SMTP caído")
    monkeypatch.setattr(email_service, "send_email", failing)
    r = send(app_client, slug)
    assert r.status_code == 201 and calls                              # el fallo no pierde la solicitud
    with app_client.application.app_context():
        delivery = db.session.scalars(select(NotificationDelivery)).first()
        assert delivery.status == "pending" and delivery.attempts == 1 and delivery.next_attempt_at
        assert db.session.scalar(select(func.count(WebQuoteRequest.id))) == 1
    inbox = app_client.get("/api/v1/notifications", headers=h).json
    assert inbox["unread"] == 1 and inbox["items"][0]["link"].startswith("/website/requests/")
    assert app_client.post(f"/api/v1/notifications/{inbox['items'][0]['id']}/read", headers=h).status_code == 200
    assert app_client.get("/api/v1/notifications", headers=h).json["unread"] == 0
    with app_client.application.app_context():
        req = db.session.scalars(select(WebQuoteRequest)).first()
        req.created_at = req.created_at - timedelta(hours=30)
        db.session.commit()
        from app.services.website_service import queue_reminders
        assert queue_reminders() == 1 and queue_reminders() == 0         # idempotente


def test_preview_qr_sitemap_and_public_host(app_client):
    tenant_id, h = company(app_client, "seo@example.test", "seo")
    complete(app_client, h)
    preview = app_client.get("/api/v1/website/preview", headers=h)
    assert preview.status_code == 200 and "noindex" in preview.get_data(as_text=True)
    assert "Vista previa" in preview.get_data(as_text=True)
    qr = app_client.get("/api/v1/website/qr.png", headers=h)
    assert qr.status_code == 200 and qr.data[:8] == b"\x89PNG\r\n\x1a\n"
    assert app_client.get("/api/v1/website/qr.svg", headers=h).mimetype == "image/svg+xml"
    assert app_client.get("/e-sitemap.xml").get_data(as_text=True).count("<url>") == 0
    app_client.post("/api/v1/website/publish", headers=h)
    assert "/e/seo</loc>" in app_client.get("/e-sitemap.xml").get_data(as_text=True)
    # Host público dedicado: /<slug>, robots y sitemap.
    app_client.application.config["WEBSITE_PUBLIC_HOST"] = "eventos.easiacc.com"
    host = {"Host": "eventos.easiacc.com"}
    assert app_client.get("/seo", headers=host).status_code == 200
    assert "Sitemap: https://eventos.easiacc.com/sitemap.xml" in app_client.get("/robots.txt", headers=host).get_data(as_text=True)
    assert "https://eventos.easiacc.com/seo" in app_client.get("/sitemap.xml", headers=host).get_data(as_text=True)
    assert app_client.get("/seo").status_code == 404                     # otros hosts: solo /e/<slug>
