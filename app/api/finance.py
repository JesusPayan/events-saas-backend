"""FIN-01: API de finanzas de la empresa y de la plataforma.

- Empresa: la empresa se resuelve en ``tenant_permission`` (sesión + membresía); nunca se acepta
  un ``tenant_id`` del cliente. ``finance.read`` para consultar y exportar; ``finance.manage``
  para registrar, corregir o anular egresos. Los accesos delegados no incluyen finanzas.
- Plataforma: ``platform.finance.read`` / ``platform.finance.manage``. Un permiso global no da
  acceso a los egresos privados de ninguna empresa.
"""
from flask import Blueprint, Response, g, jsonify, request

from app.extensions import db
from app.security import platform_permission, tenant_permission
from app.services import finance_service as fin
from app.services.api_idempotency import acquire_idempotency, complete_idempotency
from app.services.finance_service import FinanceError
from app.services.inventory_csv_export import build_csv

bp = Blueprint("finance", __name__)


def _error(exc):
    return jsonify(error=exc.code, **exc.extra), exc.status


def _page():
    page = request.args.get("page", 1, type=int) or 1
    per_page = min(max(request.args.get("per_page", 25, type=int) or 25, 1), 100)
    return max(page, 1), per_page


def _filters_echo(filters):
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in filters.items()}


def _csv(rows, scope, filename):
    body = "﻿" + build_csv(fin.csv_rows(rows, scope=scope), fin.CSV_COLUMNS)
    return Response(body, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"',
                             "Cache-Control": "no-store"})


# ----------------------------------------------------------------------------
# Empresa
# ----------------------------------------------------------------------------

@bp.get("/finance/options")
@tenant_permission("finance.read")
def tenant_options():
    return jsonify(fin.options("tenant")), 200


@bp.get("/finance/summary")
@tenant_permission("finance.read")
def tenant_summary():
    try:
        filters = fin.parse_filters(request.args, fin.tenant_zone(g.tenant_id), scope="tenant")
    except FinanceError as exc:
        return _error(exc)
    rows = fin.tenant_movements(g.tenant_id, filters)
    return jsonify(filters=_filters_echo(filters), totals=fin.totals(rows),
                   receivables=fin.tenant_receivables(g.tenant_id), notes=fin.tenant_notes(g.tenant_id)), 200


@bp.get("/finance/movements")
@tenant_permission("finance.read")
def tenant_movements():
    try:
        filters = fin.parse_filters(request.args, fin.tenant_zone(g.tenant_id), scope="tenant")
    except FinanceError as exc:
        return _error(exc)
    page, per_page = _page()
    rows = fin.tenant_movements(g.tenant_id, filters)
    return jsonify(filters=_filters_echo(filters), totals=fin.totals(rows), **fin.paginate(rows, page, per_page)), 200


@bp.get("/finance/movements.csv")
@tenant_permission("finance.read")
def tenant_movements_csv():
    try:
        filters = fin.parse_filters(request.args, fin.tenant_zone(g.tenant_id), scope="tenant")
    except FinanceError as exc:
        return _error(exc)
    rows = fin.tenant_movements(g.tenant_id, filters)
    return _csv(rows, "tenant", f"finanzas_{filters['from']}_{filters['to']}.csv")


@bp.post("/finance/expenses")
@tenant_permission("finance.manage")
def tenant_create_expense():
    body = request.get_json(silent=True)
    idem = acquire_idempotency(g.tenant_id, "finance.expense.create", "finance_expenses", body)
    if idem.error:
        db.session.rollback()
        return jsonify(error=idem.error), 409 if idem.error != "invalid_idempotency_key" else 400
    if idem.replay_status is not None:
        db.session.rollback()
        return jsonify(idem.replay_body), idem.replay_status
    try:
        expense = fin.create_expense("tenant", g.tenant_id, g.user.id, body, fin.tenant_zone(g.tenant_id))
        payload = {"expense": fin.expense_dict(expense, events=fin._event_names([expense.event_id]))}
        complete_idempotency(idem.record, 201, payload)
        db.session.commit()
    except FinanceError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(payload), 201


@bp.get("/finance/expenses/<int:expense_id>")
@tenant_permission("finance.read")
def tenant_get_expense(expense_id):
    try:
        expense = fin.get_expense("tenant", g.tenant_id, expense_id)
    except FinanceError as exc:
        return _error(exc)
    return jsonify(expense=fin.expense_dict(expense, events=fin._event_names([expense.event_id])),
                   history=fin.expense_history(expense)), 200


@bp.patch("/finance/expenses/<int:expense_id>")
@tenant_permission("finance.manage")
def tenant_update_expense(expense_id):
    try:
        expense, changed = fin.update_expense("tenant", g.tenant_id, g.user.id, expense_id,
                                              request.get_json(silent=True), fin.tenant_zone(g.tenant_id))
        db.session.commit()
    except FinanceError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(expense=fin.expense_dict(expense, events=fin._event_names([expense.event_id])), changed=changed), 200


@bp.post("/finance/expenses/<int:expense_id>/void")
@tenant_permission("finance.manage")
def tenant_void_expense(expense_id):
    try:
        expense, changed = fin.void_expense("tenant", g.tenant_id, g.user.id, expense_id, request.get_json(silent=True))
        db.session.commit()
    except FinanceError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(expense=fin.expense_dict(expense), changed=changed), 200


# ----------------------------------------------------------------------------
# Plataforma (EasiAcc)
# ----------------------------------------------------------------------------

@bp.get("/platform/finance/options")
@platform_permission("platform.finance.read")
def platform_options():
    return jsonify(fin.options("platform")), 200


@bp.get("/platform/finance/summary")
@platform_permission("platform.finance.read")
def platform_summary():
    try:
        filters = fin.parse_filters(request.args, fin.platform_zone(), scope="platform")
    except FinanceError as exc:
        return _error(exc)
    rows = fin.platform_movements(filters)
    return jsonify(filters=_filters_echo(filters), totals=fin.totals(rows), notes=fin.platform_notes()), 200


@bp.get("/platform/finance/movements")
@platform_permission("platform.finance.read")
def platform_movements():
    try:
        filters = fin.parse_filters(request.args, fin.platform_zone(), scope="platform")
    except FinanceError as exc:
        return _error(exc)
    page, per_page = _page()
    rows = fin.platform_movements(filters)
    return jsonify(filters=_filters_echo(filters), totals=fin.totals(rows), **fin.paginate(rows, page, per_page)), 200


@bp.get("/platform/finance/movements.csv")
@platform_permission("platform.finance.read")
def platform_movements_csv():
    try:
        filters = fin.parse_filters(request.args, fin.platform_zone(), scope="platform")
    except FinanceError as exc:
        return _error(exc)
    return _csv(fin.platform_movements(filters), "platform",
                f"finanzas_easiacc_{filters['from']}_{filters['to']}.csv")


@bp.post("/platform/finance/expenses")
@platform_permission("platform.finance.manage")
def platform_create_expense():
    try:
        expense = fin.create_expense("platform", None, g.user.id, request.get_json(silent=True), fin.platform_zone())
        db.session.commit()
    except FinanceError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(expense=fin.expense_dict(expense)), 201


@bp.get("/platform/finance/expenses/<int:expense_id>")
@platform_permission("platform.finance.read")
def platform_get_expense(expense_id):
    try:
        expense = fin.get_expense("platform", None, expense_id)
    except FinanceError as exc:
        return _error(exc)
    return jsonify(expense=fin.expense_dict(expense), history=fin.expense_history(expense)), 200


@bp.patch("/platform/finance/expenses/<int:expense_id>")
@platform_permission("platform.finance.manage")
def platform_update_expense(expense_id):
    try:
        expense, changed = fin.update_expense("platform", None, g.user.id, expense_id,
                                              request.get_json(silent=True), fin.platform_zone())
        db.session.commit()
    except FinanceError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(expense=fin.expense_dict(expense), changed=changed), 200


@bp.post("/platform/finance/expenses/<int:expense_id>/void")
@platform_permission("platform.finance.manage")
def platform_void_expense(expense_id):
    try:
        expense, changed = fin.void_expense("platform", None, g.user.id, expense_id, request.get_json(silent=True))
        db.session.commit()
    except FinanceError as exc:
        db.session.rollback()
        return _error(exc)
    return jsonify(expense=fin.expense_dict(expense), changed=changed), 200


# ----------------------------------------------------------------------------
# PLATFORM-ADV-01: métricas SaaS de EasiAcc
# ----------------------------------------------------------------------------

@bp.get("/platform/metrics")
@platform_permission("platform.finance.read")
def platform_saas_metrics():
    import re
    from datetime import date, datetime

    from app.services import saas_metrics_service as saas
    raw = request.args.get("month") or datetime.now(fin.platform_zone()).strftime("%Y-%m")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", raw):
        return jsonify(error="invalid_month"), 422
    month = date(int(raw[:4]), int(raw[5:]), 1)
    return jsonify(metrics=saas.saas_metrics(month), series=saas.revenue_series(12)), 200
