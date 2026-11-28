"""FIN-01: egresos registrados manualmente y su historial de correcciones.

Los ingresos, reembolsos y egresos derivados (cobros de contratos, pagos de suscripción a
Mercado Pago) NO se copian aquí: se leen de su tabla de origen para que cada movimiento
tenga un único efecto financiero.
"""
from datetime import datetime, timezone

from app.extensions import db

_PK = db.BigInteger().with_variant(db.Integer, "sqlite")


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class FinanceExpense(db.Model):
    __tablename__ = "finance_expenses"
    __table_args__ = (
        db.CheckConstraint("scope IN ('platform', 'tenant')", name="ck_finance_expense_scope"),
        db.CheckConstraint("status IN ('active', 'voided')", name="ck_finance_expense_status"),
        db.CheckConstraint("amount > 0", name="ck_finance_expense_amount"),
        # Un egreso de empresa siempre tiene empresa; uno de plataforma nunca.
        db.CheckConstraint("(scope = 'tenant' AND tenant_id IS NOT NULL) OR "
                           "(scope = 'platform' AND tenant_id IS NULL)", name="ck_finance_expense_owner"),
        db.Index("ix_finance_expenses_scope_date", "scope", "tenant_id", "expense_date"),
    )

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    scope = db.Column(db.String(10), nullable=False)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=True)
    expense_date = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False, default="MXN")
    category = db.Column(db.String(40), nullable=False)
    description = db.Column(db.String(500), nullable=False)
    event_id = db.Column(db.BigInteger, db.ForeignKey("events.id"), nullable=True)
    status = db.Column(db.String(10), nullable=False, default="active")
    version = db.Column(db.Integer, nullable=False, default=1)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class FinanceExpenseRevision(db.Model):
    """Historial inmutable: alta, correcciones y anulaciones con actor y motivo."""
    __tablename__ = "finance_expense_revisions"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    expense_id = db.Column(db.BigInteger, db.ForeignKey("finance_expenses.id"), nullable=False, index=True)
    action = db.Column(db.String(20), nullable=False)  # created | updated | voided
    actor_id = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    reason = db.Column(db.String(500), nullable=True)
    before = db.Column(db.JSON, nullable=True)
    after = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
