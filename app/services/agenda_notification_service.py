"""AGENDA-NOTIF-01: avisos a los clientes de Agenda por correo (y WhatsApp en sandbox).

Flujo:
- Cada cambio de una cita pasa por ``agenda_booking_service._history``, que llama a ``on_history``: se encola **en la
  misma transacción** un aviso por canal activo (``agenda_notifications``, único por ``dedupe_key``). Encolar nunca
  rompe la operación que lo originó (punto de guardado y registro del error).
- Los recordatorios (24 h y, si se activa, 2 h) los encola el cron ``flask agenda notifications``, que además envía.
- El aviso se **redacta al enviarse** con el estado vigente de la cita; si ya no aplica (la cita se canceló, cambió de
  horario o ya pasó) se omite con motivo. Se guarda lo enviado **sin** el enlace privado.
- El enlace privado viaja cifrado en ``agenda_appointments.public_token_enc`` (``AGENDA_LINK_KEYS``); sin llaves, los
  avisos no llevan enlace.
- Correo: transaccional (la cita que el cliente reservó o que el negocio le agendó). WhatsApp: solo con la bandera de
  plataforma ``agenda.whatsapp``, el adaptador configurado, la opción de la empresa y el consentimiento del cliente en
  la cita.
"""
import logging
import os
import re
from datetime import datetime, timedelta, timezone

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from flask import current_app
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment, AgendaAppointmentHistory, AgendaBookingPage
from app.models.agenda_notifications import AgendaNotification, AgendaNotificationSettings
from app.models.branches import Branch
from app.models.crm import Client
from app.models.tenant import Tenant
from app.services import agenda_whatsapp as whatsapp
from app.services.agenda_catalog_service import CatalogError
from app.services.branch_service import _audit, _text, zone

log = logging.getLogger(__name__)
UTC = timezone.utc

DEFAULTS = {"email_enabled": True, "remind_24h": True, "remind_2h": False, "whatsapp_enabled": False,
            "extra_message": None}
SETTINGS_FIELDS = set(DEFAULTS)
ACTIVE = ("pending_payment", "pending_confirmation", "confirmed")
REMINDER_STATUSES = ("pending_confirmation", "confirmed")
REMINDERS = (("reminder_24h", timedelta(hours=24), "remind_24h"), ("reminder_2h", timedelta(hours=2), "remind_2h"))
MAX_ATTEMPTS = 5
SENDING_TIMEOUT = timedelta(minutes=15)
SUMMARY_PER_DAY = 3
LINK_PLACEHOLDER = "[enlace privado]"
WHATSAPP_LANGUAGE = "es_MX"

DAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre")


def _now(now=None):
    return now or datetime.now(UTC).replace(tzinfo=None)


def _iso(value):
    return value.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z") if value else None


# ---------------------------------------------------------------------------------------------- configuración

def _row(tenant_id):
    return db.session.get(AgendaNotificationSettings, tenant_id)


def settings(tenant_id):
    row = _row(tenant_id)
    if row is None:
        return dict(DEFAULTS)
    return {k: getattr(row, k) for k in DEFAULTS}


def email_available():
    return bool(os.environ.get("SMTP_HOST", "").strip() and os.environ.get("SMTP_FROM_EMAIL", "").strip())


def whatsapp_available():
    from app.services.capability_service import flag_enabled
    return bool(flag_enabled("agenda.whatsapp") and whatsapp.configured())


def offers_whatsapp(tenant_id):
    """El portal pide consentimiento de WhatsApp solo si la plataforma y la empresa lo tienen encendido."""
    return bool(settings(tenant_id)["whatsapp_enabled"] and whatsapp_available())


def serialize_settings(tenant_id):
    return {**settings(tenant_id), "email_available": email_available(), "whatsapp_available": whatsapp_available(),
            "links_available": _fernet() is not None}


def update_settings(tenant_id, actor_id, payload):
    if not isinstance(payload, dict) or not payload or set(payload) - SETTINGS_FIELDS:
        raise CatalogError("invalid_fields")
    values = {}
    for field in ("email_enabled", "remind_24h", "remind_2h", "whatsapp_enabled"):
        if field in payload:
            if not isinstance(payload[field], bool):
                raise CatalogError("invalid_field", field=field)
            values[field] = payload[field]
    if "extra_message" in payload:
        values["extra_message"] = _text(payload["extra_message"], "extra_message", 300)
    if values.get("whatsapp_enabled") and not whatsapp_available():
        raise CatalogError("whatsapp_unavailable", 409, field="whatsapp_enabled")
    row = _row(tenant_id)
    if row is None:
        row = AgendaNotificationSettings(tenant_id=tenant_id, **DEFAULTS)
        db.session.add(row)
    changed = sorted(k for k, v in values.items() if getattr(row, k) != v)
    for k, v in values.items():
        setattr(row, k, v)
    row.updated_by = actor_id
    db.session.flush()
    if changed:
        # Sin el texto del mensaje (puede tener datos del negocio); solo qué cambió.
        _audit(actor_id, "agenda.notifications.settings_updated", tenant_id, "agenda_notification_settings",
               tenant_id, {"changed": changed, **{k: values[k] for k in changed if k != "extra_message"}})
    return serialize_settings(tenant_id)


# ---------------------------------------------------------------------------------------------- enlace privado

def _fernet():
    keys = [k.strip() for k in (current_app.config.get("AGENDA_LINK_KEYS") or "").split(",") if k.strip()]
    if not keys:
        return None
    try:
        return MultiFernet([Fernet(k.encode()) for k in keys])
    except (ValueError, TypeError):
        log.error("AGENDA_LINK_KEYS inválidas: los avisos no llevarán enlace")
        return None


def store_link(appointment, token):
    """Guarda cifrado el enlace privado (o nada si no hay llaves)."""
    f = _fernet()
    appointment.public_token_enc = f.encrypt(token.encode()).decode("ascii") if f and token else None


def _portal():
    from app.services import agenda_public_service as portal
    return portal


def _has_base_url():
    return _portal().public_base_url().startswith(("http://", "https://"))


def manage_url(appointment):
    f = _fernet()
    if not (f and appointment.public_token_enc and _has_base_url()):
        return None
    try:
        token = f.decrypt(appointment.public_token_enc.encode("ascii")).decode()
    except (InvalidToken, ValueError):
        return None  # llave rotada sin conservar la anterior: el aviso sale sin enlace
    return _portal().manage_url(token)


# ---------------------------------------------------------------------------------------------- encolar

def _event_for(event, from_status, to_status, details):
    details = details or {}
    if event == "created":
        if details.get("walk_in") or details.get("series_id"):
            return None  # el cliente está en el negocio / las series se avisan con sus recordatorios
        return "created"
    if event == "rescheduled":
        return "rescheduled"
    if event == "status_changed":
        if to_status == "confirmed" and from_status in ("pending_confirmation", "pending_payment"):
            return "confirmed"
        if to_status == "canceled" and not details.get("series_id"):
            return "canceled"
        if to_status == "expired":
            return "hold_expired"
    return None


def on_history(appointment, event, from_status, to_status, details):
    """Llamado por ``_history``. Nunca lanza: un error al encolar no debe deshacer la cita."""
    try:
        kind = _event_for(event, from_status, to_status, details)
        if kind is None:
            return
        suffix = _iso(appointment.start_at) if kind == "rescheduled" else ""
        queue(appointment, kind, suffix=suffix)
    except Exception:  # noqa: BLE001
        log.exception("agenda_notification_queue_failed appointment=%s event=%s", appointment.id, event)


def _channels(tenant_id):
    s = settings(tenant_id)
    channels = []
    if s["email_enabled"]:
        channels.append("email")
    if s["whatsapp_enabled"] and whatsapp_available():
        channels.append("whatsapp")
    return channels


def _key(appointment_id, kind, channel, suffix):
    return f"agenda:{appointment_id}:{kind}:{channel}:{suffix}"[:160]


def queue(appointment, kind, *, suffix="", requested_by=None, now=None):
    created = []
    for channel in _channels(appointment.tenant_id):
        key = _key(appointment.id, kind, channel, suffix)
        if db.session.scalar(select(AgendaNotification.id).where(AgendaNotification.dedupe_key == key)):
            continue
        row = AgendaNotification(tenant_id=appointment.tenant_id, appointment_id=appointment.id, event=kind,
                                 channel=channel, dedupe_key=key, status="queued", requested_by=requested_by,
                                 next_attempt_at=_now(now))
        try:
            with db.session.begin_nested():
                db.session.add(row)
        except IntegrityError:
            continue  # otro proceso lo encoló al mismo tiempo
        created.append(row)
    return created


def queue_reminders(now=None):
    """Encola los recordatorios que tocan (idempotente: uno por cita, canal y horario de inicio)."""
    now = _now(now)
    count, cache = 0, {}
    for kind, window, field in REMINDERS:
        rows = db.session.scalars(select(AgendaAppointment).where(
            AgendaAppointment.status.in_(REMINDER_STATUSES), AgendaAppointment.start_at > now,
            AgendaAppointment.start_at <= now + window).order_by(AgendaAppointment.start_at).limit(1000)).all()
        for a in rows:
            prefs = cache.setdefault(a.tenant_id, settings(a.tenant_id))
            if not prefs[field]:
                continue
            if a.created_at > a.start_at - window:
                continue  # se reservó dentro de la ventana: ya recibió su confirmación
            if kind == "reminder_24h" and prefs["remind_2h"] and a.start_at - now <= timedelta(hours=2):
                continue  # ya toca el de 2 h
            count += len(queue(a, kind, suffix=_iso(a.start_at), now=now))
    db.session.commit()
    return count


def resend_summary(tenant_id, appointment_id, actor_id, *, now=None):
    """El personal reenvía al cliente los datos vigentes de su cita (p. ej. después de corregir su correo)."""
    from app.services.agenda_booking_service import get_appointment
    now = _now(now)
    appointment = get_appointment(tenant_id, appointment_id)
    if appointment.status not in ACTIVE or appointment.start_at <= now:
        raise CatalogError("appointment_not_active", 409)
    if not _channels(tenant_id):
        raise CatalogError("notifications_disabled", 409)
    recent = db.session.scalar(select(func.count(AgendaNotification.id)).where(
        AgendaNotification.appointment_id == appointment.id, AgendaNotification.event == "summary",
        AgendaNotification.channel == "email", AgendaNotification.created_at >= now - timedelta(days=1)))
    if recent >= SUMMARY_PER_DAY:
        raise CatalogError("resend_limit_reached", 429, limit=SUMMARY_PER_DAY)
    rows = queue(appointment, "summary", suffix=_iso(now) + f".{now.microsecond}", requested_by=actor_id, now=now)
    _audit(actor_id, "agenda.notification.resend_requested", tenant_id, "agenda_appointment", appointment.id,
           {"channels": [r.channel for r in rows]})
    db.session.flush()
    return [serialize(r) for r in rows]


# ---------------------------------------------------------------------------------------------- consultar

def _mask_email(value):
    if not value or "@" not in value:
        return None
    user, domain = value.split("@", 1)
    return f"{user[:2]}***@{domain}"


def _mask_phone(value):
    digits = re.sub(r"\D", "", value or "")
    return f"•••{digits[-4:]}" if len(digits) >= 4 else None


def serialize(n):
    recipient = _mask_email(n.recipient) if n.channel == "email" else _mask_phone(n.recipient)
    return {"id": n.id, "event": n.event, "channel": n.channel, "status": n.status, "skip_reason": n.skip_reason,
            "recipient": recipient, "subject": n.subject, "attempts": n.attempts,
            "requested_by": n.requested_by, "created_at": _iso(n.created_at), "sent_at": _iso(n.sent_at)}


def list_for_appointment(tenant_id, appointment_id):
    from app.services.agenda_booking_service import get_appointment
    appointment = get_appointment(tenant_id, appointment_id)
    rows = db.session.scalars(select(AgendaNotification).where(
        AgendaNotification.appointment_id == appointment.id).order_by(AgendaNotification.id)).all()
    return {"notifications": [serialize(n) for n in rows], "settings": serialize_settings(tenant_id),
            "whatsapp_opt_in": appointment.whatsapp_opt_in_at is not None}


# ---------------------------------------------------------------------------------------------- redactar

def _date_text(local):
    return f"{DAYS[local.weekday()]} {local.day} de {MONTHS[local.month - 1]} de {local.year}"


def _time_text(local):
    hour = local.hour % 12 or 12
    return f"{hour}:{local.minute:02d} {'a.m.' if local.hour < 12 else 'p.m.'}"


def _context(appointment, now):
    from app.services import agenda_payment_service as payments
    from app.services.agenda_booking_service import serialize_appointment
    data = serialize_appointment(appointment, now=now)
    tenant = db.session.get(Tenant, appointment.tenant_id)
    branch = db.session.get(Branch, appointment.branch_id)
    page = db.session.get(AgendaBookingPage, appointment.tenant_id)
    tz = zone(branch.timezone)
    start = appointment.start_at.replace(tzinfo=UTC).astimezone(tz)
    end = appointment.end_at.replace(tzinfo=UTC).astimezone(tz)
    client = db.session.get(Client, appointment.client_id) if appointment.client_id else None
    payment = payments.public_payment(appointment, now=now)
    deadline = None
    if payment and payment.get("expires_at") and appointment.hold_expires_at:
        deadline = _time_text(appointment.hold_expires_at.replace(tzinfo=UTC).astimezone(tz))
    address = ", ".join(filter(None, [branch.address_line, branch.neighborhood, branch.city, branch.state]))
    service = data["service_name"] or "Servicio"
    if data["variant_name"]:
        service = f"{service} ({data['variant_name']})"
    return {
        "business": tenant.name, "first_name": (client.first_name if client else "") or "",
        "service": service, "duration": data["duration_minutes"], "professional": data["professional"]["display_name"],
        "date": _date_text(start), "short_date": f"{start.day} de {MONTHS[start.month - 1]}",
        "time": _time_text(start), "end_time": _time_text(end), "timezone": branch.timezone,
        "branch": branch.name, "address": address or None, "phone": branch.phone, "reply_to": branch.email,
        "status": appointment.status, "payment": payment, "deadline": deadline,
        "show_prices": page.show_prices if page else True, "price": data["price"], "currency": data["currency"],
        "manage_url": manage_url(appointment), "portal": appointment.public_token_hash is not None,
        "rebook_url": _portal().page_url(page.slug) if page and page.enabled and _has_base_url() else None,
        "extra_message": settings(appointment.tenant_id)["extra_message"],
        "canceled_by_client": _canceled_by_client(appointment),
    }


def _canceled_by_client(appointment):
    last = db.session.scalar(select(AgendaAppointmentHistory).where(
        AgendaAppointmentHistory.appointment_id == appointment.id, AgendaAppointmentHistory.to_status == "canceled")
        .order_by(AgendaAppointmentHistory.id.desc()))
    return bool(last and (last.details or {}).get("source") == "portal")


def _money(value, currency):
    return f"${float(value):,.2f} {currency}" if value is not None else None


def _intro(kind, c):
    b = c["business"]
    if kind in ("created", "summary"):
        payment = c["payment"]
        if c["status"] == "pending_payment" and payment and payment["status"] == "pending":
            amount = _money(payment["deposit_amount"], payment["currency"])
            limit = f" antes de las {c['deadline']}" if c["deadline"] else ""
            state = (f"Para confirmar tu cita paga el anticipo de {amount}{limit} (hora local); si no se paga a tiempo, "
                     "el horario se libera.")
            subject = f"Aparta tu cita en {b}: paga el anticipo"
        elif c["status"] == "pending_confirmation":
            state = "Te avisaremos cuando el negocio la confirme."
            subject = f"Recibimos tu solicitud de cita — {b}"
        else:
            state, subject = "", f"Tu cita en {b} está confirmada"
        if kind == "summary":
            return f"Datos de tu cita — {b}", " ".join(filter(None, [f"Estos son los datos de tu cita en {b}.", state]))
        if c["status"] == "pending_payment" and state:
            return subject, f"Apartamos tu horario en {b}. {state}"
        if c["status"] == "pending_confirmation":
            return subject, f"{b} recibió tu solicitud de cita. {state}"
        return subject, f"Tu cita en {b} está confirmada."
    if kind == "confirmed":
        return f"Cita confirmada — {b}", f"¡Listo! {b} confirmó tu cita."
    if kind == "rescheduled":
        return f"Cambio de horario — {b}", f"Tu cita en {b} cambió de horario. Estos son los nuevos datos:"
    if kind == "canceled":
        text = f"Cancelaste tu cita en {b}." if c["canceled_by_client"] else f"{b} canceló tu cita."
        return f"Cita cancelada — {b}", text
    if kind == "hold_expired":
        return (f"Tu apartado venció — {b}",
                "El tiempo para pagar el anticipo terminó y el horario se liberó. Si ya pagaste, el negocio revisará "
                "tu pago y se comunicará contigo.")
    if kind == "reminder_24h":
        return f"Recordatorio: tu cita es el {c['short_date']}", f"Te recordamos tu cita en {b}."
    return f"Tu cita es hoy a las {c['time']}", f"Te esperamos hoy en {b}."


def render_email(kind, c):
    """Devuelve ``(asunto, cuerpo)``; el cuerpo contiene el enlace privado si existe."""
    subject, intro = _intro(kind, c)
    lines = [f"Hola {c['first_name']}:" if c["first_name"] else "Hola:", "", intro, ""]
    lines += [f"Servicio: {c['service']}" + (f" ({c['duration']} min)" if c["duration"] else ""),
              f"Fecha: {c['date']}",
              f"Hora: {c['time']} a {c['end_time']} (hora local)",
              f"Con: {c['professional']}",
              f"Lugar: {c['branch']}" + (f", {c['address']}" if c["address"] else "")]
    if c["phone"]:
        lines.append(f"Teléfono: {c['phone']}")
    if c["show_prices"] and c["price"] and kind not in ("canceled", "hold_expired"):
        lines.append(f"Precio: {_money(c['price'], c['currency'])}")
    payment = c["payment"]
    if payment and kind not in ("canceled", "hold_expired"):
        if payment["status"] == "paid":
            lines.append(f"Anticipo pagado: {_money(payment['deposit_amount'], payment['currency'])}")
        elif payment["status"] == "pending" and payment.get("checkout_url"):
            lines += ["", f"Paga el anticipo aquí: {payment['checkout_url']}"]
    if kind.startswith("reminder") and c["status"] == "pending_confirmation":
        lines += ["", "Tu cita aún está pendiente de que el negocio la confirme."]
    if c["extra_message"] and kind not in ("canceled", "hold_expired"):
        lines += ["", c["extra_message"]]
    lines.append("")
    if kind in ("canceled", "hold_expired"):
        if c["rebook_url"]:
            lines.append(f"Reserva de nuevo cuando quieras: {c['rebook_url']}")
    elif c["manage_url"]:
        lines += [f"Consulta, cambia o cancela tu cita: {c['manage_url']}",
                  "No compartas este enlace: cualquiera con él puede cancelar tu cita."]
    elif c["portal"]:
        lines.append("Para cambiar o cancelar tu cita usa el enlace que recibiste al reservar.")
    else:
        lines.append(f"Para cambiar o cancelar tu cita comunícate con {c['business']}"
                     + (f" al {c['phone']}." if c["phone"] else "."))
    lines += ["", "—", f"Este aviso lo envía EasiAcc Agenda a nombre de {c['business']}. Si no reconoces esta cita, "
                       "ignora este mensaje."]
    return subject[:200], "\n".join(lines)


def whatsapp_params(kind, c):
    """Parámetros (en orden) de la plantilla aprobada ``easiacc_agenda_<evento>`` (ver docs)."""
    if kind in ("canceled", "hold_expired"):
        return [c["first_name"] or "-", c["business"], c["date"], c["time"]]
    return [c["first_name"] or "-", c["business"], c["service"], c["date"], c["time"], c["branch"]]


# ---------------------------------------------------------------------------------------------- enviar

def _suffix(n):
    parts = n.dedupe_key.split(":", 4)
    return parts[4] if len(parts) == 5 else ""


def _outdated(n, appointment, now):
    status = appointment.status
    if n.event == "canceled":
        return None if status == "canceled" else "appointment_changed"
    if n.event == "hold_expired":
        return None if status == "expired" else "appointment_changed"
    if status not in ACTIVE:
        return "appointment_changed"
    if appointment.start_at <= now:
        return "appointment_past"
    if n.event == "confirmed":
        if status != "confirmed":
            return "appointment_changed"
        informed = db.session.scalar(select(AgendaNotification.id).where(
            AgendaNotification.appointment_id == appointment.id, AgendaNotification.channel == n.channel,
            AgendaNotification.event == "created", AgendaNotification.status == "sent",
            AgendaNotification.appointment_status == "confirmed"))
        return "already_informed" if informed else None
    if n.event in ("rescheduled", "reminder_24h", "reminder_2h"):
        if _suffix(n) != _iso(appointment.start_at):
            return "appointment_changed"
        if n.event.startswith("reminder") and status not in REMINDER_STATUSES:
            return "appointment_changed"
    return None


def _skip(n, reason):
    n.status, n.skip_reason, n.next_attempt_at = "skipped", reason, None


def _send(n, now):
    appointment = db.session.get(AgendaAppointment, n.appointment_id)
    reason = _outdated(n, appointment, now)
    if reason:
        return _skip(n, reason)
    prefs = settings(n.tenant_id)
    if n.channel == "email" and not prefs["email_enabled"]:
        return _skip(n, "disabled")
    if n.channel == "whatsapp" and not (prefs["whatsapp_enabled"] and whatsapp_available()):
        return _skip(n, "disabled")
    client = db.session.get(Client, appointment.client_id) if appointment.client_id else None
    c = _context(appointment, now)
    n.appointment_status = appointment.status
    if n.channel == "email":
        email = (client.email or "").strip() if client else ""
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            return _skip(n, "no_recipient")
        from app.services.email_service import send_email
        subject, body = render_email(n.event, c)
        n.recipient, n.provider = email[:254], "smtp"
        n.attempts += 1
        send_email(to_email=email, subject=subject, text_body=body, sender_name=f"{c['business']} (EasiAcc Agenda)",
                   reply_to=c["reply_to"] or None)
        n.subject = subject
        n.body = body.replace(c["manage_url"], LINK_PLACEHOLDER) if c["manage_url"] else body
    else:
        if appointment.whatsapp_opt_in_at is None:
            return _skip(n, "no_consent")
        digits = whatsapp.to_e164_digits((client.whatsapp or client.phone) if client else None)
        if not digits:
            return _skip(n, "no_recipient")
        n.recipient, n.provider = digits, whatsapp.backend()
        n.attempts += 1
        template = f"easiacc_agenda_{n.event}"
        n.provider_message_id = whatsapp.send_template(digits, template, WHATSAPP_LANGUAGE,
                                                       whatsapp_params(n.event, c)) or None
        n.subject = template
    n.status, n.sent_at, n.last_error, n.next_attempt_at = "sent", _now(), None, None


def deliver_pending(now=None, limit=50):
    """Envía los avisos en cola. Cada aviso se reclama (``queued`` → ``sending``) para no duplicar con dos cron."""
    from app.services.email_service import EmailDeliveryError
    now = _now(now)
    db.session.execute(update(AgendaNotification).where(
        AgendaNotification.status == "sending", AgendaNotification.next_attempt_at <= now)
        .values(status="queued").execution_options(synchronize_session=False))  # un envío que quedó a medias (proceso interrumpido) se reintenta
    db.session.commit()
    ids = db.session.scalars(select(AgendaNotification.id).where(
        AgendaNotification.status == "queued", AgendaNotification.next_attempt_at <= now)
        .order_by(AgendaNotification.id).limit(limit)).all()
    result = {"sent": 0, "skipped": 0, "failed": 0, "retry": 0}
    for nid in ids:
        claimed = db.session.execute(update(AgendaNotification).where(
            AgendaNotification.id == nid, AgendaNotification.status == "queued")
            .values(status="sending", next_attempt_at=now + SENDING_TIMEOUT)
            .execution_options(synchronize_session=False)).rowcount
        db.session.commit()
        if not claimed:
            continue
        n = db.session.get(AgendaNotification, nid)
        try:
            _send(n, now)
        except (EmailDeliveryError, whatsapp.WhatsAppError, OSError) as exc:
            n.last_error = str(exc)[:300]
            if getattr(exc, "retryable", True) and n.attempts < MAX_ATTEMPTS:
                n.status, n.next_attempt_at = "queued", now + timedelta(minutes=5 * (2 ** n.attempts))
            else:
                n.status, n.next_attempt_at = "failed", None
        except Exception as exc:  # noqa: BLE001 - un aviso defectuoso no detiene la cola
            log.exception("agenda_notification_send_failed id=%s", nid)
            n.last_error, n.status, n.next_attempt_at = f"internal: {type(exc).__name__}"[:300], "failed", None
        key = {"sent": "sent", "skipped": "skipped", "failed": "failed", "queued": "retry"}[n.status]
        result[key] += 1
        db.session.commit()
    return result


def run(now=None, limit=50):
    """Cron: encola recordatorios y envía lo pendiente."""
    reminders = queue_reminders(now)
    return {"reminders_queued": reminders, **deliver_pending(now, limit)}


# ---------------------------------------------------------------------------------------------- portal

def public_state(appointment):
    return {"whatsapp_available": offers_whatsapp(appointment.tenant_id),
            "whatsapp_opt_in": appointment.whatsapp_opt_in_at is not None,
            "mail": settings(appointment.tenant_id)["email_enabled"]}


def set_whatsapp_opt_in(appointment, value, *, now=None):
    if not isinstance(value, bool):
        raise CatalogError("invalid_field", field="whatsapp")
    if value and not offers_whatsapp(appointment.tenant_id):
        raise CatalogError("whatsapp_unavailable", 409, field="whatsapp")
    previous = appointment.whatsapp_opt_in_at is not None
    appointment.whatsapp_opt_in_at = (appointment.whatsapp_opt_in_at or _now(now)) if value else None
    if previous != value:
        _audit(None, "agenda.appointment.whatsapp_opt_in" if value else "agenda.appointment.whatsapp_opt_out",
               appointment.tenant_id, "agenda_appointment", appointment.id, {"source": "portal"})
    db.session.flush()
    return public_state(appointment)
