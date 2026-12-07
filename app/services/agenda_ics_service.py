"""AGENDA-CALENDAR-02: exportación de citas a iCalendar (RFC 5545) para Google Calendar, Outlook o Apple Calendar.

Solo descarga autenticada desde el panel (una cita o un rango de hasta 62 días). Una suscripción por URL pública
(feed con token) queda fuera hasta tener enlaces firmados (S8). Horas en UTC (``Z``); líneas con CRLF, texto escapado
y plegado a 75 octetos. El evento lleva servicio, cliente, profesional y sucursal; no incluye teléfono ni correo del
cliente.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment, AgendaAppointmentItem
from app.models.agenda_catalog import AgendaProfessional
from app.models.branches import Branch
from app.models.crm import Client
from app.services import agenda_availability_service as engine
from app.services import agenda_booking_service as booking
from app.services.agenda_catalog_service import CatalogError
from app.services.branch_service import _parse_date, zone

UTC = timezone.utc
PRODID = "-//EasiAcc//EasiAcc Agenda//ES"
ICS_STATUS = {"canceled": "CANCELLED", "expired": "CANCELLED", "no_show": "CANCELLED",
              "pending_confirmation": "TENTATIVE", "pending_payment": "TENTATIVE"}
STATUS_TEXT = {"pending_confirmation": "Por confirmar", "pending_payment": "Apartada", "confirmed": "Confirmada",
               "checked_in": "Llegó", "in_progress": "En curso", "completed": "Completada", "canceled": "Cancelada",
               "no_show": "No se presentó", "expired": "Vencida"}


def escape(text):
    return (str(text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n"))


def fold(line):
    """Pliega una línea a 75 octetos sin partir caracteres UTF-8."""
    out, current = [], ""
    for ch in line:
        limit = 75 if not out else 74  # las continuaciones empiezan con un espacio
        if len((current + ch).encode("utf-8")) > limit:
            out.append(current)
            current = ch
        else:
            current += ch
    out.append(current)
    return "\r\n ".join(out)


def _stamp(dt):
    return dt.strftime("%Y%m%dT%H%M%SZ")


def _event(a, *, branch, pro, client, item, now):
    service = item.service_name if item else "Cita"
    if item and item.variant_name:
        service = f"{service} ({item.variant_name})"
    client_name = " ".join(filter(None, [client.first_name, client.last_name])) if client else None
    summary = f"{service} · {client_name}" if client_name else service
    address = ", ".join(filter(None, [branch.name, branch.address_line, branch.neighborhood, branch.city, branch.state]))
    description = [f"Profesional: {pro.display_name}" if pro else None, f"Estado: {STATUS_TEXT.get(a.status, a.status)}",
                   f"Notas: {a.notes}" if a.notes else None]
    lines = [
        "BEGIN:VEVENT",
        f"UID:agenda-appointment-{a.id}@easiacc",
        f"DTSTAMP:{_stamp(now)}",
        f"DTSTART:{_stamp(a.start_at)}",
        f"DTEND:{_stamp(a.end_at)}",
        f"LAST-MODIFIED:{_stamp(a.updated_at or a.created_at)}",
        f"SUMMARY:{escape(summary)}",
        f"LOCATION:{escape(address)}",
        f"DESCRIPTION:{escape(chr(10).join(filter(None, description)))}",
        f"STATUS:{ICS_STATUS.get(a.status, 'CONFIRMED')}",
        "END:VEVENT",
    ]
    return lines


def render(appointments, *, name, now=None):
    now = booking._now(now)
    branches, pros, clients = {}, {}, {}
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODID}", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
             f"X-WR-CALNAME:{escape(name)}"]
    for a in appointments:
        if a.branch_id not in branches:
            branches[a.branch_id] = db.session.get(Branch, a.branch_id)
        if a.professional_id not in pros:
            pros[a.professional_id] = db.session.get(AgendaProfessional, a.professional_id)
        if a.client_id and a.client_id not in clients:
            clients[a.client_id] = db.session.get(Client, a.client_id)
        item = db.session.scalar(select(AgendaAppointmentItem).where(AgendaAppointmentItem.appointment_id == a.id)
                                 .order_by(AgendaAppointmentItem.id))
        lines += _event(a, branch=branches[a.branch_id], pro=pros[a.professional_id],
                        client=clients.get(a.client_id), item=item, now=now)
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in lines) + "\r\n"


def appointment_ics(tenant_id, appointment_id, *, now=None):
    appointment = booking.get_appointment(tenant_id, appointment_id)
    return render([appointment], name="EasiAcc Agenda", now=now)


def range_ics(tenant_id, *, branch_id, date_from, date_to, professional_id=None, include_canceled=False, now=None):
    branch = db.session.scalar(select(Branch).where(Branch.tenant_id == tenant_id, Branch.id == branch_id))
    if branch is None:
        raise CatalogError("branch_not_found", 404)
    tz = zone(branch.timezone)
    first, last = _parse_date(date_from, "from"), _parse_date(date_to, "to")
    if last < first:
        raise CatalogError("invalid_date_range")
    if (last - first).days + 1 > booking.MAX_LIST_DAYS:
        raise CatalogError("date_range_too_long", max_days=booking.MAX_LIST_DAYS)
    query = select(AgendaAppointment).where(
        AgendaAppointment.tenant_id == tenant_id, AgendaAppointment.branch_id == branch.id,
        AgendaAppointment.start_at >= engine.day_start_utc(first, tz),
        AgendaAppointment.start_at < engine.day_start_utc(last + timedelta(days=1), tz))
    if professional_id is not None:
        query = query.where(AgendaAppointment.professional_id == professional_id)
    if not include_canceled:
        query = query.where(AgendaAppointment.status.not_in(("canceled", "expired")))
    rows = db.session.scalars(query.order_by(AgendaAppointment.start_at, AgendaAppointment.id).limit(2000)).all()
    return render(rows, name=f"EasiAcc Agenda · {branch.name}", now=now), branch
