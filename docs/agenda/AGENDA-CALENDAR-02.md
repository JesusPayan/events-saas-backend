# AGENDA-CALENDAR-02 — Sprint 7: búsqueda, citas recurrentes, perfil de cliente e iCalendar

Rama `feature/AGENDA-CALENDAR-02` (backend y frontend), desde `development`. Migración aditiva `c25000000001`.
Todo bajo `require_app('agenda')`; la bandera `suite.agenda` sigue **apagada**. Alcance según el roadmap de
`FASE-0-DIAGNOSTICO.md` (S7). Las notificaciones al cliente son S11 (`AGENDA-NOTIF-01`), no S7.

## Alcance entregado

| Funcionalidad | Estado |
|---|---|
| Búsqueda en la lista de citas (`q`: cliente, teléfono, correo, servicio, variante, notas) y filtro `service_id` | Implementado y probado |
| Citas recurrentes: semanal, cada 2 semanas o mensual, de 2 a 26 citas, vista previa y «todo o nada» u «omitir ocupadas» | Implementado y probado (SQLite y MySQL) |
| Cancelar las citas futuras de una serie | Implementado y probado |
| Perfil de cliente (CRM): métricas, próxima cita, historial y edición de contacto y notas (auditada) | Implementado y probado |
| Exportación iCalendar (`.ics`) de una cita y de un rango de la sucursal | Implementado y probado |
| Pantallas: búsqueda en «Citas», «Repetir» al agendar, serie, «Clientes» y perfil, «Descargar .ics» y «Exportar .ics» | Ver CHANGELOG del frontend |

**No incluido (por diseño):** suscripción a un calendario por URL pública (feed con token; requiere enlaces firmados,
S8), sincronización con Google/Outlook (Fase 6), notificaciones (S11), editar una serie completa (cada cita se
reprograma por separado).

## Citas recurrentes

- `agenda_appointment_series` guarda la regla (frecuencia, número de citas, primera fecha y **hora local**) y
  `agenda_appointments.series_id` liga cada cita. Cada cita es una cita normal: mismo bloqueo `FOR UPDATE`, recálculo con
  el motor, precio congelado e historial (`details.series_id`).
- Las fechas se calculan en la zona de la sucursal: la cita conserva su hora local al cruzar un cambio de horario
  (probado con `America/Tijuana`). Mensual = mismo día del mes o, si no existe, el último día. Máximo un año.
- `skip_unavailable=false` (por defecto): si una fecha no está libre no se guarda nada (`409 series_unavailable` con
  `unavailable`). Con `true` se crean las libres y la respuesta trae `skipped`. Cada fecha usa un punto de guardado
  (`SAVEPOINT`) para poder omitirla sin deshacer las demás.
- Estados iniciales: `confirmed` o `pending_confirmation` (sin apartados con vencimiento).
- Cancelar la serie cancela, con motivo e historial, solo las citas futuras en `pending_confirmation`,
  `pending_payment` o `confirmed`; si no hay ninguna, `409 nothing_to_cancel`.

## Perfil de cliente

El cliente es el mismo registro de `clients` que usa Events. Métricas derivadas de las citas (no se guardan): total,
visitas (llegó, en curso o completada, ya iniciadas), completadas, no se presentó, canceladas, próximas, primera y
última visita, servicio y profesional más frecuentes y consumo de citas completadas **por moneda** (precio congelado,
sin conversión). Historial: las 100 citas más recientes. Editar (nombre, teléfono, WhatsApp, correo, notas) exige
teléfono o correo y se audita como `agenda.client.updated` con los **nombres** de los campos, sin copiar sus valores.

## iCalendar

RFC 5545: `VCALENDAR` con un `VEVENT` por cita (`UID agenda-appointment-{id}@easiacc`, horas en UTC, `STATUS`
`CONFIRMED`/`TENTATIVE`/`CANCELLED`), texto escapado y líneas plegadas a 75 octetos con CRLF. Incluye servicio,
cliente (nombre), profesional, sucursal, estado y notas; **no** incluye teléfono ni correo del cliente. Descarga
autenticada con `Cache-Control: no-store`.

## API (`/api/v1`, todas con `require_app('agenda')`)

| Método y ruta | Permiso |
|---|---|
| `GET /agenda/appointments?…&q=&service_id=` (nuevos filtros) | `agenda.read` |
| `POST /agenda/appointments/recurring/preview` | `agenda.create` |
| `POST /agenda/appointments/recurring` (acepta `Idempotency-Key`) | `agenda.create` |
| `GET /agenda/series/{id}` | `agenda.read` |
| `POST /agenda/series/{id}/cancel` | `agenda.cancel` |
| `GET /agenda/clients/{id}` | `agenda.customers.read` |
| `PATCH /agenda/clients/{id}` | `agenda.customers.manage` |
| `GET /agenda/appointments/{id}/ics` | `agenda.read` |
| `GET /agenda/calendar.ics?branch_id=&from=&to=&professional_id=&include_canceled=` (máx. 62 días) | `agenda.read` |

Errores nuevos: `invalid_frequency`, `series_too_long` (422); `series_not_found` (404); `series_unavailable` (con
`unavailable`), `nothing_to_cancel` (409); además los de reserva, cliente e idempotencia.

## Pruebas

- `tests/test_agenda_calendar02.py` (19 pruebas, SQLite): búsqueda y filtro; serie semanal, quincenal y mensual (fin de
  mes); hora local con cambio de horario; vista previa, «todo o nada» (sin guardar ni el cliente) y omitir ocupadas;
  validaciones; cancelación de futuras; idempotencia y aislamiento; perfil con métricas e historial; edición auditada
  sin datos personales; escape y plegado iCalendar; `.ics` de cita y de rango; permisos.
- `tests/integration/test_agenda_booking_concurrency.py` (+1, MySQL + API en :5001): 3 series contra 3 reservas sueltas
  de la segunda fecha; gana exactamente una (una serie completa o una cita suelta).
- Suite completa: **734 passed**. Migración probada `upgrade → downgrade → upgrade` en MySQL de pruebas; `db check`
  sin diferencias.
