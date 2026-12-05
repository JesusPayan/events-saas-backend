"""AGENDA-DASH-01: tablero y reportes básicos de EasiAcc Agenda (con sesión, ``X-Tenant-ID``, app Agenda).

- ``GET /agenda/dashboard`` (``agenda.reports.read``): indicadores del periodo contra el anterior, hoy, series,
  servicios, profesionales, origen y sucursales. Filtros ``from``, ``to``, ``branch_id``, ``professional_id``.
- ``GET /agenda/reports/appointments.csv`` (``agenda.reports.export``): citas del periodo (filtro ``status``).
- ``GET /agenda/reports/payments.csv`` (``agenda.reports.export``): cobros por fecha de pago.
"""
from flask import Blueprint, Response, g, jsonify, request

from app.extensions import db
from app.security import tenant_permission
from app.services import agenda_dashboard_service as svc
from app.services.branch_service import BranchError
from app.services.inventory_csv_export import build_csv
from app.services.suite_service import require_app

bp = Blueprint("agenda_reports", __name__)


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


def _csv(rows, columns, filename):
    body = "﻿" + build_csv(rows, columns)
    return Response(body, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


@bp.get("/agenda/dashboard")
@tenant_permission("agenda.reports.read")
@require_app("agenda")
def dashboard():
    try:
        return jsonify(svc.dashboard(g.tenant_id, request.args)), 200
    except BranchError as exc:
        return _error(exc)


@bp.get("/agenda/reports/appointments.csv")
@tenant_permission("agenda.reports.export")
@require_app("agenda")
def appointments_csv():
    try:
        rows, filename = svc.appointments_export(g.tenant_id, request.args)
    except BranchError as exc:
        return _error(exc)
    return _csv(rows, svc.APPOINTMENT_COLUMNS, filename)


@bp.get("/agenda/reports/payments.csv")
@tenant_permission("agenda.reports.export")
@require_app("agenda")
def payments_csv():
    try:
        rows, filename = svc.payments_export(g.tenant_id, request.args)
    except BranchError as exc:
        return _error(exc)
    return _csv(rows, svc.PAYMENT_COLUMNS, filename)
