"""AGENDA-BOOKING-02: reservas simultáneas contra MySQL y la API real (sin doble reserva).

Requiere la base de pruebas MySQL y la API de pruebas en 127.0.0.1:5001 (igual que el resto de ``integration``).
Cada prueba crea su propia sucursal, servicio y profesionales con un sufijo único.
"""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
import requests
from sqlalchemy import func, select

from app.extensions import db
from app.models.agenda_booking import AgendaAppointment
from app.models.billing import BillingPlan, BillingPlanEntitlement, BillingPlanPrice, TenantSubscription
from app.models.identity import Membership, Permission, RolePermission
from app.models.modules import FeatureFlag

PERMISSIONS = ("agenda.read", "agenda.create", "agenda.update", "agenda.branches.manage", "agenda.resources.manage",
               "agenda.services.manage", "agenda.professionals.manage", "agenda.settings.manage")
PLAN_CODE = "agenda-ci-concurrency"
DAY = "2031-03-03"
THREADS = 6


def _grant_agenda(tenant_id, user_id):
    """Bandera, suscripción de Agenda vigente y permisos ``agenda.*`` para el usuario de pruebas (idempotente)."""
    flag = db.session.get(FeatureFlag, "suite.agenda")
    previous = flag.enabled if flag is not None else None
    if flag is None:
        db.session.add(FeatureFlag(code="suite.agenda", enabled=True))
    else:
        flag.enabled = True
    plan = db.session.scalar(select(BillingPlan).where(BillingPlan.code == PLAN_CODE))
    if plan is None:
        plan = BillingPlan(code=PLAN_CODE, name="Agenda CI", product_code="agenda")
        db.session.add(plan)
        db.session.flush()
        db.session.add(BillingPlanPrice(plan_id=plan.id, currency="MXN", billing_interval="month",
                                        amount=Decimal("1.00")))
        for feature in ("agenda.access", "agenda.branches", "agenda.professionals"):
            db.session.add(BillingPlanEntitlement(plan_id=plan.id, feature_code=feature, limit_value=None))
        db.session.flush()
    price = db.session.scalar(select(BillingPlanPrice).where(BillingPlanPrice.plan_id == plan.id))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    sub = db.session.scalar(select(TenantSubscription).where(
        TenantSubscription.tenant_id == tenant_id, TenantSubscription.product_code == "agenda",
        TenantSubscription.status.in_(("trialing", "active"))))
    if sub is None:
        sub = TenantSubscription(tenant_id=tenant_id, plan_price_id=price.id, product_code="agenda", status="trialing")
        db.session.add(sub)
    sub.current_period_start, sub.current_period_end = now - timedelta(days=1), now + timedelta(days=30)
    sub.trial_ends_at = now + timedelta(days=30)
    role_id = db.session.scalar(select(Membership.role_id).where(Membership.tenant_id == tenant_id,
                                                                 Membership.user_id == user_id))
    for code in PERMISSIONS:
        perm = db.session.scalar(select(Permission).where(Permission.code == code))
        if perm is None:
            perm = Permission(code=code)
            db.session.add(perm)
            db.session.flush()
        if db.session.get(RolePermission, (role_id, perm.id)) is None:
            db.session.add(RolePermission(role_id=role_id, permission_id=perm.id))
    db.session.commit()
    return previous


@pytest.fixture
def agenda_world(flask_app, test_context):
    base_url = os.getenv("API_BASE_URL", "http://127.0.0.1:5001/api/v1").rstrip("/")
    parsed = urlsplit(base_url)
    if parsed.hostname not in ("127.0.0.1", "localhost") or parsed.port not in (5001, 5002):
        pytest.fail("API_BASE_URL debe apuntar al servidor local de pruebas")
    with flask_app.app_context():
        try:
            previous = _grant_agenda(test_context["tenant_id"], test_context["user_id"])
        finally:
            db.session.remove()
    headers = {"Authorization": f"Bearer {test_context['token']}", "X-Tenant-ID": str(test_context["tenant_id"]),
               "Content-Type": "application/json"}

    def call(method, path, body=None, expected=(200, 201)):
        r = requests.request(method, f"{base_url}{path}", json=body, headers=headers, timeout=30)
        assert r.status_code in expected, (path, r.status_code, r.text[:300])
        return r.json()

    suffix = uuid4().hex[:8]
    branch = call("POST", "/agenda/branches", {"name": f"CI {suffix}", "timezone": "America/Mazatlan"})
    call("PUT", f"/agenda/branches/{branch['id']}/schedule", {"intervals": [
        {"weekday": d, "opens_at": "09:00", "closes_at": "20:00"} for d in range(7)]})
    call("POST", "/agenda/resources", {"branch_id": branch["id"], "name": f"Silla {suffix}", "resource_type": "chair"})
    service = call("POST", "/agenda/services", {
        "name": f"Corte CI {suffix}", "duration_minutes": 30, "price": "150", "branch_ids": [branch["id"]],
        "resources": [{"resource_type": "chair", "quantity": 1}]})
    pros = []
    for name in ("Ana", "Bruno"):
        p = call("POST", "/agenda/professionals", {"display_name": f"{name} {suffix}", "branch_ids": [branch["id"]],
                                                    "services": [{"service_id": service["id"]}]})
        call("PUT", f"/agenda/professionals/{p['id']}/schedule", {"intervals": [
            {"branch_id": branch["id"], "weekday": d, "opens_at": "09:00", "closes_at": "20:00"} for d in range(7)]})
        pros.append(p["id"])
    yield {"base_url": base_url, "headers": headers, "branch": branch["id"], "service": service["id"], "pros": pros,
           "tenant_id": test_context["tenant_id"], "suffix": suffix}
    with flask_app.app_context():
        try:
            flag = db.session.get(FeatureFlag, "suite.agenda")
            if previous is not None and flag is not None:
                flag.enabled = previous
                db.session.commit()
        finally:
            db.session.remove()


def _payload(w, hhmm_utc, professional_id=None, index=0):
    body = {"branch_id": w["branch"], "service_id": w["service"], "start_at": f"{DAY}T{hhmm_utc}:00Z",
            "client": {"first_name": f"Concurrente {index}", "phone": f"669{index:07d}"}}
    if professional_id:
        body["professional_id"] = professional_id
    return body


def _race(w, bodies, extra_headers=None):
    barrier = Barrier(len(bodies))

    def post(body):
        barrier.wait(timeout=10)
        r = requests.post(f"{w['base_url']}/agenda/appointments", json=body,
                          headers={**w["headers"], **(extra_headers or {})}, timeout=60)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, r.text[:300]

    with ThreadPoolExecutor(max_workers=len(bodies)) as pool:
        return list(pool.map(post, bodies))


def _count(flask_app, w):
    with flask_app.app_context():
        try:
            return db.session.scalar(select(func.count()).select_from(AgendaAppointment).where(
                AgendaAppointment.tenant_id == w["tenant_id"], AgendaAppointment.branch_id == w["branch"]))
        finally:
            db.session.remove()


def test_same_professional_same_slot_only_one_wins(agenda_world, flask_app):
    w = agenda_world
    results = _race(w, [_payload(w, "17:00", w["pros"][0], i) for i in range(THREADS)])
    codes = sorted(code for code, _ in results)
    assert codes == [201] + [409] * (THREADS - 1), results
    assert all(body["error"] == "slot_unavailable" for code, body in results if code == 409), results
    assert _count(flask_app, w) == 1


def test_shared_resource_blocks_parallel_bookings_of_different_professionals(agenda_world, flask_app):
    w = agenda_world
    # Una sola silla: Ana y Bruno están libres, pero solo una cita puede ocupar la silla a esa hora.
    bodies = [_payload(w, "18:00", w["pros"][i % 2], i) for i in range(THREADS)]
    results = _race(w, bodies)
    assert sorted(code for code, _ in results) == [201] + [409] * (THREADS - 1), results
    assert _count(flask_app, w) == 1


def test_any_professional_requests_never_overbook(agenda_world, flask_app):
    w = agenda_world
    results = _race(w, [_payload(w, "19:00", None, i) for i in range(THREADS)])
    assert [code for code, _ in results].count(201) == 1, results  # la silla limita a una cita
    assert _count(flask_app, w) == 1


def test_same_idempotency_key_creates_one_appointment(agenda_world, flask_app):
    w = agenda_world
    body = _payload(w, "20:00", w["pros"][0], 0)
    results = _race(w, [body] * 4, {"Idempotency-Key": f"ci-{w['suffix']}"})
    ok = [b for code, b in results if code == 201]
    assert ok and len({b["id"] for b in ok}) == 1, results
    assert all(b["error"] in ("idempotency_retry_required", "slot_unavailable") for code, b in results
               if code != 201), results
    assert _count(flask_app, w) == 1


def test_block_and_booking_race_never_both_win(agenda_world, flask_app):
    """AGENDA-CALENDAR-01: bloqueos y reservas simultáneas del mismo profesional y horario (varias rondas)."""
    w = agenda_world
    rounds = ["16:00", "16:30", "22:00", "22:30", "23:00"]  # 09:00–16:00 en Mazatlán

    def post(item):
        kind, body, barrier = item
        barrier.wait(timeout=10)
        path = "/agenda/appointments" if kind == "book" else "/agenda/blocks"
        r = requests.post(f"{w['base_url']}{path}", json=body, headers=w["headers"], timeout=60)
        return kind, r.status_code, r.json()

    for n, hhmm in enumerate(rounds):
        h, m = map(int, hhmm.split(":"))
        end = f"{h + (m + 30) // 60:02d}:{(m + 30) % 60:02d}"
        barrier = Barrier(8)
        items = [("book", _payload(w, hhmm, w["pros"][0], n * 10 + i), barrier) for i in range(4)]
        items += [("block", {"branch_id": w["branch"], "professional_id": w["pros"][0],
                             "starts_at": f"{DAY}T{hhmm}:00Z", "ends_at": f"{DAY}T{end}:00Z",
                             "reason": f"Carrera {n}-{i}"}, barrier) for i in range(4)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(post, items))
        booked = [r for r in results if r[0] == "book" and r[1] == 201]
        blocked = [r for r in results if r[0] == "block" and r[1] == 201]
        assert len(booked) <= 1, (hhmm, results)
        assert not (booked and blocked), (hhmm, results)  # o gana una cita o ganan los bloqueos, nunca ambos
        assert booked or blocked, (hhmm, results)
        for kind, code, body in results:
            if code != 201:
                assert body["error"] in ("slot_unavailable", "block_overlaps_appointments", "booking_busy_retry"), \
                    (hhmm, results)


def test_block_waits_for_a_booking_in_progress_and_sees_it(agenda_world, flask_app):
    """AGENDA-CALENDAR-01 (determinista): con la fila del profesional bloqueada por una reserva en curso, crear un
    bloqueo **espera**; cuando la reserva confirma, el bloqueo ve la cita y responde 409. Sin ``FOR UPDATE`` en
    ``create_block`` el bloqueo revisa las citas antes de esperar y se guarda encima de la cita (201; comprobado)."""
    import threading
    import time
    from sqlalchemy import text

    w = agenda_world
    pro_id = w["pros"][0]
    start = datetime(2031, 3, 3, 18, 30)
    with flask_app.app_context():
        try:
            conn = db.engine.connect()
            tx = conn.begin()
            conn.execute(text("SELECT id FROM agenda_professionals WHERE id = :id FOR UPDATE"), {"id": pro_id})
            outcome = {}

            def create_block():
                r = requests.post(f"{w['base_url']}/agenda/blocks", headers=w["headers"], timeout=60, json={
                    "branch_id": w["branch"], "professional_id": pro_id, "starts_at": f"{DAY}T18:30:00Z",
                    "ends_at": f"{DAY}T19:00:00Z", "reason": "Prueba de espera"})
                outcome["status"], outcome["body"] = r.status_code, r.json()

            worker = threading.Thread(target=create_block)
            worker.start()
            time.sleep(1.5)
            assert worker.is_alive(), f"el bloqueo no esperó al profesional bloqueado: {outcome}"
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            conn.execute(text(
                "INSERT INTO agenda_appointments (tenant_id, branch_id, professional_id, service_id, status, start_at,"
                " end_at, occupied_from, occupied_until, source, created_at, updated_at) VALUES (:t, :b, :p, :s,"
                " 'confirmed', :st, :en, :st, :en, 'panel', :now, :now)"),
                {"t": w["tenant_id"], "b": w["branch"], "p": pro_id, "s": w["service"], "st": start,
                 "en": start + timedelta(minutes=30), "now": now})
            tx.commit()
            worker.join(timeout=30)
            assert outcome["status"] == 409 and outcome["body"]["error"] == "block_overlaps_appointments", outcome
        finally:
            conn.close()
            db.session.remove()


def test_series_and_single_bookings_race_never_overbook(agenda_world, flask_app):
    """AGENDA-CALENDAR-02: 3 series semanales (todo o nada) contra 3 reservas sueltas de la 2.ª fecha, mismo profesional
    y la única silla. O gana una serie completa o gana una reserva suelta; nunca se empalman."""
    w = agenda_world
    week2 = (date.fromisoformat(DAY) + timedelta(weeks=1)).isoformat()
    bodies = []
    for i in range(3):
        bodies.append(("recurring", {**_payload(w, "17:30", w["pros"][0], i),
                                     "recurrence": {"frequency": "weekly", "count": 3}}))
        single = _payload(w, "17:30", w["pros"][0], 10 + i)
        single["start_at"] = f"{week2}T17:30:00Z"
        bodies.append(("single", single))
    barrier = Barrier(len(bodies))

    def post(item):
        kind, body = item
        barrier.wait(timeout=10)
        url = f"{w['base_url']}/agenda/appointments" + ("/recurring" if kind == "recurring" else "")
        r = requests.post(url, json=body, headers=w["headers"], timeout=60)
        return kind, r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=len(bodies)) as pool:
        results = list(pool.map(post, bodies))
    won = [(kind, body) for kind, code, body in results if code == 201]
    assert len(won) == 1, results
    assert all(body["error"] in ("slot_unavailable", "series_unavailable", "booking_busy_retry")
               for _, code, body in results if code != 201), results
    assert _count(flask_app, w) == (3 if won[0][0] == "recurring" else 1)


def test_public_and_panel_bookings_race_never_overbook(agenda_world, flask_app):
    """AGENDA-PUBLIC-01: 5 reservas del portal público (sin sesión) contra 1 del panel, mismo horario, ambos
    profesionales y la única silla. Gana exactamente una; el portal usa el mismo bloqueo que el panel."""
    import time
    from zoneinfo import ZoneInfo
    w = agenda_world
    headers = w["headers"]
    slug = f"ci-{w['suffix']}"
    r = requests.put(f"{w['base_url']}/agenda/booking-page", json={"slug": slug, "enabled": True, "privacy_url": "https://ci.example/privacidad"}, headers=headers,
                     timeout=30)
    assert r.status_code == 200, r.text[:300]
    page = requests.get(f"{w['base_url']}/public/agenda/{slug}", timeout=30).json()
    assert page["branches"], page
    day = (datetime.now(ZoneInfo("America/Mazatlan")) + timedelta(days=3)).date().isoformat()
    start = f"{day}T17:30:00Z"  # 10:30 en Mazatlán
    time.sleep(3.2)  # tiempo mínimo de llenado del formulario
    items = [("public", {"branch_id": w["branch"], "service_id": w["service"], "start_at": start,
                         "client": {"first_name": f"Portal {i}", "phone": f"669{i:07d}",
                                    "email": f"portal{i}-{w['suffix']}@correo.mx"},
                         "form_token": page["form_token"], "accept_terms": True}) for i in range(5)]
    items.append(("panel", {**_payload(w, "17:30", index=99), "start_at": start}))
    barrier = Barrier(len(items))

    def post(item):
        kind, body = item
        barrier.wait(timeout=10)
        if kind == "public":
            r = requests.post(f"{w['base_url']}/public/agenda/{slug}/bookings", json=body, timeout=60)
        else:
            r = requests.post(f"{w['base_url']}/agenda/appointments", json=body, headers=headers, timeout=60)
        return kind, r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=len(items)) as pool:
        results = list(pool.map(post, items))
    assert [code for _, code, _ in results].count(201) == 1, results
    assert all(body["error"] in ("slot_unavailable", "booking_busy_retry")
               for _, code, body in results if code != 201), results
    assert _count(flask_app, w) == 1
    requests.put(f"{w['base_url']}/agenda/booking-page", json={"enabled": False}, headers=headers, timeout=30)
