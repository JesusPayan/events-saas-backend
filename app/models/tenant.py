from datetime import datetime, timezone
from app.extensions import db


class Tenant(db.Model):
    __tablename__ = "tenants"
    id = db.Column(
    db.BigInteger().with_variant(db.Integer, "sqlite"),
    primary_key=True,
    autoincrement=True
)
    name = db.Column(db.String(180), nullable=False)
    slug = db.Column(db.String(100), nullable=False, unique=True)
    status = db.Column(db.String(30), nullable=False, default="active")
    timezone = db.Column(db.String(64), nullable=False, default="America/Mazatlan")
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    # TEN-ADM: estado administrativo (independiente de la suscripción y de las cuentas personales).
    # active | suspended | archived (baja lógica: los datos se conservan).
    status_reason = db.Column(db.String(500), nullable=True)
    status_changed_at = db.Column(db.DateTime, nullable=True)
    status_changed_by = db.Column(db.BigInteger, db.ForeignKey("users.id"), nullable=True)
    archived_at = db.Column(db.DateTime, nullable=True)
