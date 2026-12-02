"""LOG-ADV-01: listas de preparación y de carga por evento (JSON y PDF).

Se calculan con datos registrados, sin copiarlos: reservas confirmadas del evento (y apartados
vigentes, marcados), aporte de los kits, cantidades preparadas en órdenes logísticas y entregas
registradas. No crean ni cambian nada.
"""
from __future__ import annotations

from datetime import datetime, timezone
from html import escape
from io import BytesIO
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select

from app.extensions import db
from app.models import Tenant
from app.models.crm import Client
from app.models.event import Event
from app.models.inventory_bundle import InventoryBundle, InventoryBundleItem, InventoryBundleReservation
from app.models.inventory_category import InventoryCategory
from app.models.inventory_item import InventoryItem
from app.models.inventory_reservation import InventoryReservation
from app.models.logistics_order import LogisticsOrder
from app.models.logistics_order_item import LogisticsOrderItem
from app.services.inventory_movements import get_movement_summary
from app.services.inventory_reservations import HOLD_STATUS, utc_now

KINDS = {"preparation": "Lista de preparación", "loading": "Lista de carga"}
NO_CATEGORY = "Sin categoría"


class PickListError(Exception):
    def __init__(self, code, status=404):
        super().__init__(code)
        self.code, self.status = code, status


def _zone(tenant):
    try:
        return ZoneInfo(tenant.timezone or "America/Mazatlan")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("America/Mazatlan")


def _local(value, zone):
    return value.replace(tzinfo=timezone.utc).astimezone(zone) if value else None


def _client_name(client):
    if client is None:
        return None
    if getattr(client, "business_name", None):
        return client.business_name
    return " ".join(p for p in (client.first_name, client.last_name) if p) or None


def build_pick_list(tenant_id, event_id):
    event = db.session.scalar(select(Event).where(Event.id == event_id, Event.tenant_id == tenant_id))
    if event is None:
        raise PickListError("event_not_found")
    tenant = db.session.get(Tenant, tenant_id)
    client = db.session.scalar(select(Client).where(Client.id == event.client_id, Client.tenant_id == tenant_id))
    zone = _zone(tenant)
    now = utc_now()

    rows = db.session.execute(
        select(InventoryReservation, InventoryItem)
        .join(InventoryItem, (InventoryItem.id == InventoryReservation.inventory_item_id)
              & (InventoryItem.tenant_id == InventoryReservation.tenant_id))
        .where(InventoryReservation.tenant_id == tenant_id, InventoryReservation.event_id == event_id,
               InventoryReservation.status.in_(("reserved", HOLD_STATUS)))).all()
    categories = dict(db.session.execute(select(InventoryCategory.id, InventoryCategory.name).where(
        InventoryCategory.tenant_id == tenant_id)).all())

    # Aporte de los kits por artículo.
    from_kits, kits = {}, []
    for record, bundle in db.session.execute(
            select(InventoryBundleReservation, InventoryBundle)
            .join(InventoryBundle, (InventoryBundle.id == InventoryBundleReservation.bundle_id)
                  & (InventoryBundle.tenant_id == InventoryBundleReservation.tenant_id))
            .where(InventoryBundleReservation.tenant_id == tenant_id,
                   InventoryBundleReservation.event_id == event_id,
                   InventoryBundleReservation.status == "reserved",
                   InventoryBundleReservation.quantity > 0)
            .order_by(InventoryBundle.name)).all():
        kits.append({"bundle_id": bundle.id, "code": bundle.code, "name": bundle.name, "quantity": record.quantity})
        for link in db.session.scalars(select(InventoryBundleItem).where(
                InventoryBundleItem.tenant_id == tenant_id, InventoryBundleItem.bundle_id == bundle.id)).all():
            from_kits[link.inventory_item_id] = from_kits.get(link.inventory_item_id, 0) + link.quantity * record.quantity

    # Preparado en órdenes logísticas activas del evento.
    prepared = dict(db.session.execute(
        select(LogisticsOrderItem.inventory_item_id, func.sum(LogisticsOrderItem.quantity_prepared))
        .join(LogisticsOrder, (LogisticsOrder.id == LogisticsOrderItem.logistics_order_id)
              & (LogisticsOrder.tenant_id == LogisticsOrderItem.tenant_id))
        .where(LogisticsOrder.tenant_id == tenant_id, LogisticsOrder.event_id == event_id,
               LogisticsOrder.status != "cancelled")
        .group_by(LogisticsOrderItem.inventory_item_id)).all())

    items, max_prep = [], 0
    for reservation, item in rows:
        held = reservation.status == HOLD_STATUS
        if held and (reservation.expires_at is None or reservation.expires_at <= now):
            continue  # apartado vencido: ya no aparta nada
        summary = get_movement_summary(tenant_id, reservation.id) if not held else {}
        dispatched = int(summary.get("quantity_dispatched", 0))
        max_prep = max(max_prep, int(item.prep_minutes or 0))
        items.append({
            "inventory_item_id": item.id, "sku": item.sku, "name": item.name, "unit": item.unit,
            "category": categories.get(item.category_id) or NO_CATEGORY,
            "quantity": int(reservation.quantity),
            "from_kits": min(from_kits.get(item.id, 0), int(reservation.quantity)),
            "quantity_prepared": int(prepared.get(item.id) or 0),
            "quantity_dispatched": dispatched,
            "quantity_to_load": max(int(reservation.quantity) - dispatched, 0),
            "is_hold": held,
            "hold_expires_at": reservation.expires_at.isoformat() + "Z" if held else None,
            "prep_minutes": int(item.prep_minutes or 0), "cleanup_minutes": int(item.cleanup_minutes or 0),
        })
    items.sort(key=lambda r: (r["category"] == NO_CATEGORY, r["category"].lower(), r["name"].lower()))

    starts = _local(event.starts_at, zone)
    return {
        "event": {"id": event.id, "name": event.name, "status": event.status, "location": event.location,
                  "estimated_guests": event.estimated_guests,
                  "starts_at": starts.isoformat(), "ends_at": _local(event.ends_at, zone).isoformat(),
                  "client": _client_name(client)},
        "company": tenant.name, "timezone": str(zone),
        "generated_at": _local(now, zone).isoformat(),
        "prepare_from": (_local(event.starts_at, zone) - _td(max_prep)).isoformat() if max_prep else None,
        "kits": kits, "items": items,
        "totals": {"lines": len(items), "units": sum(r["quantity"] for r in items),
                   # Los apartados sin confirmar no se cargan.
                   "to_load": sum(r["quantity_to_load"] for r in items if not r["is_hold"]),
                   "holds": sum(1 for r in items if r["is_hold"])},
    }


def _td(minutes):
    from datetime import timedelta
    return timedelta(minutes=minutes)


# ---------------------------------------------------------------- PDF

def _fmt(iso):
    return datetime.fromisoformat(iso).strftime("%d/%m/%Y %H:%M") if iso else ""


def generate_pick_list_pdf(data, kind):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    if kind not in KINDS:
        raise PickListError("invalid_kind", 400)
    title = KINDS[kind]
    ev = data["event"]
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm, title=f"{title} - {ev['name']}")
    styles = getSampleStyleSheet()
    h = ParagraphStyle("h", parent=styles["Heading1"], fontSize=16, leading=20, textColor=colors.HexColor("#1D4ED8"))
    small = ParagraphStyle("s", parent=styles["Normal"], fontSize=8, leading=11)
    cell = ParagraphStyle("c", parent=styles["Normal"], fontSize=8.5, leading=11)
    cat = ParagraphStyle("cat", parent=styles["Heading4"], fontSize=10, spaceBefore=6, spaceAfter=2)
    e = lambda v: escape(str(v)) if v not in (None, "") else ""  # noqa: E731

    story = [Paragraph(f"{e(title)} · {e(ev['name'])}", h),
             Paragraph(f"<b>{e(data['company'])}</b>", styles["Normal"])]
    lines = [f"<b>Evento:</b> {_fmt(ev['starts_at'])} a {_fmt(ev['ends_at'])}",
             f"<b>Cliente:</b> {e(ev['client']) or '—'}",
             f"<b>Lugar:</b> {e(ev['location']) or '—'}"]
    if ev.get("estimated_guests"):
        lines.append(f"<b>Invitados estimados:</b> {ev['estimated_guests']}")
    if kind == "preparation" and data.get("prepare_from"):
        lines.append(f"<b>Preparar a partir de:</b> {_fmt(data['prepare_from'])}")
    for line in lines:
        story.append(Paragraph(line, styles["Normal"]))
    story.append(Paragraph(f"Generada el {_fmt(data['generated_at'])} ({e(data['timezone'])}).", small))
    if data["kits"]:
        story.append(Spacer(1, 3 * mm))
        story.append(Paragraph("<b>Kits incluidos:</b> " + ", ".join(
            f"{k['quantity']} × {e(k['name'])}" for k in data["kits"]), styles["Normal"]))
    story.append(Spacer(1, 4 * mm))

    items = data["items"] if kind == "preparation" else [r for r in data["items"] if r["quantity_to_load"] > 0
                                                          and not r["is_hold"]]
    if not items:
        story.append(Paragraph("No hay artículos " + ("reservados para este evento." if kind == "preparation"
                                                      else "pendientes de cargar."), styles["Normal"]))
    if kind == "preparation":
        header = ["OK", "SKU", "Artículo", "Cantidad", "De kits", "Preparado", "Notas"]
        widths = [8 * mm, 28 * mm, 62 * mm, 18 * mm, 16 * mm, 20 * mm, 30 * mm]
    else:
        header = ["OK", "SKU", "Artículo", "Por cargar", "Ya entregado", "Cargado", "Notas"]
        widths = [8 * mm, 28 * mm, 62 * mm, 20 * mm, 22 * mm, 18 * mm, 24 * mm]

    current = None
    block = []

    def flush():
        if block:
            table = Table([header] + block, colWidths=widths, repeatRows=1)
            table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF2FF")),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("ALIGN", (3, 1), (5, -1), "RIGHT"),
            ]))
            story.append(table)
            block.clear()

    for r in items:
        if r["category"] != current:
            flush()
            current = r["category"]
            story.append(Paragraph(e(current), cat))
        name = e(r["name"]) + (" <font color='#B45309'>(apartado)</font>" if r["is_hold"] else "")
        if kind == "preparation":
            block.append(["[  ]", e(r["sku"]), Paragraph(name, cell), str(r["quantity"]),
                          str(r["from_kits"] or ""), str(r["quantity_prepared"] or ""), ""])
        else:
            block.append(["[  ]", e(r["sku"]), Paragraph(name, cell), str(r["quantity_to_load"]),
                          str(r["quantity_dispatched"] or ""), "", ""])
    flush()

    totals = data["totals"]
    story.append(Spacer(1, 4 * mm))
    if kind == "preparation":
        story.append(Paragraph(f"<b>Total:</b> {totals['lines']} artículos, {totals['units']} unidades."
                               + (f" {totals['holds']} apartado(s) sin confirmar." if totals["holds"] else ""),
                               styles["Normal"]))
    else:
        story.append(Paragraph(f"<b>Total por cargar:</b> {sum(r['quantity_to_load'] for r in items)} unidades.",
                               styles["Normal"]))
        story.append(Spacer(1, 12 * mm))
        sign = Table([["______________________________", "______________________________"],
                      ["Entrega (almacén)", "Recibe (transporte)"]], colWidths=[85 * mm, 85 * mm])
        sign.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER"), ("FONTSIZE", (0, 0), (-1, -1), 8.5)]))
        story.append(sign)
    doc.build(story)
    return buffer.getvalue()
