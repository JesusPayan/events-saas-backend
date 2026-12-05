"""AGENDA-NOTIF-01: avisos a los clientes de Agenda.

Panel (con sesión, ``X-Tenant-ID``, app Agenda):
- ``GET /agenda/notification-settings`` (``agenda.read``) y ``PATCH`` (``agenda.settings.manage``): correo,
  recordatorios de 24 h y 2 h, WhatsApp (si la plataforma lo ofrece) y mensaje adicional.
- ``GET /agenda/appointments/<id>/notifications`` (``agenda.read``): avisos de la cita (destinatario enmascarado).
- ``POST /agenda/appointments/<id>/notifications/resend`` (``agenda.update``): reenvía al cliente los datos vigentes.

El envío lo hace el cron ``flask agenda notifications`` (encola recordatorios y envía la cola).
"""
from flask import Blueprint, g, jsonify, request

from app.extensions import db
from app.security import tenant_permission
from app.services import agenda_notification_service as svc
from app.services.branch_service import BranchError
from app.services.suite_service import require_app

bp = Blueprint("agenda_notifications", __name__)


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


@bp.get("/agenda/notification-settings")
@tenant_permission("agenda.read")
@require_app("agenda")
def get_settings():
    return jsonify(svc.serialize_settings(g.tenant_id)), 200


@bp.patch("/agenda/notification-settings")
@tenant_permission("agenda.settings.manage")
@require_app("agenda")
def update_settings():
    try:
        data = svc.update_settings(g.tenant_id, g.user.id, request.get_json(silent=True))
        db.session.commit()
    except BranchError as exc:
        return _error(exc)
    return jsonify(data), 200


@bp.get("/agenda/appointments/<int:appointment_id>/notifications")
@tenant_permission("agenda.read")
@require_app("agenda")
def list_notifications(appointment_id):
    try:
        data = svc.list_for_appointment(g.tenant_id, appointment_id)
        db.session.rollback()
    except BranchError as exc:
        return _error(exc)
    return jsonify(data), 200


@bp.post("/agenda/appointments/<int:appointment_id>/notifications/resend")
@tenant_permission("agenda.update")
@require_app("agenda")
def resend(appointment_id):
    try:
        data = svc.resend_summary(g.tenant_id, appointment_id, g.user.id)
        db.session.commit()
    except BranchError as exc:
        return _error(exc)
    return jsonify({"notifications": data}), 202
