"""AGENDA-DASH-01: tablero y reportes básicos de EasiAcc Agenda (con sesión, ``X-Tenant-ID``, app Agenda).

- ``GET /agenda/dashboard`` (``agenda.reports.read``): indicadores del periodo contra el anterior, hoy, series,
  servicios, profesionales, origen y sucursales. Filtros ``from``, ``to``, ``branch_id``, ``professional_id``.
- ``GET /agenda/reports/appointments.csv`` (``agenda.reports.export``): citas del periodo (filtro ``status``).
- ``GET /agenda/reports/payments.csv`` (``agenda.reports.export``): cobros por fecha de pago.
- AGENDA-EXPORT-01: las mismas dos exportaciones en Excel (``appointments.xlsx``, ``payments.xlsx``), con los mismos
  filtros, permiso y límite; los importes van como números.
"""
from flask import Blueprint, Response, g, jsonify, request

from app.extensions import db
from app.security import tenant_permission
from app.services import agenda_dashboard_service as svc
from app.services import agenda_reports_service as reports
from app.services.branch_service import BranchError
from app.services.inventory_csv_export import build_csv
from app.services.inventory_excel_export import build_excel
from app.services.suite_service import require_app

bp = Blueprint("agenda_reports", __name__)


def _error(exc):
    db.session.rollback()
    return jsonify(error=exc.code, **exc.extra), exc.status


def _csv(rows, columns, filename):
    body = "﻿" + build_csv(rows, columns)
    return Response(body, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


EXCEL_MIMETYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
APPOINTMENT_NUMBERS = ("price", "paid")
PAYMENT_NUMBERS = ("amount", "refunded", "net")


def _xlsx(rows, columns, filename, sheet, numbers):
    body = build_excel(rows, columns, sheet_name=sheet, number_columns=numbers)
    filename = filename[:-4] + ".xlsx" if filename.endswith(".csv") else filename
    return Response(body, mimetype=EXCEL_MIMETYPE,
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


@bp.get("/agenda/reports/appointments.xlsx")
@tenant_permission("agenda.reports.export")
@require_app("agenda")
def appointments_xlsx():
    try:
        rows, filename = svc.appointments_export(g.tenant_id, request.args)
    except BranchError as exc:
        return _error(exc)
    return _xlsx(rows, svc.APPOINTMENT_COLUMNS, filename, "Citas", APPOINTMENT_NUMBERS)


@bp.get("/agenda/reports/payments.xlsx")
@tenant_permission("agenda.reports.export")
@require_app("agenda")
def payments_xlsx():
    try:
        rows, filename = svc.payments_export(g.tenant_id, request.args)
    except BranchError as exc:
        return _error(exc)
    return _xlsx(rows, svc.PAYMENT_COLUMNS, filename, "Cobros", PAYMENT_NUMBERS)


# ------------------------------------------------------------------------------------------------ AGENDA-REPORTS-01
# Reportes avanzados: asistencia, clientes, demanda e ingresos (``agenda.reports.read``) y la tabla principal de cada
# uno en CSV o Excel (``agenda.reports.export``). Rutas literales (sin convertidores) para OpenAPI y la barrida QA-01.

def _advanced(kind):
    def view():
        try:
            return jsonify(reports.REPORTS[kind](g.tenant_id, request.args)), 200
        except BranchError as exc:
            return _error(exc)
    return view


def _advanced_export(kind, fmt):
    def view():
        try:
            rows, spec, name = reports.export(kind, g.tenant_id, request.args)
        except BranchError as exc:
            return _error(exc)
        if fmt == "csv":
            return _csv(rows, spec["columns"], f"{name}.csv")
        return _xlsx(rows, spec["columns"], f"{name}.xlsx", spec["sheet"], spec["numbers"])
    return view


for _kind in reports.REPORTS:
    bp.add_url_rule(f"/agenda/reports/{_kind}", f"report_{_kind}",
                    tenant_permission("agenda.reports.read")(require_app("agenda")(_advanced(_kind))),
                    methods=["GET"])
    for _fmt in ("csv", "xlsx"):
        bp.add_url_rule(f"/agenda/reports/{_kind}.{_fmt}", f"report_{_kind}_{_fmt}",
                        tenant_permission("agenda.reports.export")(require_app("agenda")(_advanced_export(_kind, _fmt))),
                        methods=["GET"])
