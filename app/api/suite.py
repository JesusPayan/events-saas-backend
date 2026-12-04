"""AGENDA-CORE-01: API de EasiAcc Suite (selector de aplicaciones y terminología)."""
from flask import Blueprint, g, jsonify, request

from app.security import tenant_permission
from app.services import suite_service
from app.services.suite_service import SuiteError
from app.suite_registry import APPS_BY_CODE

bp = Blueprint("suite", __name__)


def _error(exc):
    return jsonify(error=exc.code, **exc.extra), exc.status


@bp.get("/suite/apps")
@tenant_permission("tenant.read")
def list_apps():
    return jsonify(items=suite_service.list_apps(g.tenant_id)), 200


@bp.get("/suite/apps/<string:app_code>/access")
@tenant_permission("tenant.read")
def app_access(app_code):
    if app_code not in APPS_BY_CODE:
        return jsonify(error="app_not_found"), 404
    allowed, reason = suite_service.app_access(g.tenant_id, app_code)
    return jsonify(app=app_code, allowed=allowed, reason=reason), 200


# Terminología de Agenda: lectura con acceso a la agenda; cambios con su permiso de configuración.
@bp.get("/suite/terminology/agenda")
@tenant_permission("agenda.read")
@suite_service.require_app("agenda")
def get_agenda_terminology():
    return jsonify(suite_service.get_terminology(g.tenant_id, "agenda")), 200


@bp.put("/suite/terminology/agenda")
@tenant_permission("agenda.settings.manage")
@suite_service.require_app("agenda")
def set_agenda_terminology():
    try:
        result = suite_service.set_terminology(g.tenant_id, "agenda", g.user.id, request.get_json(silent=True))
    except SuiteError as exc:
        return _error(exc)
    return jsonify(result), 200
