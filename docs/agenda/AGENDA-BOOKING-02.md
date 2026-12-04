# AGENDA-BOOKING-02 — Sprint 5: reserva transaccional, apartados y estados

Rama `feature/AGENDA-BOOKING-02` (backend y frontend), sobre `feature/AGENDA-BOOKING-01`. Migración aditiva
`c23000000001`. Todo bajo `require_app('agenda')`; la bandera `suite.agenda` sigue **apagada**.

## Alcance entregado

| Funcionalidad | Estado |
|---|---|
| Reservar desde el panel (`POST /agenda/appointments`) con cliente existente o nuevo | Implementado y probado |
| Bloqueo transaccional (`READ COMMITTED` + `FOR UPDATE` de profesionales y recursos) y recálculo con el motor | Implementado y probado (SQLite y MySQL) |
| «Cualquier profesional»: se asigna el primero libre | Implementado y probado |
| Recursos asignados (ids más bajos libres por tipo); sesiones grupales comparten recursos | Implementado y probado |
| Precio, duración y anticipo **congelados** (`agenda_appointment_items`) | Implementado y probado |
| Apartados (`pending_payment` + `hold_expires_at`, 5 a 1440 min) y `flask agenda expire-holds` | Implementado y probado |
| Máquina de estados con historial (`agenda_appointment_history`) | Implementado y probado |
| Cancelar con motivo; reprogramar (mismo profesional u otro) conservando precio | Implementado y probado |
| Lista por rango y filtros; detalle; búsqueda de clientes | Implementado y probado |
| `Idempotency-Key` al reservar | Implementado y probado |
| Pantallas «Citas», detalle y «Agendar» desde Disponibilidad (frontend) | Ver CHANGELOG del frontend |

**No incluido (por diseño):** calendario visual (S6), búsqueda y citas recurrentes (S7), notificaciones al cliente (S11), portal público (S8), cobro de
anticipos (S10; hoy un apartado se confirma a mano). No se crean eventos ni se toca el inventario de Events.

## Reserva sin doble ocupación

1. `begin_read_committed()`: en MySQL la transacción usa `READ COMMITTED` para que las lecturas posteriores al bloqueo
   vean lo que otras transacciones confirmaron (con `REPEATABLE READ` verían la foto anterior).
2. Primera pasada del motor de disponibilidad → profesionales candidatos para ese `start_at`.
3. Bloqueo en orden global: cita (al reprogramar) → profesionales por id → recursos de los tipos requeridos por id,
   todos `FOR UPDATE`. El orden fijo evita interbloqueos.
4. Segunda pasada del **mismo** motor (no hay otra regla de disponibilidad); si el espacio ya no está, `409
   slot_unavailable`. Un error de bloqueo de MySQL responde `409 booking_busy_retry`.
5. Se escriben cita, partida congelada, recursos e historial y se confirma.

`start_at` debe ser un inicio que ofrece `/agenda/availability` (con zona, sin segundos). `apply_policy` (por defecto
`false` en el panel) aplica anticipación mínima y días máximos.

## Estados

| De | A |
|---|---|
| `pending_confirmation` | `confirmed`, `canceled` |
| `pending_payment` | `confirmed`, `canceled` (si el apartado no venció) |
| `confirmed` | `checked_in`, `in_progress`, `completed`, `no_show`, `canceled` |
| `checked_in` | `in_progress`, `completed`, `canceled` |
| `in_progress` | `completed` |

`completed` y `no_show` solo después de la hora de inicio (`too_early`). `expired` solo lo asigna el sistema. Un
apartado vencido no se puede confirmar ni reprogramar aunque el cron no haya corrido (`hold_expired`). Reprogramar
solo en `pending_confirmation`, `pending_payment` y `confirmed`. Cada cambio queda en el historial con usuario
(`changed_by` nulo = sistema), estados, motivo y detalles (horas anteriores al reprogramar); el historial es el
registro de auditoría de las citas.

## API (`/api/v1`, todas con `require_app('agenda')`)

| Método y ruta | Permiso |
|---|---|
| `GET /agenda/appointments?from=&to=&branch_id=&professional_id=&client_id=&status=` (máx. 62 días, 500 citas) | `agenda.read` |
| `POST /agenda/appointments` (acepta `Idempotency-Key`) | `agenda.create` |
| `GET /agenda/appointments/{id}` | `agenda.read` |
| `POST /agenda/appointments/{id}/status` | `agenda.update` |
| `POST /agenda/appointments/{id}/cancel` | `agenda.cancel` |
| `POST /agenda/appointments/{id}/reschedule` | `agenda.reschedule` |
| `GET /agenda/clients?q=` | `agenda.customers.read` |

Errores principales: `start_at_required`, `invalid_start_at`, `client_required`, `client_contact_required`,
`invalid_email`, `invalid_phone`, `hold_requires_pending_payment`, `use_cancel_endpoint` (422); `client_not_found`,
`appointment_not_found` (404); `slot_unavailable`, `invalid_transition` (con `from` y `to`), `too_early`,
`hold_expired`, `booking_busy_retry` (409); además los de idempotencia y los del motor de disponibilidad.

## Limitaciones conocidas

- La pantalla de reprogramar obtiene los horarios de `/agenda/availability`, que todavía cuenta la propia cita: no
  ofrece horarios que se traslapen con ella (p. ej. moverla 15 minutos). El servidor sí los acepta en
  `/reschedule`. Se resolverá con el calendario (S6).
- El historial guarda el id del usuario (`changed_by`); el nombre se mostrará cuando el panel tenga la lista de
  miembros en Agenda.

## Operación

```bash
flask --app app:create_app agenda expire-holds   # cron, p. ej. cada 5 minutos
```

## Pruebas

- `tests/test_agenda_booking02_appointments.py` (21 pruebas, SQLite): reserva y precio congelado, espacio ocupado y
  asignación automática, recursos, sesiones grupales, validaciones, cliente existente, apartados y su vencimiento,
  CLI, estados e historial, `no_show` antes del inicio, cancelación, reprogramación (mismo y otro profesional), lista,
  filtros y aislamiento entre empresas, idempotencia, permisos por acción y acceso a la app.
- `tests/integration/test_agenda_booking_concurrency.py` (4 pruebas, MySQL + API en :5001 con hilos): 6 solicitudes
  simultáneas al mismo profesional, a dos profesionales con una sola silla, a «cualquier profesional», y 4 con la
  misma `Idempotency-Key`; en todos los casos se crea exactamente una cita. Con los bloqueos desactivados, 3 de las 4
  fallan (comprobado y revertido).
- Suite completa: **696 passed**. Migración probada `upgrade → downgrade → upgrade` en MySQL de pruebas; `db check`
  sin diferencias.
