# AGENDA-WAITLIST-01 — Lista de espera de Agenda

Elemento P1 del backlog posterior a S14. Rama `feature/AGENDA-WAITLIST-01` en ambos repositorios.

## Alcance
- El personal anota a un cliente que quiere un horario que hoy está ocupado: sucursal, servicio (y variante),
  profesional opcional, rango de fechas (máx. 90 días, sin fechas pasadas), ventana de horas opcional en **hora local**
  de la sucursal (`HH:MM`), días de la semana opcionales (0 = lunes) y notas.
- «Ver horarios libres» consulta los horarios que **hoy** encajan con la entrada. Los calcula el motor de
  disponibilidad (`agenda_availability_service`), en tramos de hasta 14 días; el frontend no calcula nada.
- «Agendar» crea la cita con `booking.create_appointment` (mismo bloqueo, misma revalidación, mismo historial y avisos
  que una cita del panel) y cierra la entrada como `booked` con su `appointment_id`. Si el horario ya no está libre,
  la entrada sigue en espera (`409 slot_unavailable`).
- En el detalle de una cita que ya no ocupa su horario (cancelada, no asistió, apartado vencido) se muestran los
  clientes de la lista que encajan en ese horario, para ofrecérselo a uno.
- Estados: `waiting` → `booked` | `canceled` (con motivo) | `expired` (cuando `date_to` ya pasó en la zona de la
  sucursal). «Marcar contactado» solo registra fecha y usuario.

**Sin avisos automáticos al cliente**: el negocio contacta al cliente por su cuenta. No se agregó ninguna plantilla
ni envío (los avisos de la cita creada sí salen como cualquier cita, según AGENDA-NOTIF-01).

## Modelo y migración
- Tabla `agenda_waitlist_entries` (migración aditiva `c31000000001`, probada `upgrade → downgrade → upgrade`).
- Índices `(tenant_id, status, date_from)` y `(client_id)`; checks de estado y de fechas.
- Límites: 10 entradas en espera por cliente (`409 waitlist_limit_reached`); una sola entrada en espera por cliente,
  servicio y sucursal (`409 waitlist_duplicate` con `entry_id`).

## API (`/api/v1`, `require_app('agenda')`)
| Método y ruta | Permiso |
|---|---|
| `GET /agenda/waitlist?status=&branch_id=&service_id=&client_id=&q=` | `agenda.read` |
| `POST /agenda/waitlist` (cliente existente `client_id` o nuevo `client`) | `agenda.create` |
| `GET /agenda/waitlist/{id}` | `agenda.read` |
| `PATCH /agenda/waitlist/{id}` (profesional, fechas, horas, días, notas) | `agenda.update` |
| `POST /agenda/waitlist/{id}/contacted` | `agenda.update` |
| `POST /agenda/waitlist/{id}/cancel` (`reason` ≥ 3) | `agenda.update` |
| `GET /agenda/waitlist/{id}/matches?from=` | `agenda.read` |
| `POST /agenda/waitlist/{id}/book` (`start_at`, `professional_id`, `status`, `notes`; `Idempotency-Key`) | `agenda.create` |
| `GET /agenda/appointments/{id}/waitlist-candidates` | `agenda.read` |

Errores propios: `invalid_range`, `range_too_long`, `date_in_past`, `invalid_time`, `invalid_time_range`,
`invalid_weekdays`, `waitlist_duplicate`, `waitlist_limit_reached`, `waitlist_entry_closed` (con `entry_status`),
`outside_waitlist_window`, `professional_mismatch`. Todo documentado en `openapi.json`.

Auditoría: `agenda.waitlist.created|updated|contacted|canceled|booked` (sin teléfono ni correo del cliente).

## Operación
- El cron existente `flask agenda expire-holds` también marca como vencidas las entradas cuyo rango ya pasó
  (salida: «Apartados vencidos: N · lista de espera vencida: M»). Aunque el cron no corra, la API ya muestra esas
  entradas como `expired`.
- Sin banderas nuevas ni variables de entorno.

## Pruebas
- Backend: `tests/test_agenda_waitlist01.py` (10 pruebas): alta, validaciones, horarios que encajan (ventana, días y
  ocupación), agendar (fuera de ventana, horario ocupado sin cerrar la entrada, idempotencia, entrada cerrada),
  profesional de la entrada, candidatos tras cancelar, edición/contactado/quitar, vencimiento y CLI, aislamiento entre
  empresas y sesión obligatoria.
- Frontend: `tests/agenda-waitlist.test.mjs` (4 pruebas).
- Recorrido con navegador contra la base de desarrollo: alta, horarios libres, agendar, cancelar una cita, candidato
  en el detalle, agendarlo y filtro «Todas». Sin errores de consola. Encontró que el detalle de la cita no recargaba
  al navegar de una cita a otra (corregido: ahora escucha `paramMap`).
