"""FIN-02: rol de plataforma «Finanzas» (solo lectura de finanzas y métricas de EasiAcc)."""
from datetime import datetime
from zoneinfo import ZoneInfo

from tests.test_identity import client  # noqa: F401
from tests.test_roles_catalog import audit_actions, grant, login, make_owner, owner

TODAY = datetime.now(ZoneInfo("America/Mazatlan")).date().isoformat()


def test_finance_role_reads_platform_finances_only(client):
    owner(client, "fin2-root@example.test", "fin2-root")
    make_owner(client, "fin2-root@example.test")
    h_root = login(client, "fin2-root@example.test")
    owner(client, "fin2-cfo@example.test", "fin2-cfo")
    owner(client, "fin2-adm@example.test", "fin2-adm")

    roles = client.get("/api/v1/platform/roles", headers=h_root).json
    assert "finance" in roles["assignable"]
    r = grant(client, h_root, "fin2-cfo@example.test", "finance")
    assert r.status_code in (200, 201), r.json
    assert "platform_role.grant" in audit_actions(client)
    h_cfo = login(client, "fin2-cfo@example.test")

    # Consulta finanzas, movimientos y métricas.
    assert client.get(f"/api/v1/platform/finance/summary?from={TODAY}&to={TODAY}", headers=h_cfo).status_code == 200
    assert client.get(f"/api/v1/platform/finance/movements?from={TODAY}&to={TODAY}", headers=h_cfo).status_code == 200
    assert client.get("/api/v1/platform/metrics", headers=h_cfo).status_code == 200
    # No registra egresos ni administra empresas, precios, cobros o roles.
    assert client.post("/api/v1/platform/finance/expenses", json={
        "expense_date": TODAY, "amount": "10.00", "category": "otros", "description": "x"},
        headers=h_cfo).status_code == 403
    for path in ("/api/v1/platform/organizations", "/api/v1/platform/roles"):
        assert client.get(path, headers=h_cfo).status_code == 403, path

    # Un administrador de plataforma no puede asignar «Finanzas»; solo el dueño.
    assert grant(client, h_root, "fin2-adm@example.test", "platform_admin").status_code in (200, 201)
    h_adm = login(client, "fin2-adm@example.test")
    assert "finance" not in client.get("/api/v1/platform/roles", headers=h_adm).json["assignable"]
    assert grant(client, h_adm, "fin2-root@example.test", "finance").status_code == 403

    # Soporte y Auditoría siguen reservados.
    r = grant(client, h_root, "fin2-adm@example.test", "support")
    assert r.status_code == 422 and r.json["error"] == "role_not_enabled"
