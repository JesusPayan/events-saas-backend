"""PAY-02: calendario de pagos de contratos.

- Los plazos se definen por contrato (etiqueta, fecha límite y monto); se reemplazan completos al guardar.
- La suma de los plazos no puede exceder el total del contrato; lo no calendarizado se informa como tal.
- El estado de cada plazo se **deriva** de los pagos confirmados del contrato, aplicados en orden de vencimiento:
  ``paid`` (cubierto), ``overdue`` (vencido sin cubrir), ``due_soon`` (vence en los próximos días) o ``upcoming``.
- «Hoy» se calcula en la zona horaria de la empresa.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select

from app.extensions import db
from app.models import Tenant
from app.models.contract import Contract
from app.models.payment_schedule import ContractPaymentInstallment
from app.services.contract_payment_service import CENT, PaymentError, confirmed_total, parse_amount

MAX_INSTALLMENTS = 24
DUE_SOON_DAYS = 7
EDITABLE_STATUSES = ("draft", "active")


class ScheduleError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code = code
        self.status = status


def tenant_today(tenant_id):
    tenant = db.session.get(Tenant, tenant_id)
    try:
        zone = ZoneInfo(getattr(tenant, "timezone", None) or "America/Mazatlan")
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("America/Mazatlan")
    return datetime.now(timezone.utc).astimezone(zone).date()


def _contract(tenant_id, contract_id, lock=False):
    query = select(Contract).where(Contract.tenant_id == tenant_id, Contract.id == contract_id)
    contract = db.session.scalar(query.with_for_update() if lock else query)
    if contract is None:
        raise ScheduleError("contract_not_found", 404)
    return contract


def _installments(tenant_id, contract_id):
    return db.session.scalars(select(ContractPaymentInstallment).where(
        ContractPaymentInstallment.tenant_id == tenant_id, ContractPaymentInstallment.contract_id == contract_id
    ).order_by(ContractPaymentInstallment.due_date, ContractPaymentInstallment.sequence)).all()


def describe(contract, installments, paid, today):
    """Aplica lo pagado a los plazos en orden de vencimiento y calcula estados y resumen."""
    remaining = paid
    items, overdue_amount, next_due = [], Decimal("0.00"), None
    for inst in installments:
        amount = Decimal(str(inst.amount)).quantize(CENT)
        covered = min(remaining, amount)
        remaining -= covered
        pending = amount - covered
        if pending <= 0:
            status = "paid"
        elif inst.due_date < today:
            status = "overdue"
            overdue_amount += pending
        elif inst.due_date <= today + timedelta(days=DUE_SOON_DAYS):
            status = "due_soon"
        else:
            status = "upcoming"
        if status != "paid" and next_due is None:
            next_due = inst
        items.append({
            "id": inst.id,
            "sequence": inst.sequence,
            "label": inst.label,
            "due_date": inst.due_date.isoformat(),
            "amount": str(amount),
            "paid_amount": str(covered),
            "pending_amount": str(pending),
            "status": status,
            "days_until_due": (inst.due_date - today).days,
            "notes": inst.notes,
        })
    total = Decimal(str(contract.total)).quantize(CENT)
    scheduled = sum((Decimal(str(i.amount)) for i in installments), Decimal("0.00")).quantize(CENT)
    return {
        "contract_id": contract.id,
        "contract_number": contract.contract_number,
        "contract_status": contract.status,
        "currency": contract.currency,
        "today": today.isoformat(),
        "editable": contract.status in EDITABLE_STATUSES,
        "items": items,
        "summary": {
            "contract_total": str(total),
            "scheduled_total": str(scheduled),
            "unscheduled": str(total - scheduled),
            "paid": str(paid),
            "balance": str(total - paid),
            "overdue_amount": str(overdue_amount.quantize(CENT)),
            "next_due": ({"id": next_due.id, "label": next_due.label, "due_date": next_due.due_date.isoformat()}
                         if next_due else None),
        },
    }


def get_schedule(tenant_id, contract_id):
    contract = _contract(tenant_id, contract_id)
    return describe(contract, _installments(tenant_id, contract_id),
                    confirmed_total(tenant_id, contract_id), tenant_today(tenant_id))


def _parse_items(body):
    if not isinstance(body, dict) or set(body) != {"installments"} or not isinstance(body["installments"], list):
        raise ScheduleError("invalid_fields", 422)
    raw = body["installments"]
    if len(raw) > MAX_INSTALLMENTS:
        raise ScheduleError("too_many_installments", 422)
    parsed = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict) or not set(item) <= {"label", "due_date", "amount", "notes"}:
            raise ScheduleError("invalid_installment", 422)
        label = item.get("label")
        label = label.strip() if isinstance(label, str) else ""
        if not label:
            label = f"Pago {index}"
        if len(label) > 120:
            raise ScheduleError("invalid_label", 422)
        try:
            due = date.fromisoformat(item.get("due_date")) if isinstance(item.get("due_date"), str) else None
        except ValueError:
            due = None
        if due is None:
            raise ScheduleError("invalid_due_date", 422)
        try:
            amount = parse_amount(item.get("amount"))
        except PaymentError:
            raise ScheduleError("invalid_amount", 422)
        notes = item.get("notes")
        if notes is not None and (not isinstance(notes, str) or len(notes) > 500):
            raise ScheduleError("invalid_notes", 422)
        parsed.append({"label": label, "due_date": due, "amount": amount, "notes": (notes or "").strip() or None})
    dates = [p["due_date"] for p in parsed]
    if dates != sorted(dates):
        raise ScheduleError("due_dates_out_of_order", 422)
    return parsed


def save_schedule(tenant_id, contract_id, user_id, body):
    items = _parse_items(body)
    contract = _contract(tenant_id, contract_id, lock=True)
    if contract.status not in EDITABLE_STATUSES:
        db.session.rollback()
        raise ScheduleError("contract_not_editable", 409)
    total = Decimal(str(contract.total)).quantize(CENT)
    if sum((p["amount"] for p in items), Decimal("0")) > total:
        db.session.rollback()
        raise ScheduleError("schedule_exceeds_total", 409)

    before = [{"label": i.label, "due_date": i.due_date.isoformat(), "amount": str(i.amount)}
              for i in _installments(tenant_id, contract_id)]
    db.session.execute(ContractPaymentInstallment.__table__.delete().where(
        ContractPaymentInstallment.tenant_id == tenant_id, ContractPaymentInstallment.contract_id == contract_id))
    for sequence, item in enumerate(items, start=1):
        db.session.add(ContractPaymentInstallment(tenant_id=tenant_id, contract_id=contract_id, sequence=sequence,
                                                  created_by=user_id, **item))
    after = [{"label": p["label"], "due_date": p["due_date"].isoformat(), "amount": str(p["amount"])} for p in items]
    from app.services.platform_service import record_audit
    record_audit(user_id, "contract.payment_schedule_updated", tenant_id=tenant_id, target_type="contract",
                 target_id=contract_id, details={"before": before, "after": after})
    db.session.commit()
    return get_schedule(tenant_id, contract_id)


def upcoming(tenant_id, days=14):
    """Plazos sin cubrir de contratos activos que vencen en los próximos ``days`` días (incluye vencidos)."""
    today = tenant_today(tenant_id)
    limit = today + timedelta(days=days)
    contract_ids = db.session.scalars(select(ContractPaymentInstallment.contract_id).join(
        Contract, (Contract.id == ContractPaymentInstallment.contract_id)
        & (Contract.tenant_id == ContractPaymentInstallment.tenant_id)
    ).where(ContractPaymentInstallment.tenant_id == tenant_id, Contract.status == "active",
            ContractPaymentInstallment.due_date <= limit).distinct()).all()
    rows = []
    for contract_id in contract_ids:
        contract = _contract(tenant_id, contract_id)
        schedule = describe(contract, _installments(tenant_id, contract_id),
                            confirmed_total(tenant_id, contract_id), today)
        for item in schedule["items"]:
            if item["status"] in ("overdue", "due_soon", "upcoming") and item["due_date"] <= limit.isoformat():
                rows.append({**item, "contract_id": contract.id, "contract_number": contract.contract_number,
                             "event_id": contract.event_id, "client_id": contract.client_id,
                             "currency": contract.currency})
    rows.sort(key=lambda r: (r["due_date"], r["contract_number"], r["sequence"]))
    return {"today": today.isoformat(), "days": days, "items": rows}


# ----------------------------------------------------------------------------
# PAY-03: recordatorios internos de pago (cron; idempotente)
# ----------------------------------------------------------------------------

REMINDER_DAYS_BEFORE = 3
OVERDUE_REPEAT_DAYS = 7


def _money(value, currency):
    return f"${Decimal(value):,.2f} {currency}"


def queue_payment_reminders():
    """Notifica a quien gestiona pagos (``contracts.update``) los plazos por vencer y vencidos.

    - Por vencer: un aviso cuando faltan ``REMINDER_DAYS_BEFORE`` días o menos.
    - Vencido: un aviso al vencer y uno más cada ``OVERDUE_REPEAT_DAYS`` días mientras siga sin cubrirse.
    La clave de deduplicación incluye la fecha límite: si el plazo se reprograma, se vuelve a avisar.
    Solo notificaciones dentro de EasiAcc; nunca se contacta al cliente final.
    """
    from app.services.website_service import notify
    horizon = datetime.now(timezone.utc).date() + timedelta(days=REMINDER_DAYS_BEFORE + 1)
    tenant_ids = db.session.scalars(select(ContractPaymentInstallment.tenant_id).join(
        Contract, (Contract.id == ContractPaymentInstallment.contract_id)
        & (Contract.tenant_id == ContractPaymentInstallment.tenant_id)
    ).join(Tenant, Tenant.id == ContractPaymentInstallment.tenant_id).where(
        Contract.status == "active", Tenant.status == "active",
        ContractPaymentInstallment.due_date <= horizon).distinct()).all()
    created = 0
    for tenant_id in tenant_ids:
        for item in upcoming(tenant_id, days=REMINDER_DAYS_BEFORE)["items"]:
            days = item["days_until_due"]
            due = date.fromisoformat(item["due_date"])
            pending = _money(item["pending_amount"], item["currency"])
            link = f"/contracts/{item['contract_id']}/payments"
            if item["status"] == "overdue":
                late = -days
                key = f"installment:{item['id']}:overdue:{item['due_date']}:{(late - 1) // OVERDUE_REPEAT_DAYS}"
                created += notify(tenant_id, "payment.installment_overdue",
                                  f"Pago vencido · {item['contract_number']} · {item['label']}",
                                  f"Venció el {due:%d/%m/%Y} ({late} día{'s' if late != 1 else ''}). Pendiente: {pending}.",
                                  link, key, permission="contracts.update")
            elif 0 <= days <= REMINDER_DAYS_BEFORE:
                when = "hoy" if days == 0 else f"el {due:%d/%m/%Y}"
                created += notify(tenant_id, "payment.installment_due",
                                  f"Pago por vencer · {item['contract_number']} · {item['label']}",
                                  f"Vence {when}. Pendiente: {pending}.",
                                  link, f"installment:{item['id']}:due:{item['due_date']}", permission="contracts.update")
    db.session.commit()
    return created
