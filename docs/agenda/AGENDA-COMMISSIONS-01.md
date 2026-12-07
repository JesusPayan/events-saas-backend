# AGENDA-COMMISSIONS-01 — Comisiones de profesionales

Elemento P1 del backlog de Agenda (FASE-0, §12). Rama `feature/AGENDA-COMMISSIONS-01` en ambos repositorios.
No son las comisiones de promotores de EasiAcc (fuera de alcance): son lo que **cada negocio** paga a sus profesionales.

## Alcance
- **Reglas** que define el negocio: porcentaje del precio (0.01–100 %) o monto fijo por servicio (MXN o USD).
  Alcance por profesional y/o servicio; vacío = todos. Una regla por alcance; se desactivan, no se borran.
- Al **completar** una cita, el servidor aplica la regla activa más específica
  (profesional + servicio → profesional → servicio → general) a cada partida y **congela** la comisión: tasa, base y
  monto. Un monto fijo solo aplica a partidas de su moneda (si no, se usa la siguiente regla). Sin regla, no hay
  comisión. Cambiar o desactivar una regla no modifica comisiones ya generadas.
- **Base = precio fijado al reservar** (`agenda_appointment_items.price`), no lo cobrado: descuentos, propinas y
  reembolsos no lo cambian.
- La comisión se genera desde `booking._history` en un `SAVEPOINT`: si algo falla, la cita se completa igual y queda
  en la bitácora. «Generar las que falten» (`POST /agenda/commissions/sync`) crea las que no existan en un periodo con
  las reglas vigentes (por ejemplo, citas completadas antes de crear la regla); nunca duplica (una por partida).
- **Liquidación**: registra el pago de todas las comisiones pendientes de un profesional en una moneda hasta una fecha
  (fecha local de la cita); bloquea las filas para que dos liquidaciones simultáneas no paguen lo mismo. Anular exige
  motivo y regresa las comisiones a pendientes; la liquidación anulada conserva su total y número de citas.
- EasiAcc no mueve dinero: la liquidación solo registra que el negocio pagó.

**No incluido:** comisiones sobre productos, propinas, metas o escalonados, comisión sobre lo cobrado, vista del
profesional de sus propias comisiones, egreso automático en Finanzas, exportación.

## Modelo y migración
Migración aditiva `c32000000001` (probada `upgrade → downgrade → upgrade`):
- `agenda_commission_rules` (único `(tenant_id, scope_key)`).
- `agenda_commissions` (único `appointment_item_id`; índices por profesional/liquidación/fecha y por fecha).
- `agenda_commission_settlements`.

## API (`/api/v1`, `require_app('agenda')`, permiso `agenda.commissions.manage`: dueño y administrador)
| Método y ruta | Uso |
|---|---|
| `GET|POST /agenda/commission-rules`, `PATCH /agenda/commission-rules/{id}` | reglas |
| `GET /agenda/commissions?status=pending|settled|all&professional_id=&from=&to=` | comisiones y `totals` por profesional y moneda |
| `POST /agenda/commissions/sync` (`date_from`, `date_to`, máx. 366 días) | generar faltantes |
| `GET|POST /agenda/commission-settlements`, `GET /{id}`, `POST /{id}/void` | liquidaciones |

Errores propios: `commission_rule_exists` (con `rule_id`), `commission_rule_not_found`, `invalid_rate_type`,
`invalid_percent`, `currency_not_allowed`, `nothing_to_settle`, `commission_settlement_not_found`,
`commission_settlement_voided`. Auditoría: `agenda.commission_rule.created|updated`, `agenda.commissions.synced`,
`agenda.commission_settlement.created|voided`.

## Pruebas
- Backend: `tests/test_agenda_commissions01.py` (5): validación y alcance de reglas, regla más específica y comisión
  congelada, moneda del monto fijo y `sync` sin duplicar, liquidar (sin pagar dos veces) y anular, aislamiento entre
  empresas y sesión.
- Frontend: `tests/agenda-commissions.test.mjs` (3).
- Recorrido con navegador contra la base de desarrollo (luego restaurada): reglas, dos citas completadas, pendientes
  (40 % de $280 = $112 c/u), liquidar, detalle, anular y vista móvil; sin errores de consola.
