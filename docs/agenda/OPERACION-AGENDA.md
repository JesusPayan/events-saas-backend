# Operación de EasiAcc Agenda (runbook)

Guía para operar Agenda en staging y producción. Complementa `deploy/README.md` (servidor, imágenes, backups) y
`docs/OPERACION.md`. **Nada de esto se ha desplegado:** encender Agenda en un entorno real requiere la autorización
del dueño y las decisiones pendientes de la última sección.

## 1. Banderas de plataforma

Se cambian con `PATCH /api/v1/platform/feature-flags/<code>` `{"enabled": true|false}`. Requiere el permiso de
plataforma `platform.flags.manage` y cada cambio queda en la auditoría (`feature_flag.updated`).

| Bandera | Sembrada | Efecto | Encender cuando |
|---|---|---|---|
| `suite.agenda` | apagada | Muestra Agenda en el selector de apps; el acceso además exige una suscripción de Agenda vigente con `agenda.access` | Planes y precios de Agenda aprobados (D-09) |
| `payments.mercadopago_connect` | apagada | Cada empresa conecta su Mercado Pago (anticipos en línea de Agenda y cobros de Events) | App de Mercado Pago aprobada y variables `MP_CONNECT_*` configuradas |
| `billing.cfdi` | apagada | Genera facturas CFDI de los cobros de EasiAcc | PAC contratado (D-11) y datos fiscales del emisor validados por el contador |

Apagar una bandera es el rollback funcional inmediato: no borra datos.

## 2. Tareas programadas (cron)

Todas son idempotentes y seguras de repetir. Una sola instancia por tarea (`flock`). Están en
`deploy/scripts/crontab.example`.

| Tarea | Frecuencia sugerida | Qué hace | Si falla |
|---|---|---|---|
| `flask agenda expire-holds` | cada minuto | Vence los apartados `pending_payment` cuyo plazo terminó y libera el horario | Los horarios apartados siguen ocupados hasta la siguiente corrida |
| `flask agenda reconcile-payments` | cada 10 min | Consulta en Mercado Pago los anticipos en línea recientes sin pago confirmado (por si el webhook no llegó) y vence enlaces expirados | Los anticipos se confirman cuando llegue el webhook o la siguiente corrida |
| `flask agenda notifications` | cada 5 min | Encola recordatorios de citas y envía los avisos pendientes (correo y WhatsApp) con reintentos | Los avisos quedan en cola (`retry`) y se ven en «Avisos a clientes» |
| `flask billing cfdi-run` | cada 15 min | Timbra facturas `pending` y reintenta `failed` vencidas. Sin `billing.cfdi` o sin PAC no hace nada | Las facturas quedan `failed` con el motivo; se reintentan desde `/platform/invoices` |
| `flask payments reminders` | cada hora | Recordatorios internos de plazos de pago (Events) | — |

Las salidas van a `/var/log/eventos-agenda.log` y `/var/log/eventos-billing.log`. Un código de salida distinto de 0
debe alertar (revisar el log).

## 3. Variables de entorno

Las de la plataforma están en `deploy/env/backend.env.example`. Las de Agenda (todas opcionales salvo lo indicado):

| Variable | Uso | Producción |
|---|---|---|
| `AGENDA_LINK_KEYS` | Llaves Fernet (separadas por coma; la primera cifra) del enlace privado que va en los avisos | **Necesaria**: sin ella los avisos salen sin enlace. Generar con `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Para rotar: anteponer la nueva y conservar la anterior |
| `AGENDA_PUBLIC_MIN_FILL_SECONDS` | Tiempo mínimo para llenar el formulario público (anti-bot) | Dejar el valor por defecto (3) |
| `TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY` | Captcha de Cloudflare en la reserva pública | Recomendado |
| `AGENDA_WHATSAPP_BACKEND` | `disabled` (defecto) / `console` / `cloud_api` | `disabled` hasta tener plantillas aprobadas por Meta |
| `AGENDA_WHATSAPP_TOKEN`, `AGENDA_WHATSAPP_PHONE_NUMBER_ID`, `AGENDA_WHATSAPP_API_VERSION` | Cloud API de Meta | Solo con `cloud_api` |
| `MP_CONNECT_CLIENT_ID`, `MP_CONNECT_CLIENT_SECRET`, `MP_CONNECT_REDIRECT_URI`, `MP_CONNECT_WEBHOOK_BASE_URL`, `MP_CONNECT_WEBHOOK_SECRET`, `PAYMENTS_TOKEN_KEYS` | Mercado Pago de cada empresa (anticipos) | Solo con `payments.mercadopago_connect` |
| `CFDI_PROVIDER` y `CFDI_ISSUER_*`, `CFDI_PRODUCT_KEY`, `CFDI_UNIT_KEY`, `CFDI_PRICES_INCLUDE_TAX`, `CFDI_TAX_RATE`, `CFDI_PAYMENT_FORM` | Facturación CFDI | `disabled` hasta D-11; los valores fiscales los da el contador (no hay valores por defecto) |
| `SMTP_*` (existentes) | Correo de los avisos | Necesarias para avisos por correo |

`FLASK_ENV=test` con la base `crm_events_test` habilita además `flask e2e grant-agenda` (solo para las pruebas E2E;
fuera de ese entorno el comando se niega).

## 4. Staging (preparado, sin crear recursos)

Staging usa la misma pila (`deploy/docker-compose.yml`) con otro `STACK_NAME`, **otra base de datos** y credenciales
de **prueba**. Pasos cuando el dueño lo autorice:

1. Crear la base `eventos_saas_staging` y su usuario (solo sobre esa base). Nunca apuntar staging a producción.
2. Copiar `deploy/env/backend.staging.env.example` a `env/backend.env` del stack de staging y llenar los secretos
   (llaves nuevas, distintas de producción; Mercado Pago de PRUEBA; `CFDI_PROVIDER=fake` para ver el flujo sin timbrar).
3. `scripts/deploy.sh <tag>` (backup → migraciones → arranque → verificación).
4. Instalar el cron de Agenda (sección 2) con rutas del stack de staging.
5. Encender `suite.agenda` **solo en staging**, crear un plan de prueba en `/platform/plans` y suscribir una empresa
   de prueba.
6. Recorrido de aceptación: lista de verificación de `docs/agenda/AGENDA-QA-01.md` (sección «Aceptación en staging»).

## 5. Monitoreo y respuesta

| Señal | Dónde | Acción |
|---|---|---|
| Avisos fallidos o en reintento | «Avisos a clientes» (`/agenda/notifications`) y log del cron | Revisar SMTP o WhatsApp; los avisos se reintentan solos |
| Anticipos pagados que no confirman la cita | Corte de caja y log de `reconcile-payments` | Revisar el webhook de Mercado Pago (`MP_CONNECT_WEBHOOK_*`) |
| Facturas `failed` | `/platform/invoices` | Ver `last_error`; corregir datos y «Reintentar» |
| Picos de 429 en `/api/v1/public/agenda/*` | Logs de gunicorn y Caddy | Límites por IP (configuración `RATELIMIT_AGENDA_PUBLIC_*`, con valores por defecto en el código); revisar si es un bot y activar Turnstile |
| Tablero lento con rangos largos | Tiempos del endpoint `/agenda/dashboard` | Esperado < 1 s con 62 días y ~24 mil citas (ver AGENDA-QA-01) |

## 6. Rollback

- **Funcional:** apagar `suite.agenda` (o `payments.mercadopago_connect`, `billing.cfdi`). Los datos se conservan y
  vuelven a estar disponibles al encender.
- **Versión:** `scripts/deploy.sh <tag-anterior>`. Las migraciones de Agenda son aditivas (tablas y columnas nuevas),
  así que la versión anterior funciona con el esquema nuevo. No ejecutar `downgrade` en producción sin backup y
  autorización.
