# Migración y rollback v1.4.0 (FIN-01 / TEN-ADM)

## Migración `c09000000001` (aditiva)
- Crea `finance_expenses` y `finance_expense_revisions` vacías (no se generan movimientos para la historia).
- Agrega `billing_mp_payments.reversed_at` y en `tenants`: `status_reason`, `status_changed_at`,
  `status_changed_by`, `archived_at` (todas nulas).
- Otorga `finance.read` y `finance.manage` a los roles `owner` y `admin` existentes.

```bash
flask db upgrade          # c08000000001 → c09000000001
```
Verificación: `SELECT COUNT(*) FROM finance_expenses;` → 0; usuarios owner/admin ven «Finanzas» en el menú.

**Probado** en la base de pruebas con datos preexistentes (233 empresas): upgrade → downgrade → upgrade sin errores;
en la base de desarrollo: upgrade. **No ejecutado en producción.**

## Orden de despliegue
1. Respaldo de la base de datos (y prueba de restauración).
2. Backend (incluye la migración). Es compatible con el frontend v1.3.0, salvo que suspender sin motivo responde `422`.
3. Frontend v1.4.0.

## Rollback
- `flask db downgrade c08000000001` y desplegar v1.3.0.
- **Pérdida de datos:** se eliminan los egresos capturados y su historial (exportarlos a CSV antes),
  las fechas de reverso y los motivos de estado. Las empresas archivadas pasan a `suspended` (v1.3.0 no conoce
  el archivo) para que sigan bloqueadas. Los eventos de `audit_events` se conservan.
