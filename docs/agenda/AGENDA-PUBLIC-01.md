# AGENDA-PUBLIC-01 — Sprint 8: página pública de reservas, enlaces privados, QR y Turnstile

Rama `feature/AGENDA-PUBLIC-01` (backend y frontend), desde `development`. Migración aditiva `c26000000001`.
Todo depende del acceso a Agenda (`suite_service.app_access`: bandera `suite.agenda` + suscripción); la bandera sigue
**apagada**, así que en producción ninguna página pública responde hasta que la plataforma la encienda. Sin precios
publicados ni fechas comerciales (D-09 y D-12 siguen pendientes).

## Alcance entregado

| Funcionalidad | Estado |
|---|---|
| Configuración de la página (slug único, publicar, textos, confirmación automática, mostrar precios) y QR PNG/SVG | Implementado y probado |
| Página pública: sucursales activas → servicios en línea → profesionales en línea | Implementado y probado |
| Horarios libres públicos (mismo motor, `online_only`, reglas de anticipación siempre aplicadas, máx. 7 días por consulta) | Implementado y probado |
| Reserva pública con el mismo bloqueo transaccional del panel, `Idempotency-Key` y anti-bots | Implementado y probado (SQLite y MySQL) |
| Enlace privado de la cita: ver, cancelar y reprogramar | Implementado y probado |
| Pantallas: `/reservar/:slug`, `/reservar/cita/:token` y «Página de reservas» en el panel | Ver CHANGELOG del frontend |

**No incluido (por diseño):** cobro de anticipos en línea (las reservas de servicios con anticipo quedan
`pending_confirmation` y la empresa confirma; cobro con Mercado Pago en un sprint posterior y con la bandera
`payments.mercadopago_connect`), correos o WhatsApp de confirmación (S11, `AGENDA-NOTIF-01`), dominio propio,
suscripción a calendario por URL, cuentas de cliente con contraseña.

## Página y acceso

- `agenda_booking_pages` (una por empresa, PK `tenant_id`): `slug` único en toda la plataforma (`[a-z0-9-]`, 3–60,
  sin `--`, palabras reservadas como `reservar` o `cita`), `enabled` (apagada por defecto), `headline`,
  `welcome_text`, `auto_confirm` (por defecto no) y `show_prices` (por defecto sí). Guardar se audita
  (`agenda.booking_page.updated`, solo nombres de campos, `enabled` y `slug`).
- La URL pública es `AGENDA_PUBLIC_BASE_URL/<slug>` (por defecto `FRONTEND_PUBLIC_URL + /reservar`). La genera el
  frontend Angular con la API JSON pública.
- Todo lo público responde `404 booking_page_not_found` (mismo error) si la página no existe o está apagada, la
  empresa no está `active` o no tiene acceso a Agenda. No se revela la causa.
- Solo se ofrecen combinaciones reservables: sucursal activa, servicio activo con `online_booking`, ofrecido en la
  sucursal, y al menos un profesional activo con `online_booking` que lo realice en esa sucursal.
- Los precios y anticipos salen del servidor; con `show_prices=false` se quitan de la página y de los horarios.

## Reserva en línea

- Misma ruta que el panel: `begin_read_committed()` → `booking._book(..., online_only=True, apply_policy=True,
  source="portal")` con bloqueo `FOR UPDATE` de profesionales y recursos y recálculo con el motor. El portal y el panel
  compiten por el mismo horario sin empalmes (prueba de concurrencia en MySQL).
- Estado: `pending_confirmation`, o `confirmed` si `auto_confirm` y el servicio **no** pide anticipo.
- Cliente: nombre, teléfono y correo obligatorios. Si el correo (sin distinguir mayúsculas) o el teléfono coinciden con
  un cliente activo de la empresa, la cita se liga a él **sin devolver ni modificar** sus datos; si no, se crea uno.
- El visitante nunca recibe historial, notas, ni datos de contacto; `created_by` es nulo y la auditoría
  (`agenda.appointment.booked_online`) no guarda datos personales (`source`, `status`, `new_client`).
- Anti-bots: `form_token` firmado (`SECRET_KEY`, sal `agenda-booking-form`, ligado al slug, vigencia 2 h, tiempo
  mínimo de llenado `AGENDA_PUBLIC_MIN_FILL_SECONDS`, 3 s por defecto), campo trampa `company_url`, Cloudflare
  Turnstile si `TURNSTILE_SECRET_KEY` está configurada (la página entrega `turnstile_site_key`) y límites por IP
  (`RATELIMIT_AGENDA_PUBLIC_READ` 60/min, `RATELIMIT_AGENDA_PUBLIC_BOOK` 5/min y 20/h) y por página
  (`RATELIMIT_AGENDA_PUBLIC_BOOK_PAGE` 300/día).

## Enlace privado

- Al reservar se genera `secrets.token_urlsafe(32)` y solo se guarda su SHA-256 en
  `agenda_appointments.public_token_hash` (único). El token se devuelve una sola vez (`manage_token`, `manage_url`). Igual que la cotización por enlace, el token va en
  el `#fragmento` de la URL del frontend (`/reservar/cita#<token>`) y en el **cuerpo** de las peticiones a la API: nunca
  queda en bitácoras del servidor ni en el encabezado `Referer`.
- Con el enlace se ve el resumen, se cancela (motivo opcional; por defecto «Cancelada por el cliente en línea») y se
  reprograma con el mismo motor (ignorando la propia cita y solo con profesionales en línea).
- Cancelar o reprogramar solo en citas `pending_confirmation`, `pending_payment` o `confirmed`, futuras y antes de
  `inicio − min_advance_minutes` (la misma anticipación mínima de las reservas); si no, `409 self_service_closed`.
  Reprogramar además requiere la página publicada. Todo queda en el historial (`details.source = "portal"`, actor nulo)
  y en la auditoría (`agenda.appointment.canceled_online`, `agenda.appointment.rescheduled_online`).
- Las respuestas públicas llevan `Cache-Control: no-store` y `X-Robots-Tag: noindex`.

## API (`/api/v1`)

| Ruta | Acceso |
|---|---|
| `GET /agenda/booking-page` | `agenda.read` + `require_app('agenda')` |
| `PUT /agenda/booking-page` | `agenda.settings.manage` + `require_app('agenda')` |
| `GET /agenda/booking-page/qr.{png,svg}` | `agenda.read` + `require_app('agenda')` |
| `GET /public/agenda/{slug}` | público |
| `GET /public/agenda/{slug}/availability?branch_id=&service_id=&variant_id=&professional_id=&from=&days=` (1–7) | público |
| `POST /public/agenda/{slug}/bookings` (`Idempotency-Key` opcional) | público |
| `POST /public/agenda/manage/view`, `/availability`, `/cancel`, `/reschedule` (`{"token": …}` en el cuerpo) | público (token) |

Errores nuevos: `invalid_slug` (422); `slug_taken`, `slug_reserved`, `self_service_closed` (409);
`booking_page_not_found`, `booking_not_found` (404); `form_expired`, `captcha_failed`, `invalid_request` (400);
`too_fast` (429). Además los de reserva, cliente e idempotencia.

## Pruebas

- `tests/test_agenda_public01.py` (27 pruebas, SQLite): configuración, validación de slug y unicidad entre empresas,
  permisos y QR; página con solo la oferta en línea, oculta si está apagada, la empresa suspendida o sin acceso a
  Agenda; horarios sin precios; reserva pendiente con enlace privado (hash), historial y auditoría sin datos
  personales; confirmación automática y anticipo; cliente existente sin exponerlo ni cambiarlo; validaciones y
  anti-bots (trampa, token falso o de otra página, llenado rápido, Turnstile); reglas de anticipación y profesionales
  en línea; idempotencia; ver, cancelar y reprogramar por enlace, ventana cerrada y página apagada; aislamiento.
- `tests/integration/test_agenda_booking_concurrency.py` (+1, MySQL + API en :5001): 5 reservas públicas contra 1 del
  panel en el mismo horario; gana exactamente una.
- Suite completa: **762 passed**. Migración probada `upgrade → downgrade → upgrade` en MySQL de pruebas; `db check`
  sin diferencias.
