# Resultados de pruebas FIN-01 / TEN-ADM — 2026-11-28

| Suite | Antes | Después | Resultado |
|---|---|---|---|
| Backend `pytest` completo (MySQL + API en :5001) | 429 | **443 passed** (14 nuevas en `tests/test_fin01_finance.py`) | ✔ |
| Backend facturación (`tests/test_billing_*.py`) | — | 96 passed | ✔ |
| Frontend `npm test` | 23 | **27 pass** (4 nuevas en `tests/finance.test.mjs`) | ✔ |
| Frontend `ng build` | ✔ | ✔ (solo la advertencia CSS conocida) | ✔ |
| `pip-audit -r requirements.txt` | — | sin vulnerabilidades conocidas | ✔ |
| Migración `c09000000001` | — | upgrade → downgrade → upgrade en base de pruebas | ✔ |
| Respaldo lógico + restauración (MySQL 8 local, base de desarrollo) | — | conteos idénticos en 9 tablas, 3 s | ✔ (local, no producción) |

Ajuste a una prueba existente: `test_shared_catalog.py` ahora envía `reason` al suspender (el motivo es obligatorio).

## Casos cubiertos
- Solo dinero cobrado: pagos pendientes excluidos; anticipo + pago parcial; totales = movimientos filtrados (tipo, evento, moneda).
- Totales por moneda (MXN/USD) y periodo por fecha efectiva; validación de filtros.
- Suscripción como egreso de la empresa sin duplicados (notificación duplicada, captura manual bloqueada); reembolso compensa.
- Plataforma: ingresos, contracargo con movimiento original, pago rechazado sin ingreso, egresos propios, filtro por empresa,
  paginación; nunca incluye cobros ni egresos de empresas.
- Reversos anteriores a v1.4.0: informados, fuera de totales.
- Correcciones con motivo, versión (409 por versión vieja), anulación idempotente, historial y auditoría.
- Idempotencia de alta (`Idempotency-Key`), conflicto con otros datos.
- Aislamiento: otra empresa por listado, filtro `event_id`, ID directo (GET/PATCH/anular), evento ajeno, CSV, cambio de `X-Tenant-ID`.
- Permisos: owner/admin sí; staff/viewer no; permiso global no abre finanzas de empresas; empresa no entra a plataforma;
  administrador de plataforma sin finanzas.
- Ciclo activar → desactivar → reactivar → archivar → restaurar; sesiones previas bloqueadas; persona con dos empresas
  conserva la otra; listados y filtro de archivadas; detalle; auditoría con estado anterior/nuevo/motivo/resultado.
- Archivado bloqueado con renovación automática; suspender no toca suscripción ni pagos; permisos por transición; transición inválida.

## Navegador (Playwright, servidores locales)
Empresa: registrar egreso → corregir con motivo → historial → exportar CSV; móvil 390 px sin desplazamiento horizontal
de página; empresa → `/platform/finance` redirige a `/forbidden`. Plataforma: finanzas, alta de empresa, desactivar,
reactivar, archivar con confirmación del identificador, desaparece de activas y aparece en archivadas. Sin errores de API ni JS.

## No ejecutado
- Sandbox de Mercado Pago (no hay credenciales de prueba en este entorno): alta, renovación, rechazo y cancelación
  reales se validaron solo con las pruebas automatizadas que simulan las respuestas del proveedor.
- Restauración de un respaldo de producción con `deploy/scripts/restore-check.sh` (requiere Docker y el servidor).
- Lector de pantalla real; concurrencia real entre dos transacciones MySQL.
