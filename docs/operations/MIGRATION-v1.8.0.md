# Migración y rollback v1.8.0 (EasiAcc Suite y EasiAcc Agenda)

Catorce migraciones **aditivas**, en orden: `c18000000001` → `c19000000001` → … → `c32000000001`.

| Revisión | Hito | Cambios |
|---|---|---|
| `c19000000001` | AGENDA-CORE-01 | `product_code` en `billing_plans` y `tenant_subscriptions` (`events` por defecto, las filas existentes quedan como Events), índice `(tenant_id, product_code, status)`, tabla `tenant_terminology`; bandera `suite.agenda` sembrada **apagada**. |
| `c20000000001` | AGENDA-CORE-02 | `branches`, `branch_schedules`, `schedule_exceptions`, `agenda_resources`. |
| `c21000000001` | AGENDA-CATALOG-01 | Servicios, variantes, categorías y profesionales de Agenda (10 tablas). |
| `c22000000001` | AGENDA-BOOKING-01 | `agenda_booking_settings`, `agenda_appointments`, `agenda_appointment_resources`. |
| `c23000000001` | AGENDA-BOOKING-02 | `agenda_appointment_items`, `agenda_appointment_history`; columnas `notes`, `cancel_reason`. |
| `c24000000001` | AGENDA-CALENDAR-01 | `agenda_calendar_blocks`. |
| `c25000000001` | AGENDA-CALENDAR-02 | `agenda_appointment_series`; `series_id`. |
| `c26000000001` | AGENDA-PUBLIC-01 | `agenda_booking_pages`; `public_token_hash`. |
| `c27000000001` | AGENDA-PUBLIC-02 | `agenda_policy_versions`; columnas de políticas y consentimiento. |
| `c28000000001` | AGENDA-PAYMENTS-01 | `agenda_appointment_payments`, `agenda_payment_refunds`, `agenda_payment_links`. |
| `c29000000001` | AGENDA-NOTIF-01 | `agenda_notification_settings`, `agenda_notifications`; `public_token_enc`, `whatsapp_opt_in_at`; bandera `agenda.whatsapp` **apagada**. |
| `c30000000001` | AGENDA-BILLING-01 / CFDI-01 | `tenant_fiscal_profiles`, `billing_invoices`; bandera `billing.cfdi` **apagada**. |
| `c31000000001` | AGENDA-WAITLIST-01 | `agenda_waitlist_entries`. |
| `c32000000001` | AGENDA-COMMISSIONS-01 | `agenda_commission_rules`, `agenda_commissions`, `agenda_commission_settlements`. |

Todas las tablas nuevas empiezan vacías; ninguna migración modifica datos de Events salvo el valor por defecto
`events` de `product_code`.

```bash
flask db upgrade          # c18000000001 → c32000000001
```
Verificación: `flask db current` → `c32000000001 (head)`; `flask db check` sin diferencias.

**Probado** (2026-12-07, MySQL 8, base de pruebas): cada migración upgrade → downgrade → upgrade en su sprint; la
cadena completa `c32 → c18 → c32` sin errores; `flask db check` limpio; suite completa **892 passed**.
**No ejecutado en producción.**

## Configuración
Nada es obligatorio para seguir operando Events: Agenda, WhatsApp y CFDI quedan apagados.
- **Agenda** (solo si se va a probar en staging): encender `suite.agenda` y dar una suscripción de Agenda a la
  empresa de prueba. Opcionales `AGENDA_PUBLIC_BASE_URL` (página pública de reservas) y `AGENDA_LINK_KEYS` (llaves
  Fernet, secreto; sin ellas los avisos no llevan el enlace privado). Detalle en `docs/agenda/OPERACION-AGENDA.md`.
- **WhatsApp** (plantillas de Meta pendientes): `AGENDA_WHATSAPP_BACKEND=disabled` por defecto.
- **CFDI** (D-11, PAC pendiente): `CFDI_PROVIDER=disabled` por defecto; los datos del emisor los define el contador.
  **No encender `billing.cfdi` ni `suite.agenda` en producción sin autorización del dueño.**
- **Cron** (nuevas líneas en `deploy/scripts/crontab.example`; sin las banderas no hacen nada):
  `flask agenda expire-holds` (cada minuto; también vence la lista de espera), `flask agenda notifications`
  (cada 5 min), `flask agenda reconcile-payments` (cada 10 min) y `flask billing cfdi-run` (cada 15 min).

## Orden de despliegue
1. Respaldo de la base de datos (y prueba de restauración).
2. Backend v1.8.0 (incluye las migraciones). Los contratos de API de Events no cambian; `GET /billing/plans` agrega
   `product_code` y solo lista planes de Events; el autoservicio de pago solo vende Events.
3. Frontend v1.8.0 (incluye la PWA: `sw.js` y el manifest sin caché en nginx; si hay Cloudflare delante, «bypass»
   de caché para `/sw.js`).
4. Líneas de cron nuevas.

## Rollback
- `flask db downgrade c18000000001` y desplegar backend v1.7.0 / frontend v1.7.0.
- **Pérdida de datos** al bajar: todo lo de Agenda (sucursales, servicios, profesionales, citas, cobros de citas,
  avisos, lista de espera, comisiones), terminología, datos fiscales y facturas CFDI, y la columna `product_code`
  (las suscripciones de Agenda, si las hubiera, quedarían como de Events: revisarlas antes). Con las banderas
  apagadas y sin empresas de Agenda, estas tablas están vacías.
- Frontend: si se retira v1.8.0 después de que los navegadores registraron el service worker, publicar un `sw.js`
  que solo llame a `self.registration.unregister()` (ver `docs/PWA.md` del frontend). El SW no guarda la app, así que
  la versión anterior carga igual.
