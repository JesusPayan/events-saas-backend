"""AGENDA-CALENDAR-02: perfil del cliente en EasiAcc Agenda (CRM básico).

El cliente es el mismo registro de ``clients`` que usa EasiAcc Events (Core); Agenda solo agrega la vista de sus citas
y métricas derivadas (nunca guardadas): visitas, no se presentó, cancelaciones, última y próxima cita, servicio y
profesional más frecuentes y consumo de citas completadas **por moneda** (sin conversión). Editar datos de contacto y
notas se audita (``agenda.client.updated``) con los campos cambiados, sin copiar los valores personales.
"""
from collections import Counter
from decimal import Decimal

from sqlalchemy import func, select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment, AgendaAppointmentItem
from app.models.agenda_catalog import AgendaProfessional
from app.models.crm import Client
from app.services import agenda_availability_service as engine
from app.services import agenda_booking_service as booking
from app.services.agenda_catalog_service import CatalogError
from app.services.branch_service import _EMAIL_RE, _PHONE_RE, _audit, _text

UPDATE_FIELDS = {"first_name": 100, "last_name": 150, "phone": 30, "whatsapp": 30, "email": 180, "notes": 2000}
VISIT_STATUSES = ("checked_in", "in_progress", "completed")
HISTORY_LIMIT = 100


def get_client(tenant_id, client_id):
    client = db.session.scalar(select(Client).where(Client.tenant_id == tenant_id, Client.id == client_id))
    if client is None:
        raise CatalogError("client_not_found", 404)
    return client


def _client_data(c):
    return {"id": c.id, "first_name": c.first_name, "last_name": c.last_name,
            "name": " ".join(filter(None, [c.first_name, c.last_name])), "phone": c.phone, "whatsapp": c.whatsapp,
            "email": c.email, "notes": c.notes, "status": c.status,
            "created_at": c.created_at.isoformat() if c.created_at else None}


def profile(tenant_id, client_id, *, now=None):
    now = booking._now(now)
    client = get_client(tenant_id, client_id)
    rows = db.session.scalars(select(AgendaAppointment).where(
        AgendaAppointment.tenant_id == tenant_id, AgendaAppointment.client_id == client.id)
        .order_by(AgendaAppointment.start_at.desc(), AgendaAppointment.id.desc())).all()
    by_status = Counter(a.status for a in rows)
    visits = [a for a in rows if a.status in VISIT_STATUSES and a.start_at <= now]
    upcoming = sorted((a for a in rows if a.start_at > now and a.status in booking.RESCHEDULABLE
                       and not booking._hold_expired(a, now)), key=lambda a: (a.start_at, a.id))
    spent = {}
    completed_ids = [a.id for a in rows if a.status == "completed"]
    if completed_ids:
        for currency, total in db.session.execute(
                select(AgendaAppointmentItem.currency, func.sum(AgendaAppointmentItem.price))
                .where(AgendaAppointmentItem.appointment_id.in_(completed_ids))
                .group_by(AgendaAppointmentItem.currency)):
            spent[currency] = str(Decimal(total or 0).quantize(Decimal("0.01")))
    counted = [a for a in rows if a.status not in ("canceled", "expired")]
    favorite_service = favorite_pro = None
    if counted:
        names = dict(db.session.execute(select(AgendaAppointmentItem.appointment_id, AgendaAppointmentItem.service_name)
                                        .where(AgendaAppointmentItem.appointment_id.in_([a.id for a in counted]))).all())
        name, times = Counter(names.values()).most_common(1)[0] if names else (None, 0)
        favorite_service = {"name": name, "count": times} if name else None
        pid, times = Counter(a.professional_id for a in counted).most_common(1)[0]
        pro = db.session.get(AgendaProfessional, pid)
        favorite_pro = {"id": pid, "display_name": pro.display_name if pro else None, "count": times}
    branches = {}
    history = rows[:HISTORY_LIMIT]
    preloaded = booking.prefetch(list(history) + list(upcoming[:1]))  # AGENDA-QA-01
    return {
        "client": _client_data(client),
        "stats": {
            "total": len(rows), "visits": len(visits), "completed": by_status.get("completed", 0),
            "no_show": by_status.get("no_show", 0), "canceled": by_status.get("canceled", 0),
            "upcoming": len(upcoming),
            "first_visit_at": engine._iso(visits[-1].start_at) if visits else None,
            "last_visit_at": engine._iso(visits[0].start_at) if visits else None,
            "spent_by_currency": spent, "favorite_service": favorite_service, "favorite_professional": favorite_pro,
        },
        "next_appointment": booking.serialize_appointment(upcoming[0], branches=branches, now=now, preloaded=preloaded)
        if upcoming else None,
        "appointments": [booking.serialize_appointment(a, branches=branches, now=now, preloaded=preloaded)
                         for a in history],
        "appointments_truncated": len(rows) > HISTORY_LIMIT,
    }


def update_client(tenant_id, actor_id, client_id, payload):
    if not isinstance(payload, dict) or not payload or set(payload) - set(UPDATE_FIELDS):
        raise CatalogError("invalid_fields")
    client = get_client(tenant_id, client_id)
    changes = {}
    for field, max_len in UPDATE_FIELDS.items():
        if field not in payload:
            continue
        value = _text(payload[field], field, max_len, required=(field == "first_name"))
        if field == "email" and value and not _EMAIL_RE.match(value):
            raise CatalogError("invalid_email", field=field)
        if field in ("phone", "whatsapp") and value and not _PHONE_RE.match(value):
            raise CatalogError("invalid_phone", field=field)
        if getattr(client, field) != value:
            changes[field] = value
    email = changes.get("email", client.email)
    phone = changes.get("phone", client.phone)
    if not email and not phone:
        raise CatalogError("client_contact_required", field="phone")
    for field, value in changes.items():
        setattr(client, field, value)
    if changes:
        # Solo los nombres de los campos: el registro de auditoría no copia datos personales.
        _audit(actor_id, "agenda.client.updated", tenant_id, "client", client.id, {"fields": sorted(changes)})
    db.session.flush()
    return client
