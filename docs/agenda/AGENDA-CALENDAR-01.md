# AGENDA-CALENDAR-01 — Sprint 6: calendario, bloqueos y walk-ins

Rama `feature/AGENDA-CALENDAR-01` (backend y frontend), desde `development`. Migración aditiva `c24000000001`.
Todo bajo `require_app('agenda')`; la bandera `suite.agenda` sigue **apagada**.

## Alcance entregado

| Funcionalidad | Estado |
|---|---|
| Vista de calendario por sucursal y rango (`GET /agenda/calendar`): citas, bloqueos, profesionales, recursos y horario efectivo | Implementado y probado |
| Vistas día, semana y mes; columnas por profesional o por recurso (frontend) | Implementado (pruebas estáticas y recorrido manual) |
| Arrastrar y soltar para mover una cita (usa `POST /agenda/appointments/{id}/reschedule`) | Implementado; el servidor revalida con bloqueo |
| Bloqueos de horario por profesional o por recurso (`/agenda/blocks`) | Implementado y probado |
| El motor de disponibilidad respeta los bloqueos (reservar, reprogramar, walk-in) | Implementado y probado |
| Walk-in: cliente sin cita que empieza ahora (`POST /agenda/appointments/walk-in`) | Implementado y probado |

**No incluido (por diseño):** notificaciones al cliente (S11), portal público (S8), cobro de anticipos (S10), bloqueos
recurrentes (se capturan uno por uno, máximo 31 días cada uno).

## Calendario

`GET /agenda/calendar?branch_id=&from=&to=&include_canceled=` (fechas locales de la sucursal, máximo 42 días para la
cuadrícula de mes). Devuelve `timezone`, `slot_interval_minutes`, profesionales asignados a la sucursal, recursos,
citas del rango (con `resource_ids` y `can_move`), bloqueos activos y, solo para rangos de hasta 14 días, el horario
efectivo por día de la sucursal y de cada profesional (`hours`; `null` en la vista de mes). Las citas canceladas y
vencidas se ocultan salvo `include_canceled=true`.

El frontend no calcula disponibilidad: al soltar una cita envía la nueva hora (alineada al intervalo, convertida de la
hora local de la sucursal a UTC) y, si cambió de columna, el profesional; el servidor decide (`409 slot_unavailable`).
Mover una cita unos minutos sobre su propio horario sí funciona (el servidor excluye la propia cita), lo que resuelve
la limitación de reprogramar descrita en AGENDA-BOOKING-02.

## Bloqueos

Tabla `agenda_calendar_blocks`: profesional **o** recurso (exactamente uno, `CHECK`), inicio y fin en UTC (`fin >
inicio`), motivo opcional (200 caracteres), baja lógica (`deleted_at`, `deleted_by`).

- Un bloqueo de profesional ocupa su agenda como una cita; uno de recurso ocupa **toda** su capacidad.
- No se puede bloquear encima de citas que ocupan agenda: `409 block_overlaps_appointments` con `appointment_ids`.
- Concurrencia: crear un bloqueo usa `READ COMMITTED` y `FOR UPDATE` sobre el profesional o recurso **antes** de
  revisar las citas, el mismo candado que toma una reserva. Así, o la reserva ve el bloqueo, o el bloqueo ve la cita.
  Sin ese candado, el bloqueo se guardaba encima de una cita confirmada al mismo tiempo (comprobado con una prueba
  determinista y revertido).
- Crear y quitar se auditan (`agenda.block.created`, `agenda.block.deleted`).

## Walk-in

`POST /agenda/appointments/walk-in` (acepta `Idempotency-Key`): `branch_id`, `service_id`, opcionales `variant_id`,
`professional_id` (si falta, el primero libre), `client_id` o `client` (el cliente es **opcional**), `notes` y
`status` (`checked_in` por defecto o `in_progress`). El inicio es «ahora» truncado al minuto, sin alinear al
intervalo ni aplicar anticipación mínima, pero debe caber en el horario del profesional y no chocar con citas,
bloqueos ni recursos (`409 slot_unavailable`). Origen `walk_in`; el historial lo marca (`walk_in: true`).

## API (`/api/v1`, todas con `require_app('agenda')`)

| Método y ruta | Permiso |
|---|---|
| `GET /agenda/calendar` | `agenda.read` |
| `GET /agenda/blocks?branch_id=&from=&to=` (máx. 62 días) | `agenda.read` |
| `POST /agenda/blocks` | `agenda.update` |
| `DELETE /agenda/blocks/{id}` (204) | `agenda.update` |
| `POST /agenda/appointments/walk-in` | `agenda.create` |

Errores nuevos: `block_target_required`, `block_too_long`, `invalid_datetime`, `invalid_boolean` (422);
`block_not_found`, `resource_not_found` (404); `block_overlaps_appointments` (409); además `invalid_date_range`,
`date_range_too_long`, `booking_busy_retry` y los de reserva e idempotencia.

## Pruebas

- `tests/test_agenda_calendar01.py` (16 pruebas, SQLite): vista de calendario, validación y aislamiento entre
  empresas; bloqueo de profesional (horarios, reserva rechazada, quitar, auditoría); bloqueo de recurso con toda la
  capacidad; bloqueo encima de citas; validaciones; reprogramar respeta bloqueos; walk-ins (sin cliente, con cliente,
  estado y profesional, fuera de horario, durante un bloqueo, idempotencia); permisos.
- `tests/integration/test_agenda_booking_concurrency.py` (+2, MySQL + API en :5001 con hilos): carrera de 4 reservas
  y 4 bloqueos en 5 rondas (nunca ganan ambos) y prueba determinista de que el bloqueo espera a una reserva en curso y
  la ve (`409`).
- Suite completa: **714 passed**. Migración probada `upgrade → downgrade → upgrade` en MySQL de pruebas; `db check`
  sin diferencias.
