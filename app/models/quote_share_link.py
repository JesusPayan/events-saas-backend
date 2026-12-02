"""CUSTOMER-PORTAL-01: enlaces para que el cliente final vea, acepte o pida cambios a una cotización."""
from datetime import datetime, timezone

from app.extensions import db


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class QuoteShareLink(db.Model):
    __tablename__ = "quote_share_links"

    id = db.Column(db.BigInteger().with_variant(db.Integer, "sqlite"), primary_key=True, autoincrement=True)
    tenant_id = db.Column(db.BigInteger, db.ForeignKey("tenants.id"), nullable=False, index=True)
    quote_id = db.Column(db.BigInteger, nullable=False, index=True)
    # Solo se guarda el hash; el token se muestra una vez a la empresa.
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    created_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    expires_at = db.Column(db.DateTime, nullable=False)
    revoked_at = db.Column(db.DateTime, nullable=True)
    first_viewed_at = db.Column(db.DateTime, nullable=True)
    last_viewed_at = db.Column(db.DateTime, nullable=True)
    view_count = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    response = db.Column(db.String(20), nullable=True)  # accepted | changes_requested
    responded_at = db.Column(db.DateTime, nullable=True)
    responder_name = db.Column(db.String(180), nullable=True)
    response_message = db.Column(db.String(2000), nullable=True)

    __table_args__ = (
        db.ForeignKeyConstraint(["tenant_id", "quote_id"], ["quotes.tenant_id", "quotes.id"],
                                name="fk_quote_share_links_quote"),
        db.CheckConstraint("response IS NULL OR response IN ('accepted', 'changes_requested')",
                           name="ck_quote_share_links_response"),
    )

    def to_dict(self):
        iso = lambda v: v.isoformat() + "Z" if v else None  # noqa: E731
        return {"id": self.id, "quote_id": self.quote_id, "created_at": iso(self.created_at),
                "expires_at": iso(self.expires_at), "revoked_at": iso(self.revoked_at),
                "first_viewed_at": iso(self.first_viewed_at), "last_viewed_at": iso(self.last_viewed_at),
                "view_count": self.view_count, "response": self.response, "responded_at": iso(self.responded_at),
                "responder_name": self.responder_name, "response_message": self.response_message}
