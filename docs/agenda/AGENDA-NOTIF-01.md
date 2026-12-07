# AGENDA-NOTIF-01 — Sprint 11: avisos de citas al cliente (correo y WhatsApp)

Rama `feature/AGENDA-NOTIF-01` (backend y frontend), desde `development`. Migración aditiva `c29000000001`.
Todo sigue detrás del acceso a Agenda (bandera `suite.agenda` **apagada**). WhatsApp tiene además su propia bandera de
plataforma `agenda.whatsapp` (**apagada**) y un adaptador que por defecto está desactivado
(`AGENDA_WHATSAPP_BACKEND=disabled`). No se envió ningún mensaje real durante el desarrollo (correo simulado y
adaptador de WhatsApp en memoria).

## Alcance entregado

| Funcionalidad | Estado |
|---|---|
| Avisos por correo al cliente: reserva recibida/confirmada, confirmación del negocio, cambio de horario, cancelación, apartado vencido | Implementado y probado |
| Recordatorios 24 h y 2 h antes (configurables por empresa) | Implementado y probado |
| Enlace privado de la cita en los avisos (cifrado, nunca en texto plano en la base) | Implementado y probado |
| Configuración por empresa: correo, recordatorios, WhatsApp, mensaje adicional (300 caracteres) | Implementado y probado |
| Historial de avisos por cita (destinatario enmascarado) y «Reenviar datos de la cita» (3 por día) | Implementado y probado |
| WhatsApp con plantillas de Cloud API de Meta, con consentimiento del cliente revocable en «Mi cita» | Implementado y probado (adaptador simulado) |
| Cola con reintentos y cron `flask agenda notifications` | Implementado y probado |

**No incluido:** cuentas de WhatsApp por empresa (hoy el adaptador es de la plataforma), consentimiento de WhatsApp
capturado por el personal en el panel, correo HTML con marca, SMS, avisos al personal del negocio (siguen siendo los
internos de S10), avisos de creación o cancelación de cada cita de una serie (las series solo reciben recordatorios).

## Modelo

- `agenda_notification_settings` (una fila por empresa; sin fila = valores por defecto): `email_enabled` (sí),
  `remind_24h` (sí), `remind_2h` (no), `whatsapp_enabled` (no), `extra_message`.
- `agenda_notifications`: un aviso por cita, evento y canal. `dedupe_key` única
  `agenda:{cita}:{evento}:{canal}:{sufijo}` evita duplicados (el sufijo es el nuevo inicio en cambios de horario y el
  inicio en recordatorios). `status`: `queued`, `sending`, `sent`, `skipped`, `failed`; `skip_reason`, `attempts`,
  `next_attempt_at`, `last_error`, `provider_message_id`. El cuerpo guardado reemplaza el enlace privado por
  `[enlace privado]`.
- `agenda_appointments.public_token_enc`: el token del enlace privado cifrado con Fernet (`AGENDA_LINK_KEYS`, llaves
  separadas de las de pagos). El hash SHA-256 de S8 sigue siendo el que autentica. Sin llaves, el correo pide usar el
  enlace recibido al reservar.
- `agenda_appointments.whatsapp_opt_in_at`: consentimiento del cliente para WhatsApp (casilla nunca premarcada).

## Flujo

1. Todo cambio de una cita pasa por `agenda_booking_service._history`, que llama a
   `agenda_notification_service.on_history`. Esta encola un aviso por canal activo **en la misma transacción**, dentro
   de un `SAVEPOINT`, y nunca lanza excepciones (una falla al encolar no rompe la reserva).
2. Eventos: `created` (no para walk-in ni series), `confirmed` (desde `pending_confirmation` o `pending_payment`),
   `rescheduled`, `canceled` (no para cancelaciones de series), `hold_expired`; `reminder_24h`/`reminder_2h` los encola
   el cron; `summary` es el reenvío manual.
3. El cron `flask agenda notifications [--limit 50]` (sugerido cada 5 minutos) encola recordatorios (omite citas
   creadas dentro de la ventana y el de 24 h si ya toca el de 2 h), reclama la cola poniendo `sending` (con tiempo
   límite de 15 minutos para recuperar envíos atorados) y envía.
4. El texto se genera **al enviar**, con el estado actual de la cita. Un aviso desactualizado se marca `skipped`:
   `appointment_changed`, `appointment_past`, `already_informed` (p. ej. confirmación cuando la reserva ya se informó
   confirmada), `disabled`, `no_recipient`, `no_consent`.
5. Reintentos: espera de 5·2^intentos minutos; tras 5 intentos queda `failed`. WhatsApp: 5xx y 429 se reintentan, otros
   4xx no.

## Correo

Transaccional (no requiere suscripción del cliente), texto plano, con `email_service.send_email` (se agregaron
`sender_name` y `reply_to` opcionales, compatibles). Remitente «{negocio} (EasiAcc Agenda)» y respuesta al correo de la
sucursal. Fecha y hora en la zona de la sucursal («martes 8 de diciembre de 2026», «4:05 p.m.»), servicio,
profesional, sucursal y dirección, total y anticipo, mensaje adicional del negocio y enlace privado (solo citas del
portal; las del panel indican contactar al negocio).

## WhatsApp

Se envía solo si se cumplen todas: bandera `agenda.whatsapp`, adaptador configurado, la empresa lo activó y el cliente
aceptó en el portal (puede revocarlo en «Mi cita»). Plantillas que deben aprobarse en Meta (idioma `es_MX`):

| Plantilla | Parámetros |
|---|---|
| `easiacc_agenda_created`, `_confirmed`, `_rescheduled`, `_reminder_24h`, `_reminder_2h`, `_summary` | nombre, negocio, servicio, fecha, hora, sucursal |
| `easiacc_agenda_canceled`, `_hold_expired` | nombre, negocio, fecha, hora |

Adaptadores (`AGENDA_WHATSAPP_BACKEND`): `disabled` (por defecto), `memory` (pruebas), `console` (registro) y
`cloud_api` (Graph API de Meta con `AGENDA_WHATSAPP_TOKEN` y `AGENDA_WHATSAPP_PHONE_NUMBER_ID`). Teléfonos se
normalizan a E.164 con 52 por defecto.

## Configuración

| Variable | Uso |
|---|---|
| `AGENDA_LINK_KEYS` | Llaves Fernet (separadas por coma, la primera cifra) para el enlace privado en los avisos. **Necesaria en producción.** |
| `AGENDA_WHATSAPP_BACKEND` | `disabled` / `memory` / `console` / `cloud_api` |
| `AGENDA_WHATSAPP_TOKEN`, `AGENDA_WHATSAPP_PHONE_NUMBER_ID`, `AGENDA_WHATSAPP_API_VERSION` | Cloud API de Meta |
| `SMTP_HOST`, `SMTP_FROM_EMAIL` (existentes) | Sin ellas los avisos de correo quedan en cola |

## Permisos y API (`/api/v1`)

| Método y ruta | Permiso |
|---|---|
| `GET /agenda/notification-settings` | `agenda.read` |
| `PATCH /agenda/notification-settings` | `agenda.settings.manage` (`409 whatsapp_unavailable`) |
| `GET /agenda/appointments/{id}/notifications` | `agenda.read` |
| `POST /agenda/appointments/{id}/notifications/resend` | `agenda.update` (`202`; `409 appointment_not_active`, `notifications_disabled`; `429 resend_limit_reached`) |
| `POST /public/agenda/manage/notifications` | Público (token en el cuerpo; `{token, whatsapp}`) |

Cambios compatibles: `notifications` (`mail`, `whatsapp`) en la página pública y en la cita del portal;
`whatsapp_opt_in` opcional al reservar. Auditoría: `agenda.notifications.settings_updated` (sin el texto),
`agenda.notification.resend_requested`, `agenda.appointment.whatsapp_opt_in` / `whatsapp_opt_out`.

## Privacidad y decisiones pendientes

- Los avisos los envía EasiAcc a nombre del negocio (encargado); el negocio es responsable de los datos. Los textos de
  los correos y la leyenda de consentimiento de WhatsApp requieren **revisión legal** antes de producción.
- Decidir con el dueño: correo encendido por defecto; quién paga y administra WhatsApp (cuenta de la plataforma o de
  cada empresa) y la aprobación de plantillas en Meta; consentimiento de WhatsApp registrado por el personal.

## Pruebas

- `tests/test_agenda_notif01.py` (27 pruebas, SQLite, correo y WhatsApp simulados): configuración y permisos, enlace
  privado con y sin llaves, eventos de confirmación, cambio, cancelación y vencimiento, walk-in, avisos
  desactualizados, falla al encolar sin romper la reserva, recordatorios y sus exclusiones, reintentos y envíos
  atorados, historial, reenvío con límite y aislamiento entre empresas, WhatsApp con y sin consentimiento, adaptador
  Cloud API, normalización de teléfonos y textos en español.
- Suite completa (SQLite + integración MySQL con la API en :5001): **840 passed**.
- Migración probada `upgrade → downgrade → upgrade` en MySQL de pruebas; `db check` sin diferencias.
- Recorrido en la base de desarrollo con el frontend (correo a archivo, WhatsApp en memoria): configuración, reserva con
  consentimiento, correo con enlace que abre «Mi cita», parámetros de plantilla, revocar consentimiento y reenvío.
  Datos restaurados y bandera `agenda.whatsapp` eliminada.
