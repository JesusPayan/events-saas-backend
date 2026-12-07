# AGENDA-DASH-01 — Sprint 12: tablero, reportes básicos e integración con Finanzas

Rama `feature/AGENDA-DASH-01` (backend y frontend), desde `development`. **Sin migración**: todo se deriva de las
citas y los cobros existentes; nada se guarda. Todo sigue detrás del acceso a Agenda (bandera `suite.agenda`
**apagada**). Sin cambios de precios ni de planes.

## Alcance entregado

| Funcionalidad | Estado |
|---|---|
| Tablero en el inicio de Agenda: hoy, indicadores contra el periodo anterior, cobrado neto, valor promedio, ocupación | Implementado y probado |
| Serie diaria, servicios más agendados, profesionales (con ocupación), origen y sucursales | Implementado y probado |
| Filtros por periodo (máximo 62 días), sucursal y profesional | Implementado y probado |
| Exportar citas y cobros a CSV (protegido contra fórmulas) | Implementado y probado |
| Cobros y reembolsos de citas como movimientos de Finanzas (FIN-01) | Implementado y probado |

**No incluido:** comisiones de profesionales (P1, después en AGENDA-COMMISSIONS-01), reportes avanzados (P1),
exportación a Excel nativo (después en AGENDA-EXPORT-01), metas o
pronósticos, tablero de plataforma para Agenda (S13), CFDI (S13 / CFDI-01).

## Definiciones (`agenda_dashboard_service`)

- **Periodo**: fechas locales en la zona de la empresa (o de la sucursal filtrada); por defecto los últimos 30 días.
  Se compara con el periodo anterior de igual duración.
- **Citas agendadas**: por fecha de inicio, todas salvo canceladas y apartados vencidos.
- **Inasistencia** = no asistió / (atendidas + no asistió). **Cancelación** = canceladas / (agendadas + canceladas).
- **Cobrado neto** (criterio de caja, igual que Finanzas): cobros recibidos (`confirmed` o `refunded`) por fecha de
  pago − reembolsos por fecha de reembolso; por moneda, sin conversión. Los cobros por revisar y los anulados no cuentan.
  Nota: el corte de caja (S10) resta el reembolso en la fila del cobro; el tablero y Finanzas lo restan en su fecha.
- **Valor promedio**: precio congelado de las citas atendidas / número de citas atendidas (no es lo cobrado).
- **Clientes nuevos / recurrentes**: entre los atendidos en el periodo, recurrente = con una cita atendida antes del
  periodo. Depende de que el cliente se reutilice al agendar (el panel crea un cliente nuevo si se captura de nuevo).
- **Ocupación** = minutos de servicio reservados (agendadas, incluidas inasistencias; sin preparación ni limpieza) /
  minutos de trabajo de los profesionales activos en sucursales activas (horario de la sucursal ∩ del profesional −
  ausencias, con `agenda_professional_service.effective_hours`, menos bloqueos de agenda del profesional).
- **Hoy** (independiente del periodo): citas de hoy por estado, próximas 8, citas futuras por confirmar y cobros por
  revisar.

## API (`/api/v1`)

| Método y ruta | Permiso |
|---|---|
| `GET /agenda/dashboard?from&to&branch_id&professional_id` | `agenda.reports.read` |
| `GET /agenda/reports/appointments.csv?from&to&branch_id&professional_id&status` | `agenda.reports.export` |
| `GET /agenda/reports/payments.csv?from&to&branch_id&professional_id` | `agenda.reports.export` |

Errores: `422 invalid_number`, `invalid_date`, `invalid_date_range`, `date_range_too_long` (`max_days` 62),
`invalid_status`, `export_too_large` (más de 5,000 filas); `404 branch_not_found`, `professional_not_found`. Los
permisos ya existían en el catálogo de Agenda (dueño y administrador los tienen; «Personal» no).

## Finanzas

`finance_service.tenant_movements` agrega la fuente `agenda_payment` (ingresos con categorías `cita_anticipo` y
`cita_pago`) y `agenda_refund` (reembolsos, categoría `reembolso_cita`), con `appointment` (id y servicio). No se
copian datos: se derivan de `agenda_appointment_payments` y `agenda_payment_refunds`. No pertenecen a un evento (el
filtro por evento los excluye). Las notas de Finanzas mencionan Agenda solo si la empresa tiene cobros de citas. El CSV
de Finanzas usa «Cita N» como referencia. La página de Finanzas enlaza cada movimiento a su cita.

## Pruebas

- `tests/test_agenda_dash01.py` (11 pruebas, SQLite): indicadores y periodo anterior, ocupación con bloqueos, filtros,
  cobrado neto con reembolsos y anulados, bloque de hoy, validaciones, permisos y aislamiento, CSV de citas (incluida
  la protección contra fórmulas) y de cobros, Finanzas (movimientos, totales, filtros, opciones, CSV, aislamiento,
  cobros por revisar y anulados, notas).
- Frontend: `tests/agenda-dash01.test.mjs` (6 pruebas).
- Suite completa del backend (SQLite + integración MySQL con la API en :5001): **851 passed**.
- Recorrido en la base de desarrollo con datos de prueba creados por la API (43 citas, 30 cobros simulados, sin dinero
  real): tablero, gráfica con tooltip, CSV, mes anterior, Finanzas y vista móvil sin desbordes ni errores de consola.
  Datos restaurados.
