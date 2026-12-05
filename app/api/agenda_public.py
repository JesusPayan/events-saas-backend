"""AGENDA-PUBLIC-01: página pública de reservas de EasiAcc Agenda.

Panel (con sesión, ``X-Tenant-ID``):
- ``GET|PUT /agenda/booking-page`` y ``GET /agenda/booking-page/qr.<png|svg>``.
- ``GET /agenda/policy-versions/<id>`` (AGENDA-PUBLIC-02): versión de política y aviso aceptada en una cita.

Público (sin sesión; la empresa se resuelve solo por el slug):
- ``GET /public/agenda/<slug>`` (+ ``/availability``) y ``POST /public/agenda/<slug>/bookings``.
- ``POST /public/agenda/manage/view|availability|cancel|reschedule|pay|notifications`` con ``{"token": …}`` en el cuerpo (el token
  nunca va en la URL de la API; en la del frontend va en el ``#fragmento``).

AGENDA-PAYMENTS-01: con anticipo en línea la reserva queda apartada (``pending_payment``) y la respuesta trae
``booking.payment.checkout_url`` (Checkout Pro de la empresa); ``/manage/pay`` crea o devuelve el enlace vigente.

Las reservas públicas exigen token de formulario firmado (tiempo mínimo de llenado), Turnstile (si está configurado),
campo trampa vacío y límites de frecuencia por IP y por página. Aceptan ``Idempotency-Key``.
"""
import io
import time

from flask import Blueprint, Response, current_app, g, jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy.exc import OperationalError

from app.extensions import db, limiter
from app.models.agenda_booking import AgendaAppointment
from app.security import tenant_permission
from app.services import agenda_booking_service as booking
from app.services import agenda_notification_service as notices
from app.services import agenda_payment_service as payments
from app.services import agenda_public_service as portal
from app.services.api_idempotency import acquire_idempotency, complete_idempotency
from app.services.branch_service import BranchError
from app.services.suite_service import require_app

bp = Blueprint("agenda_public", __name__)
NO_STORE = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status, NO_STORE


def _busy():
    db.session.rollback()
    return jsonify(error="booking_busy_retry"), 409, NO_STORE


def _slug_key():
    return "agenda-book:" + ((request.view_args or {}).get("slug") or "").lower()


def _read_limit():
    return current_app.config.get("RATELIMIT_AGENDA_PUBLIC_READ", "60 per minute")


def _write_limit():
    return current_app.config.get("RATELIMIT_AGENDA_PUBLIC_BOOK", "5 per minute;20 per hour")


# ---------------------------------------------------------------------------------------------- panel

@bp.get("/agenda/booking-page")
@tenant_permission("agenda.read")
@require_app("agenda")
def get_booking_page():
    return jsonify(portal.get_page(g.tenant_id)), 200


@bp.put("/agenda/booking-page")
@tenant_permission("agenda.settings.manage")
@require_app("agenda")
def update_booking_page():
    try:
        return jsonify(portal.update_page(g.tenant_id, g.user.id, request.get_json(silent=True))), 200
    except BranchError as exc:
        return _error(exc)


@bp.get("/agenda/booking-page/qr.<fmt>")
@tenant_permission("agenda.read")
@require_app("agenda")
def booking_page_qr(fmt):
    if fmt not in ("png", "svg"):
        return jsonify(error="invalid_format"), 404
    import segno
    page = portal.get_page(g.tenant_id)
    qr = segno.make(page["url"] + "?utm_source=qr&utm_medium=print", error="m")
    buf = io.BytesIO()
    if fmt == "png":
        qr.save(buf, kind="png", scale=12, border=4, dark="#0F172A")
        mimetype = "image/png"
    else:
        qr.save(buf, kind="svg", scale=10, border=4, dark="#0F172A", xmldecl=False)
        mimetype = "image/svg+xml"
    return Response(buf.getvalue(), mimetype=mimetype, headers={
        "Content-Disposition": f'attachment; filename="reservas-{page["slug"]}.{fmt}"', "Cache-Control": "no-store"})


@bp.get("/agenda/policy-versions/<int:version_id>")
@tenant_permission("agenda.read")
@require_app("agenda")
def get_policy_version(version_id):
    """AGENDA-PUBLIC-02: texto exacto de la política y el aviso que aceptó un cliente (evidencia de consentimiento)."""
    try:
        return jsonify(portal.get_version(g.tenant_id, version_id)), 200
    except BranchError as exc:
        return _error(exc)


# ---------------------------------------------------------------------------------------------- anti-bots

def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="agenda-booking-form")


def form_token(slug):
    return _serializer().dumps({"s": slug, "t": int(time.time())})


def _check_form(slug, body):
    if body.get("company_url"):  # campo trampa: los humanos no lo ven
        raise BranchError("invalid_request", 400)
    try:
        data = _serializer().loads(body.get("form_token") or "", max_age=2 * 3600)
    except (BadSignature, SignatureExpired):
        raise BranchError("form_expired", 400) from None
    if data.get("s") != slug:
        raise BranchError("form_expired", 400)
    if time.time() - int(data.get("t", 0)) < int(current_app.config.get("AGENDA_PUBLIC_MIN_FILL_SECONDS", 3)):
        raise BranchError("too_fast", 429)
    from app.api.public_site import _turnstile_ok
    if not _turnstile_ok(body.get("turnstile_token")):
        raise BranchError("captcha_failed", 400)


# ---------------------------------------------------------------------------------------------- público

@bp.get("/public/agenda/<slug>")
@limiter.limit(_read_limit)
def public_page(slug):
    try:
        data = portal.page_data(slug, form_token=form_token(slug.lower()))
        db.session.rollback()
        return jsonify(data), 200, NO_STORE
    except BranchError as exc:
        return _error(exc)


@bp.get("/public/agenda/<slug>/availability")
@limiter.limit(_read_limit)
def public_availability(slug):
    try:
        data = portal.public_availability(slug, request.args)
        db.session.rollback()
        return jsonify(data), 200, NO_STORE
    except BranchError as exc:
        return _error(exc)


@bp.post("/public/agenda/<slug>/bookings")
@limiter.limit(_write_limit)
@limiter.limit(lambda: current_app.config.get("RATELIMIT_AGENDA_PUBLIC_BOOK_PAGE", "300 per day"), key_func=_slug_key)
def public_book(slug):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="invalid_fields"), 400, NO_STORE
    try:
        booking.begin_read_committed()
        page, tenant = portal.resolve_page(slug)
        _check_form(page.slug, body)
        clean = {k: v for k, v in body.items() if k not in ("form_token", "turnstile_token", "company_url")}
        idem = acquire_idempotency(tenant.id, "agenda.public.booking", f"agenda_public:{page.slug}", clean)
        if idem.error:
            db.session.rollback()
            return jsonify(error=idem.error), 409 if idem.error != "invalid_idempotency_key" else 400, NO_STORE
        if idem.replay_status is not None:
            db.session.rollback()
            return jsonify(idem.replay_body), idem.replay_status, NO_STORE
        appointment, token = portal.book(page, tenant, clean)
        payload = {"booking": portal.serialize_public(appointment, tenant), "manage_token": token,
                   "manage_url": portal.manage_url(token)}
        complete_idempotency(idem.record, 201, payload)
        db.session.commit()
    except BranchError as exc:
        return _error(exc)
    except OperationalError:
        return _busy()
    if appointment.status == "pending_payment":
        payload = _with_payment_link(appointment.id, tenant, payload)
    return jsonify(payload), 201, NO_STORE


def _with_payment_link(appointment_id, tenant, payload):
    """Crea el enlace de pago del anticipo después de confirmar la reserva (la llamada a Mercado Pago nunca se hace
    con los bloqueos de la reserva). Si falla, la cita queda apartada y el cliente puede pagar desde «Mi cita»."""
    try:
        payments.ensure_link(appointment_id)
    except BranchError as exc:
        db.session.rollback()
        current_app.logger.warning("No se pudo crear el enlace de pago de la cita %s: %s", appointment_id, exc.code)
        return payload
    appointment = db.session.get(AgendaAppointment, appointment_id)
    data = {**payload, "booking": portal.serialize_public(appointment, tenant)}
    db.session.rollback()
    return data


def _token_body(allowed):
    """El token viaja en el cuerpo (nunca en la URL: no queda en bitácoras ni en el encabezado Referer)."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or set(body) - ({"token"} | allowed):
        raise BranchError("invalid_fields")
    token = body.get("token")
    return token if isinstance(token, str) else "", {k: v for k, v in body.items() if k != "token"}


@bp.post("/public/agenda/manage/view")
@limiter.limit(_read_limit)
def manage_view():
    try:
        token, _ = _token_body(set())
        appointment, tenant = portal.by_token(token)
        data = portal.serialize_public(appointment, tenant)
        db.session.rollback()
        return jsonify(data), 200, NO_STORE
    except BranchError as exc:
        return _error(exc)


@bp.post("/public/agenda/manage/availability")
@limiter.limit(_read_limit)
def manage_availability():
    try:
        token, args = _token_body({"professional_id", "from", "days"})
        data = portal.manage_availability(token, args)
        db.session.rollback()
        return jsonify(data), 200, NO_STORE
    except BranchError as exc:
        return _error(exc)


@bp.post("/public/agenda/manage/cancel")
@limiter.limit(_write_limit)
def manage_cancel():
    try:
        token, body = _token_body({"reason"})
        booking.begin_read_committed()
        appointment, tenant = portal.cancel(token, body)
        data = portal.serialize_public(appointment, tenant)
        db.session.commit()
    except BranchError as exc:
        return _error(exc)
    except OperationalError:
        return _busy()
    return jsonify(data), 200, NO_STORE


@bp.post("/public/agenda/manage/reschedule")
@limiter.limit(_write_limit)
def manage_reschedule():
    try:
        token, body = _token_body({"start_at", "professional_id"})
        booking.begin_read_committed()
        appointment, tenant = portal.reschedule(token, body)
        data = portal.serialize_public(appointment, tenant)
        db.session.commit()
    except BranchError as exc:
        return _error(exc)
    except OperationalError:
        return _busy()
    return jsonify(data), 200, NO_STORE


@bp.post("/public/agenda/manage/pay")
@limiter.limit(_write_limit)
def manage_pay():
    """AGENDA-PAYMENTS-01: enlace vigente para pagar el anticipo de una cita apartada (lo crea si hace falta)."""
    try:
        token, _ = _token_body(set())
        appointment, tenant = portal.by_token(token)
        appointment_id = appointment.id
        db.session.rollback()
        payments.ensure_link(appointment_id)
        appointment, tenant = portal.by_token(token)
        data = portal.serialize_public(appointment, tenant)
        db.session.rollback()
    except BranchError as exc:
        return _error(exc)
    return jsonify(data), 200, NO_STORE


@bp.post("/public/agenda/manage/notifications")
@limiter.limit(_write_limit)
def manage_notifications():
    """AGENDA-NOTIF-01: el cliente acepta o retira los avisos de su cita por WhatsApp (``{"whatsapp": bool}``)."""
    try:
        token, body = _token_body({"whatsapp"})
        appointment, tenant = portal.by_token(token, lock=True)
        notices.set_whatsapp_opt_in(appointment, body.get("whatsapp"))
        data = portal.serialize_public(appointment, tenant)
        db.session.commit()
    except BranchError as exc:
        return _error(exc)
    return jsonify(data), 200, NO_STORE
