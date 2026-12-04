# AGENDA-BOOKING-01 — Sprint 4: motor de disponibilidad

Rama `feature/AGENDA-BOOKING-01` (backend y frontend), sobre `feature/AGENDA-CATALOG-01`. Migración aditiva
`c22000000001`. Todo bajo `require_app('agenda')`; la bandera `suite.agenda` sigue **apagada**.

Motor portado de agenda-saas (`backend/app/services/availability.py`, rama fase-10, commit `fe2c4f8`) y extendido con
recursos, variantes, sesiones grupales y los horarios efectivos de AGENDA-CORE-02 y AGENDA-CATALOG-01.

## Alcance entregado

| Funcionalidad | Estado |
|---|---|
| Motor de disponibilidad único (`agenda_availability_service.availability`) | Implementado y probado |
| Horario efectivo sucursal ∩ profesional − ausencias, en la zona IANA de la sucursal (incluye cambio de horario) | Implementado y probado |
| Ocupación por citas en estados que ocupan agenda (en cualquier sucursal), con preparación y limpieza | Implementado y probado |
| Apartados `pending_payment`: ocupan solo mientras `hold_expires_at` no venza (sin esperar al cron) | Implementado y probado |
| Recursos requeridos por el servicio (tipo, cantidad, capacidad; recursos desactivados no cuentan) | Implementado y probado |
| Variantes y duración/precio especiales del profesional; anticipo calculado por opción | Implementado y probado |
| Sesiones grupales (`max_clients` > 1): lugares restantes | Implementado y probado |
| Reglas de reserva por empresa: intervalo, anticipación mínima, días máximos (`/agenda/settings/booking`) | Implementado y probado |
| Motivo por día sin espacios (`reason`) | Implementado y probado |
| Tablas de ocupación `agenda_appointments` y `agenda_appointment_resources` (solo lectura en S4) | Implementado |
| Pantallas «Disponibilidad» y «Reglas de reserva» (frontend) | Ver CHANGELOG del frontend |

**No incluido (por diseño):** crear, apartar, reprogramar o cancelar citas, historial de estados, precios congelados,
bloqueo `FOR UPDATE` y prueba de concurrencia (S5, `feature/AGENDA-BOOKING-02`); calendario (S6); portal público (S8);
cobro de anticipos (S10). Hoy las tablas de citas solo las escriben las pruebas.

## Reglas del motor

Un inicio `s` (UTC) se ofrece a un profesional si:

1. `[s − preparación, s + duración]` cabe en un intervalo laboral del día: horario efectivo de la sucursal (semanal o
   día especial) ∩ horario del profesional en esa sucursal − ausencias. Las horas locales se convierten a UTC día por
   día con la zona de la sucursal; en el cambio de horario (p. ej. `America/Tijuana`) el turno dura lo que dura en la
   realidad. La limpieza sí puede pasar del cierre.
2. `[s − preparación, s + duración + limpieza]` no se traslapa con la ocupación (`occupied_from`–`occupied_until`) de
   otra cita del profesional en estados `pending_confirmation`, `pending_payment` (con apartado vigente), `confirmed`,
   `checked_in`, `in_progress` o `completed`. `canceled`, `no_show` y `expired` no ocupan.
3. Por cada tipo de recurso que requiere el servicio hay `cantidad` recursos activos de la sucursal con lugar
   (citas que lo usan en la ventana < capacidad). El conteo es **conservador**: cuenta toda cita que toque la ventana,
   aunque no coincidan entre sí; nunca permite sobrecupo.
4. Con reglas (`apply_policy=true`, por defecto): `ahora + anticipación mínima ≤ s` y `s` antes del fin del día local
   `hoy + días máximos`. Sin reglas (consulta del equipo): nunca horas pasadas.
5. Inicios alineados a `slot_interval_minutes` desde la medianoche local.

- **Duración y precio:** variante (si se elige) → si no, especial del profesional → si no, el del servicio. El anticipo
  se calcula sobre ese precio (`deposit_for`).
- **Grupales:** un inicio con sesión abierta del mismo servicio, profesional y duración se ofrece mientras
  `lugares ocupados < max_clients` (`spots_left`), sin pedir recursos nuevos; cualquier otro inicio que la toque choca.
- **Elegibles:** profesionales activos, asignados a la sucursal y que realizan el servicio; `online_only=true` exige
  además servicio y profesional con reserva en línea.
- **`reason`** (solo si un día no tiene espacios): `weekly_closed` · `exception_closed` · `branch_inactive` ·
  `no_eligible_professionals` · `no_professionals_working` · `outside_booking_window` · `fully_booked` ·
  `resources_unavailable`.
- **Reglas de reserva** (`agenda_booking_settings`, una fila por empresa; sin fila = 15 min, 60 min, 60 días):
  intervalo 5–120 en múltiplos de 5, anticipación 0–43,200 min, días máximos 1–365. Auditado
  (`agenda.booking_settings.updated`, antes/después).

## API (`/api/v1`, todas con `require_app('agenda')`)

| Método y ruta | Permiso | Auditoría |
|---|---|---|
| `GET /agenda/availability?branch_id=&service_id=[&variant_id=&professional_id=&from=&days=1..14&apply_policy=&online_only=]` | `agenda.read` | — |
| `GET /agenda/settings/booking` | `agenda.read` | — |
| `PUT /agenda/settings/booking` | `agenda.settings.manage` | `agenda.booking_settings.updated` |

Errores: `branch_id_required`, `service_id_required`, `invalid_id`, `invalid_days`, `invalid_boolean`, `invalid_date`
(422); `branch_not_found`, `service_not_found`, `variant_not_found`, `professional_not_found` (404);
`service_inactive`, `service_not_offered_in_branch`, `service_not_bookable_online`, `variant_inactive`,
`professional_not_eligible` (409).

## Diferencias con el diseño de la Fase 0

- Los apartados son citas `pending_payment` con `hold_expires_at` en lugar de una tabla `agenda_appointment_holds`
  separada: una sola consulta de ocupación y el mismo índice. Se revisará en S5 si el flujo del portal lo requiere.
- `agenda_appointment_resources` copia `occupied_from/until` de la cita para consultar la ocupación por recurso con un
  índice propio.

## Pruebas

`tests/test_agenda_booking01_availability.py` (25 pruebas, SQLite): núcleo puro, intersección de horarios, preparación
y limpieza, intervalo, días especiales y ausencias, estados y apartados, cita en otra sucursal, recursos (cantidad,
capacidad, desactivados, faltantes), variantes y precio especial, sesiones grupales, anticipación y días máximos, días
pasados, cambio de horario en Tijuana (marzo y noviembre de 2026), Ciudad de México, Cancún y Mazatlán, elegibilidad,
`online_only`, aislamiento entre empresas, permisos, acceso a la app y reglas de reserva. Suite completa:
**671 passed**. Migración probada `upgrade → downgrade → upgrade` en MySQL de pruebas; `db check` sin diferencias.
