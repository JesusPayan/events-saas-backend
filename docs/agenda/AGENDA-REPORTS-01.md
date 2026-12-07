# AGENDA-REPORTS-01 — Reportes avanzados de Agenda

Último elemento P1 del backlog («reportes avanzados»). El dueño eligió los cuatro reportes: asistencia, clientes,
demanda e ingresos. Rama `feature/AGENDA-REPORTS-01` en ambos repositorios.

Todo se deriva de citas, partidas congeladas, cobros y comisiones; nada se guarda, sin migraciones ni banderas nuevas.
Periodo (máximo 62 días), filtros (`from`, `to`, `branch_id`, `professional_id`), zona horaria y definiciones base son
los del tablero (`docs/agenda/AGENDA-DASH-01.md`): el servicio `agenda_reports_service` reutiliza
`agenda_dashboard_service` y no vuelve a calcular nada que ya exista.

## API (`/api/v1`, `require_app('agenda')`)
| Ruta | Permiso | Parámetros propios |
|---|---|---|
| `GET /agenda/reports/attendance` | `agenda.reports.read` | `group_by` = `professional` (por defecto), `service`, `branch` |
| `GET /agenda/reports/clients` | `agenda.reports.read` | `inactive_days` (30–365, por defecto 60) |
| `GET /agenda/reports/demand` | `agenda.reports.read` | — |
| `GET /agenda/reports/revenue` | `agenda.reports.read` | `group_by` = `professional` (por defecto), `service` |
| `GET /agenda/reports/<reporte>.csv` y `.xlsx` | `agenda.reports.export` | los mismos |

Errores propios: `invalid_group_by` (con `allowed`) e `invalid_number` (`inactive_days`). Los demás son los del tablero.
Todo documentado en `openapi.json`.

## Definiciones
- **Asistencia**: por grupo, agendadas (sin canceladas ni apartados vencidos), atendidas, inasistencias y canceladas.
  Tasa de inasistencia = no asistió / (atendidas + no asistió); tasa de cancelación = canceladas / (agendadas +
  canceladas), las dos igual que el tablero. Se comparan contra el periodo anterior de igual duración y el cambio se da
  en **puntos porcentuales**.
- **Clientes**:
  - Atendidos, nuevos (primera cita atendida en el periodo) y recurrentes (con una atendida antes), y visitas por
    cliente (citas atendidas / clientes atendidos).
  - **Retención a 30, 60 y 90 días**: de los clientes atendidos en el periodo, desde su primera cita atendida del
    periodo, cuántos tuvieron otra cita atendida dentro de la ventana. Solo cuentan los clientes cuya ventana ya
    terminó; si ninguno la cumple, la tasa es `null`.
  - **Dejaron de venir**: clientes activos cuya última cita atendida fue hace más de `inactive_days` días y que no
    tienen cita próxima. **No depende del periodo**; respeta los filtros de sucursal y profesional; máximo 200 (con
    `lost_more`).
- **Demanda**: celdas por día de la semana (0 = lunes) y hora **local** (zona de la sucursal filtrada o de la empresa).
  - Citas agendadas por hora de inicio.
  - Minutos reservados de cada cita, repartidos entre las horas que ocupa.
  - Minutos disponibles: horario efectivo de los profesionales activos (mismo `effective_hours` del tablero, ahora en
    `_working_intervals`) menos sus bloqueos de agenda.
  - Ocupación = reservados / disponibles.
  - Totales por día de la semana (con cuántos días de ese tipo tuvo el periodo) y por hora, y las 5 celdas con más
    citas.
- **Ingresos**: por profesional o servicio **y moneda** (sin conversión).
  - Citas atendidas y valor atendido (precio congelado de la partida); ticket promedio = valor / atendidas.
  - Cobrado neto con criterio de caja igual que Finanzas: cobros recibidos por fecha de pago menos reembolsos por fecha
    de reembolso.
  - Comisiones generadas en el periodo (por fecha del servicio, pendientes o liquidadas).
  - Porcentaje del valor atendido de su moneda.

## Exportaciones
La tabla principal de cada reporte en CSV o Excel (mismos `build_csv` y `build_excel`, con protección contra fórmulas):
- asistencia: las filas del grupo;
- clientes: la lista «dejaron de venir»;
- demanda: las celdas;
- ingresos: las filas.

En Excel, tasas e importes son números.

## Frontend
Página `/agenda/reports` («Reportes» en el menú con `agenda.reports.read`) con pestañas Asistencia, Clientes, Demanda
(mapa de calor con citas u ocupación) e Ingresos, los filtros del tablero y botones CSV/Excel con
`agenda.reports.export`. La página solo muestra valores del servidor.

## Pruebas
- Backend: `tests/test_agenda_reports01.py` (7). Cubre:
  - los tres agrupamientos y los errores;
  - el mapa de calor contra el horario de trabajo y los bloqueos;
  - ingresos con reembolso y comisiones;
  - nuevos y recurrentes, retención con y sin ventana cumplida, y la lista «dejaron de venir» con días y cita próxima;
  - exportaciones;
  - aislamiento entre empresas, 401 y 403.

  La barrida de `tests/test_agenda_qa01_security.py` incluye las 12 rutas nuevas. Suite completa: **902 passed**.
- Frontend: `tests/agenda-reports01.test.mjs` (3). `npm test`: 160.
- Recorrido con navegador contra la base de desarrollo, subida a c32 para el recorrido y regresada a c30 al terminar:
  - las cuatro pestañas con datos sembrados;
  - agrupar por servicio y ocupación en el mapa;
  - descargas CSV y Excel, y el enlace al perfil del cliente.

  Sin errores de consola; la base quedó como estaba.
