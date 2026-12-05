# AGENDA-PUBLIC-02 — Sprint 9: políticas de cancelación, aviso de privacidad y ajustes móviles

Rama `feature/AGENDA-PUBLIC-02` (backend y frontend), desde `development`. Migración aditiva `c27000000001`.
Todo sigue detrás del acceso a Agenda (bandera `suite.agenda` **apagada**). Sin precios ni fechas comerciales (D-09 y
D-12 pendientes).

## Alcance entregado

| Funcionalidad | Estado |
|---|---|
| Aviso previo para cancelar o cambiar en línea, configurable por página (por defecto la anticipación mínima) | Implementado y probado |
| Límite de cambios de horario en línea por cita (0–5, por defecto 2; los del personal no cuentan) | Implementado y probado |
| Texto de la política de cancelación y aviso de privacidad del negocio (enlace https o texto) | Implementado y probado |
| Publicar exige aviso de privacidad; una página sin aviso no responde en público | Implementado y probado |
| Consentimiento explícito al reservar (`accept_terms`) con versión inmutable de lo aceptado | Implementado y probado |
| Evidencia para el personal: `consent` en el detalle y texto exacto de la versión aceptada | Implementado y probado |
| Ajustes móviles del portal y de «Mi cita» (selector de días, botones de 44 px, botón fijo, `noindex`) | Ver CHANGELOG del frontend |

**No incluido:** redacción del aviso de privacidad del negocio (lo escribe y es responsable cada negocio; EasiAcc no lo
redacta ni lo valida), penalizaciones o cobros por cancelación tardía (dependen del cobro de anticipos, S10), envío del
aviso por correo (S11).

## Responsabilidad sobre los datos

En una reserva en línea el **responsable** de los datos del cliente es el negocio que recibe la cita; EasiAcc actúa
como encargado. Por eso el aviso que ve el cliente es el del negocio y se exige antes de publicar. La interfaz lo
explica y recomienda revisión por un especialista. **Pendiente de revisión legal** (junto con el aviso y los términos
de EasiAcc): redacción de los textos de ayuda y si el consentimiento debe separarse (política vs. aviso).

## Versiones de política

- `agenda_policy_versions` guarda, por empresa, el contenido aceptado: `privacy_url`, `privacy_text`, `policy_text`,
  `cancel_notice_minutes` (efectivo al reservar) y `max_online_reschedules`, con `content_hash` = SHA-256 del JSON
  canónico. Único por `(tenant_id, content_hash)`: mientras el contenido no cambie, todas las reservas apuntan a la
  misma versión; la creación concurrente se resuelve con `SAVEPOINT` y relectura.
- Las filas nunca se modifican ni se borran. La cita guarda `policy_version_id` y `consent_at`.
- Cancelar y reprogramar desde «Mi cita» usan el aviso y el límite **de la versión aceptada**, no los actuales.
- Citas en línea anteriores a este sprint (sin versión) usan los valores actuales de la página.

## API (`/api/v1`)

| Método y ruta | Cambio |
|---|---|
| `GET|PUT /agenda/booking-page` | Campos `privacy_url`, `privacy_text`, `policy_text`, `cancel_notice_minutes`, `max_online_reschedules`; solo lectura `effective_cancel_notice_minutes`, `min_advance_minutes`, `has_privacy_notice`. Errores `invalid_url`, `invalid_number`, `field_too_long`, `409 privacy_notice_required` |
| `GET /agenda/policy-versions/{id}` | Nuevo (`agenda.read`): versión aceptada; `404 policy_version_not_found` fuera de la empresa |
| `GET /agenda/appointments/{id}` | `consent: {policy_version_id, accepted_at}` o `null` |
| `GET /public/agenda/{slug}` | `privacy: {url, text}` y `policy: {text, cancel_notice_minutes, max_online_reschedules}` |
| `POST /public/agenda/{slug}/bookings` | **Exige `accept_terms: true`** (`422 terms_not_accepted`) — cambio de contrato, ver abajo |
| `POST /public/agenda/manage/*` | Respuesta con `reschedules_left` y `policy`; `can_reschedule` también exige cambios disponibles; `409 reschedule_limit_reached` |

**Cambio de contrato:** `accept_terms` obligatorio rompe a un cliente de S8 que no lo envíe. El endpoint solo existe en
`development` (sin release; bandera apagada) y su único consumidor es el frontend, actualizado en el mismo sprint.
Requiere confirmación del dueño al fusionar.

## Pruebas

- `tests/test_agenda_public02.py` (23 pruebas, SQLite): campos y valores por defecto, auditoría sin textos,
  validaciones, publicar sin aviso, página antigua sin aviso, datos públicos, `accept_terms` obligatorio, versiones
  inmutables y reutilizadas, evidencia para el personal y permisos, reservas del panel sin consentimiento, aviso
  aceptado vigente tras un cambio, límite de cambios (1 y 0, los del personal no cuentan), aislamiento por empresa.
- `tests/test_agenda_public01.py` y la prueba de concurrencia pública: publican con aviso y envían `accept_terms`.
- Suite completa: **785 passed**. Migración probada `upgrade → downgrade → upgrade` en MySQL de pruebas; `db check` sin
  diferencias.
