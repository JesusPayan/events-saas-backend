"""PAY-01: cobro con la cuenta de Mercado Pago de cada empresa.

- ``tenant_payment_connections``: conexión OAuth por empresa; los tokens se guardan cifrados.
- ``payment_oauth_states``: intentos de autorización (solo el hash del ``state``).
- ``contract_payment_links``: enlaces de pago (Checkout Pro) de un contrato.
"""
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint

from app.extensions import db


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


_PK = db.BigInteger().with_variant(db.Integer, "sqlite")


class TenantPaymentConnection(db.Model):
    __tablename__ = "tenant_payment_connections"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    provider = db.Column(db.String(20), nullable=False, default="mercadopago")
    status = db.Column(db.String(20), nullable=False, default="active")
    provider_user_id = db.Column(db.String(40), nullable=True)
    live_mode = db.Column(db.Boolean, nullable=False, default=False)
    access_token_enc = db.Column(db.Text, nullable=True)
    refresh_token_enc = db.Column(db.Text, nullable=True)
    token_expires_at = db.Column(db.DateTime, nullable=True)
    scope = db.Column(db.String(255), nullable=True)
    last_error = db.Column(db.String(60), nullable=True)
    connected_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    connected_at = db.Column(db.DateTime, nullable=True)
    disconnected_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    disconnected_at = db.Column(db.DateTime, nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("tenant_id", "provider", name="uq_tenant_payment_connections_provider"),
        CheckConstraint("status IN ('active', 'revoked', 'error')", name="ck_tenant_payment_connections_status"),
    )


class PaymentOAuthState(db.Model):
    __tablename__ = "payment_oauth_states"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)
    user_id = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    state_hash = db.Column(db.String(64), nullable=False, unique=True)
    code_verifier_enc = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    expires_at = db.Column(db.DateTime, nullable=False)
    used_at = db.Column(db.DateTime, nullable=True)


class ContractPaymentLink(db.Model):
    __tablename__ = "contract_payment_links"

    id = db.Column(_PK, primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False)
    contract_id = db.Column(db.BigInteger, nullable=False)
    public_id = db.Column(db.String(40), nullable=False, unique=True)
    external_reference = db.Column(db.String(64), nullable=False, unique=True)
    payment_type = db.Column(db.String(20), nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    description = db.Column(db.String(200), nullable=False)
    preference_id = db.Column(db.String(120), nullable=True)
    checkout_url = db.Column(db.String(500), nullable=True)
    live_mode = db.Column(db.Boolean, nullable=False, default=False)
    status = db.Column(db.String(20), nullable=False, default="open")
    provider_payment_id = db.Column(db.String(40), nullable=True)
    provider_status = db.Column(db.String(30), nullable=True)
    contract_payment_id = db.Column(db.BigInteger, nullable=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    paid_at = db.Column(db.DateTime, nullable=True)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    cancelled_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    cancelled_at = db.Column(db.DateTime, nullable=True)
    last_checked_at = db.Column(db.DateTime, nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "contract_id"], ["contracts.tenant_id", "contracts.id"],
                             name="fk_contract_payment_links_contract"),
        CheckConstraint("amount > 0", name="ck_contract_payment_links_amount"),
        CheckConstraint("payment_type IN ('advance', 'installment')", name="ck_contract_payment_links_type"),
        CheckConstraint("status IN ('open', 'paid', 'cancelled', 'expired')", name="ck_contract_payment_links_status"),
        db.Index("ix_contract_payment_links_tenant_contract", "tenant_id", "contract_id"),
    )
