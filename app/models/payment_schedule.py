"""PAY-02: calendario de pagos de un contrato (plazos acordados con el cliente).

El estado de cada plazo (pagado, parcial, pendiente, vencido) no se guarda: se deriva de los pagos confirmados
del contrato, aplicados en orden de vencimiento.
"""
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint

from app.extensions import db


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ContractPaymentInstallment(db.Model):
    __tablename__ = "contract_payment_installments"

    id = db.Column(db.BigInteger().with_variant(db.Integer, "sqlite"), primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    contract_id = db.Column(db.BigInteger, nullable=False)
    sequence = db.Column(db.Integer, nullable=False)
    label = db.Column(db.String(120), nullable=False)
    due_date = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    notes = db.Column(db.String(500), nullable=True)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "contract_id"], ["contracts.tenant_id", "contracts.id"],
                             name="fk_payment_installments_contract"),
        UniqueConstraint("tenant_id", "contract_id", "sequence", name="uq_payment_installments_sequence"),
        CheckConstraint("amount > 0", name="ck_payment_installments_amount"),
        CheckConstraint("sequence > 0", name="ck_payment_installments_sequence"),
        db.Index("ix_payment_installments_tenant_due", "tenant_id", "due_date"),
    )
