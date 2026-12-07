# Changelog

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y versionado semántico.
La versión técnica **1.1.0** corresponde al lanzamiento comercial **EasiAcc Events 1.0**.
Los PR citados son del repositorio backend salvo que se indique `frontend#`.

## [Sin publicar]

### Agregado
- **AGENDA-REPORTS-01** — Reportes avanzados de Agenda (`agenda.reports.read`), con los filtros y el periodo del
  tablero:
  - `GET /api/v1/agenda/reports/attendance`: inasistencias y cancelaciones por profesional, servicio o sucursal contra el
    periodo anterior.
  - `clients`: nuevos y recurrentes, retención a 30/60/90 días y clientes que dejaron de venir.
  - `demand`: mapa de calor por día y hora local con ocupación.
  - `revenue`: atendidas, valor, ticket promedio, cobrado neto y comisiones por profesional o servicio.

  Cada uno se exporta en `.csv` y `.xlsx` (`agenda.reports.export`). Sin migraciones; el horario efectivo de los
  profesionales sale de `_working_intervals`, que ahora comparten el tablero y la demanda.
- **AGENDA-EXPORT-01** — Exportaciones de Agenda en Excel: `GET /api/v1/agenda/reports/appointments.xlsx` y
  `payments.xlsx`, con el mismo contenido, filtros, permiso (`agenda.reports.export`) y límite (5,000 filas) que los
  CSV. Los importes se escriben como números con dos decimales (se pueden sumar) y el texto que empieza con `=`, `+`,
  `-` o `@` se neutraliza. `build_excel` acepta `number_columns` opcional (sin cambio para inventario).

### Pruebas
- `tests/test_agenda_export01.py` (3) y `tests/test_agenda_reports01.py` (7). Suite completa: 902 passed.

## [1.8.0] — 2026-12-07

**EasiAcc Suite y EasiAcc Agenda** (Sprints 1–14 y P1: lista de espera, comisiones). Agenda queda **apagada** con la
bandera `suite.agenda` (y además requiere una suscripción de Agenda; no hay planes con precio: D-09). Migraciones
aditivas `c19000000001` → `c32000000001` (ver `docs/operations/MIGRATION-v1.8.0.md`). Compatible con el frontend
v1.8.0. Events no cambia su contrato de API; las suscripciones existentes se tratan como de Events.

### Agregado
- **EasiAcc Suite — núcleo** (AGENDA-CORE-01, Sprint 1 de EasiAcc Agenda; ADR-001 y ADR-002): catálogo de
  aplicaciones (`app/suite_registry.py`: Events disponible, Agenda en vista previa, resto «próximamente»),
  `GET /suite/apps` y `GET /suite/apps/{app}/access` con el acceso decidido en el servidor, decorador `require_app`,
  terminología configurable de Agenda por empresa (`GET|PUT /suite/terminology/agenda`, lista cerrada, presets por
  giro, auditado), permisos `agenda.*` en las plantillas de rol y comando `flask suite sync-roles`.
  Bandera `suite.agenda` **apagada**. Documentación en `docs/agenda/` y `docs/adr/`.
- **Sucursales, horarios y recursos de Agenda** (AGENDA-CORE-02, Sprint 2): sucursales como entidad Core
  (`branches`: dirección, contacto, coordenadas, zona IANA —por defecto la de la empresa— y `slug` único por empresa),
  horario semanal en hora local con varios intervalos por día (`PUT /agenda/branches/{id}/schedule`), días especiales
  cerrados u horario especial (`/agenda/branches/{id}/exceptions`), horario efectivo por día
  (`GET /agenda/branches/{id}/hours`, base del motor de disponibilidad) y recursos por sucursal con capacidad
  (`/agenda/resources`). Desactivar en lugar de borrar; todo auditado (`agenda.branch.*`, `agenda.resource.*`); acceso
  con `require_app('agenda')` y permisos `agenda.read`, `agenda.branches.manage`, `agenda.resources.manage`. Límite de
  sucursales activas por plan con el derecho `agenda.branches` (solo con `BILLING_ENFORCE_ENTITLEMENTS`).
  Ver `docs/agenda/AGENDA-CORE-02.md`.
- **Servicios y profesionales de Agenda** (AGENDA-CATALOG-01, Sprint 3): categorías opcionales, servicios con duración,
  tiempos de preparación y limpieza, precio y moneda, capacidad por cita, anticipo (sin anticipo, fijo o porcentaje,
  calculado en el servidor), hasta 20 variantes, sucursales donde se ofrecen y recursos requeridos por tipo
  (`/agenda/service-categories`, `/agenda/services`). Profesionales con cuenta de EasiAcc opcional, color, servicios con
  precio y duración especiales, sucursales, horario semanal por sucursal sin traslapes entre sucursales, ausencias y
  disponibilidad efectiva por día (`/agenda/professionals`, `/{id}/schedule`, `/{id}/time-off`, `/{id}/hours`; aún sin
  citas). Desactivar en lugar de borrar; todo auditado (`agenda.category.*`, `agenda.service.*`,
  `agenda.professional.*`); permisos `agenda.services.manage` y `agenda.professionals.manage`. Límite de profesionales
  activos por plan con el derecho `agenda.professionals` (solo con `BILLING_ENFORCE_ENTITLEMENTS`).
  Ver `docs/agenda/AGENDA-CATALOG-01.md`.
- **Motor de disponibilidad de Agenda** (AGENDA-BOOKING-01, Sprint 4; portado de agenda-saas y extendido):
  `GET /agenda/availability` calcula los espacios libres por día y servicio: horario efectivo de la sucursal ∩ horario
  del profesional − ausencias − citas que ocupan agenda (con preparación y limpieza, en cualquier sucursal) − apartados
  vigentes, con los recursos que requiere el servicio (cantidad y capacidad), variantes, duración y precio especiales,
  sesiones grupales y motivo por día sin espacios. Horas locales en la zona IANA de la sucursal (incluye cambio de
  horario), respuesta en UTC. Reglas de reserva por empresa (`GET|PUT /agenda/settings/booking`: intervalo,
  anticipación mínima, días máximos; auditado). Solo consulta: crear citas llega en S5.
  Ver `docs/agenda/AGENDA-BOOKING-01.md`.
- **Reserva de citas de Agenda** (AGENDA-BOOKING-02, Sprint 5): `POST /agenda/appointments` reserva en una
  transacción `READ COMMITTED` que bloquea profesionales y recursos (`FOR UPDATE`, orden por id) y recalcula con el
  motor de disponibilidad (`409 slot_unavailable`); «cualquier profesional», recursos asignados, sesiones grupales,
  cliente existente o nuevo, `Idempotency-Key`. Precio, duración y anticipo congelados; apartados `pending_payment`
  con vencimiento y `flask agenda expire-holds`; máquina de estados con historial (`/{id}/status`), cancelación con
  motivo (`/{id}/cancel`), reprogramación conservando el precio (`/{id}/reschedule`), lista y detalle de citas y
  búsqueda de clientes (`GET /agenda/clients`). Prueba de concurrencia contra MySQL sin doble reserva.
  Ver `docs/agenda/AGENDA-BOOKING-02.md`.
- **Calendario de Agenda** (AGENDA-CALENDAR-01, Sprint 6): `GET /agenda/calendar` (citas, bloqueos, profesionales,
  recursos y horario efectivo de la sucursal por rango, hasta 42 días), bloqueos de horario por profesional o recurso
  (`GET|POST /agenda/blocks`, `DELETE /agenda/blocks/{id}`; baja lógica, auditados, sin pisar citas y con el mismo
  candado `FOR UPDATE` que una reserva) que el motor de disponibilidad respeta, y walk-ins
  (`POST /agenda/appointments/walk-in`: cliente opcional, empieza ahora, `Idempotency-Key`). Mover citas desde el
  calendario usa la reprogramación existente. Ver `docs/agenda/AGENDA-CALENDAR-01.md`.
- **Búsqueda, citas recurrentes, perfil de cliente e iCalendar** (AGENDA-CALENDAR-02, Sprint 7): búsqueda en
  `GET /agenda/appointments` (`q` por cliente, teléfono, correo, servicio o notas y `service_id`); series de 2 a 26
  citas semanales, cada 2 semanas o mensuales a la misma hora local (`POST /agenda/appointments/recurring` y
  `/preview`, «todo o nada» u omitir ocupadas, `Idempotency-Key`; `GET /agenda/series/{id}` y `/cancel` para las
  futuras); perfil de cliente con métricas e historial (`GET|PATCH /agenda/clients/{id}`, edición auditada sin copiar
  datos personales) y exportación `.ics` de una cita o de un rango (`/agenda/appointments/{id}/ics`,
  `/agenda/calendar.ics`). Ver `docs/agenda/AGENDA-CALENDAR-02.md`.
- Migración aditiva `c25000000001`: tabla `agenda_appointment_series` y columna `series_id` en `agenda_appointments`.
- **Página pública de reservas de Agenda** (AGENDA-PUBLIC-01, Sprint 8): configuración por empresa
  (`GET|PUT /agenda/booking-page`: slug único en la plataforma, publicar, textos, confirmación automática y mostrar
  precios; auditado) y QR PNG/SVG; API pública sin sesión (`/public/agenda/{slug}`, `/availability`, `/bookings`) con el
  mismo motor y el mismo bloqueo transaccional del panel (`online_only`, reglas de anticipación siempre aplicadas),
  cliente ligado por correo o teléfono sin exponer datos, `Idempotency-Key`, token de formulario firmado, campo trampa,
  Turnstile opcional y límites por IP y por página. Enlace privado de la cita (token aleatorio; solo se guarda su
  SHA-256) para ver, cancelar y reprogramar hasta la anticipación mínima. Nuevo origen de cita `portal`. Todo detrás
  de `suite.agenda` (apagada). Ver `docs/agenda/AGENDA-PUBLIC-01.md`.
- **Cobros de citas** (AGENDA-PAYMENTS-01, Sprint 10): cobros manuales por cita (efectivo, tarjeta en terminal,
  transferencia, otro; anticipo o pago, sin exceder el saldo), anular registros equivocados con motivo, reembolsos
  totales o parciales (manuales o por la API de Mercado Pago con el token de la empresa), anticipo en línea desde el
  portal (cita `pending_payment` apartada `deposit_hold_minutes`, Checkout Pro de la empresa, confirmación solo al
  consultar el pago en la API; pago tardío o monto distinto quedan para revisión sin revivir el horario), conciliación
  (`POST /agenda/payment-links/{id}/sync` y `flask agenda reconcile-payments`) y corte de caja (`GET /agenda/payments`,
  totales por moneda y forma de pago). Resumen `payments` en el detalle de la cita y `booking.payment` en el portal;
  `POST /public/agenda/manage/pay`; notificación en `/payments/mercadopago/webhook/agenda/{public_id}`. Todo el cobro
  en línea sigue detrás de la bandera `payments.mercadopago_connect` (**apagada**). Ver
  `docs/agenda/AGENDA-PAYMENTS-01.md`.
- **Tablero y reportes de Agenda** (AGENDA-DASH-01, Sprint 12): `GET /agenda/dashboard` (`agenda.reports.read`) con
  hoy (citas, próximas, por confirmar, cobros por revisar), indicadores contra el periodo anterior (agendadas,
  atendidas, inasistencia, cancelación, en línea, clientes nuevos y recurrentes, ocupación), cobrado neto y valor
  promedio por moneda, serie diaria, servicios, profesionales, origen y sucursales; filtros por periodo (máx. 62 días),
  sucursal y profesional. Exportaciones CSV de citas y cobros (`/agenda/reports/{appointments,payments}.csv`,
  `agenda.reports.export`). **Finanzas** incluye los cobros de citas (`cita_anticipo`, `cita_pago`) y sus reembolsos
  (`reembolso_cita`) como movimientos derivados, sin copiar datos. Sin migración. Ver `docs/agenda/AGENDA-DASH-01.md`.
- **Planes administrables y base de CFDI** (AGENDA-BILLING-01, Sprint 13; migración `c30000000001`, aditiva):
  el dueño de la plataforma crea planes de Events o de Agenda (`/billing/admin/plans`, `platform.plans.manage`) que
  nacen **inactivos y sin precio**, captura sus límites por producto (`agenda.access`, `agenda.branches`,
  `agenda.professionals`; los de Events) y su primer precio; los cambios posteriores siguen por versiones (`reprice`).
  Activar exige precio y límites; los límites no cambian si el plan tiene suscripciones. **No se siembran precios de
  Agenda** (D-09 pendiente) y el autoservicio de Mercado Pago sigue vendiendo solo Events. **CFDI-01 (base)**: datos
  fiscales de cada empresa (`GET|PUT /billing/fiscal-profile`, `billing.manage`; RFC, régimen y uso del CFDI validados
  con catálogos del SAT; la bitácora no guarda valores), facturas de los pagos de suscripción verificados
  (`billing_invoices`, `GET /billing/invoices`, `GET /billing/admin/invoices`, reintento manual) y cron
  `flask billing cfdi-run`. Todo detrás de la bandera `billing.cfdi` (**apagada**) y del proveedor `CFDI_PROVIDER`
  (`disabled`; `fake` solo emite folios de prueba). Sin PAC elegido (D-11) ni datos del emisor, no se timbra nada. Un
  reembolso cancela la factura no timbrada o marca la timbrada para revisión. Ver `docs/agenda/AGENDA-BILLING-01.md`.
- **Calidad de Agenda** (AGENDA-QA-01, Sprint 14; sin migraciones): barrido automático de seguridad de todas las
  rutas privadas de Agenda tomado del mapa de rutas (71 método-ruta: sin sesión 401, sin Agenda 403, ids de otra
  empresa nunca 2xx ni filtran datos), prueba de número de consultas constante en lista, calendario y corte de caja,
  comando `flask e2e grant-agenda` para las pruebas E2E (se niega fuera de `FLASK_ENV=test` con `crm_events_test`),
  runbook `docs/agenda/OPERACION-AGENDA.md`, tareas de Agenda y CFDI en `deploy/scripts/crontab.example`, variables
  de Agenda en `deploy/env/backend.env.example` y `deploy/env/backend.staging.env.example` (staging preparado, sin
  desplegar). Resultados en `docs/agenda/AGENDA-QA-01.md`.
- **Avisos de citas al cliente** (AGENDA-NOTIF-01, Sprint 11): correo transaccional al cliente al reservar, al
  confirmar el negocio, al cambiar de horario, al cancelar y al vencer un apartado, y recordatorios 24 h y 2 h antes
  (cron `flask agenda notifications`, sugerido cada 5 min). Cola `agenda_notifications` con clave única por aviso,
  texto generado al enviar con el estado vigente (los avisos desactualizados se omiten con motivo), reintentos con
  espera creciente y enlace privado de la cita cifrado (`AGENDA_LINK_KEYS`). Configuración por empresa
  (`GET|PATCH /agenda/notification-settings`), historial por cita y reenvío de datos con límite diario
  (`/agenda/appointments/{id}/notifications[/resend]`). WhatsApp con plantillas de Cloud API de Meta detrás de la
  bandera `agenda.whatsapp` (**apagada**) y `AGENDA_WHATSAPP_BACKEND` (`disabled` por defecto), solo con
  consentimiento del cliente en el portal (`whatsapp_opt_in`, revocable con `POST /public/agenda/manage/notifications`).
  `email_service.send_email` acepta `sender_name` y `reply_to` opcionales. Ver `docs/agenda/AGENDA-NOTIF-01.md`.
- **Lista de espera de Agenda** (AGENDA-WAITLIST-01, backlog P1): el personal anota clientes que quieren un horario
  ocupado (sucursal, servicio, profesional opcional, rango de fechas de hasta 90 días, ventana de horas en hora local
  y días de la semana), consulta los horarios que hoy encajan (mismo motor de disponibilidad) y agenda desde la entrada
  con `Idempotency-Key` (`booking.create_appointment`; si el horario ya no está libre la entrada sigue en espera). El
  detalle de una cita que liberó su horario ofrece a los clientes de la lista que encajan
  (`GET /agenda/appointments/{id}/waitlist-candidates`). Endpoints `/agenda/waitlist[/{id}[/contacted|/cancel|/matches
  |/book]]` con `agenda.read|create|update`, auditados (`agenda.waitlist.*`). Sin avisos automáticos al cliente.
  `flask agenda expire-holds` también vence las entradas cuyo rango ya pasó. Ver `docs/agenda/AGENDA-WAITLIST-01.md`.
- Migración aditiva `c31000000001`: tabla `agenda_waitlist_entries`.
- **Comisiones de profesionales de Agenda** (AGENDA-COMMISSIONS-01, backlog P1): reglas por profesional y/o servicio
  (porcentaje del precio o monto fijo; la más específica gana), comisión congelada por partida al completar la cita
  (base = precio fijado al reservar; en un `SAVEPOINT` que nunca impide completar), generación de faltantes por periodo
  y liquidaciones con anulación por motivo. Endpoints `/agenda/commission-rules`, `/agenda/commissions[/sync]` y
  `/agenda/commission-settlements[/{id}[/void]]` con `agenda.commissions.manage`, auditados. EasiAcc no mueve dinero.
  Ver `docs/agenda/AGENDA-COMMISSIONS-01.md`.
- Migración aditiva `c32000000001`: tablas `agenda_commission_rules`, `agenda_commissions` y
  `agenda_commission_settlements`.
- Migración aditiva `c29000000001`: tablas `agenda_notification_settings` y `agenda_notifications`; columnas
  `public_token_enc` y `whatsapp_opt_in_at` en `agenda_appointments`. Variables nuevas: `AGENDA_LINK_KEYS`,
  `AGENDA_WHATSAPP_BACKEND`, `AGENDA_WHATSAPP_TOKEN`, `AGENDA_WHATSAPP_PHONE_NUMBER_ID`, `AGENDA_WHATSAPP_API_VERSION`.
- Migración aditiva `c28000000001`: tablas `agenda_appointment_payments`, `agenda_payment_refunds` y
  `agenda_payment_links`; columnas `online_deposits` y `deposit_hold_minutes` en `agenda_booking_pages`.
- **Políticas de cancelación y aviso de privacidad del negocio** (AGENDA-PUBLIC-02, Sprint 9): en la página de
  reservas, aviso previo para cancelar o cambiar en línea (`cancel_notice_minutes`, por defecto la anticipación
  mínima), cambios de horario en línea por cita (`max_online_reschedules`, 0–5, por defecto 2), texto de la política y
  aviso de privacidad del negocio (`privacy_url` https o `privacy_text`). Publicar exige aviso (`409
  privacy_notice_required`) y una página sin aviso no responde en público. Reservar en línea exige `accept_terms: true`
  (`422 terms_not_accepted`); cada cita guarda la versión inmutable aceptada (`agenda_policy_versions`, huella SHA-256,
  reutilizada mientras no cambie) y `consent_at`, y se rige por ella aunque el negocio cambie la política. Límite de
  cambios en línea (`409 reschedule_limit_reached`; los del personal no cuentan); «Mi cita» informa
  `reschedules_left` y la política aceptada. Personal: `consent` en el detalle de la cita y
  `GET /agenda/policy-versions/{id}` (`agenda.read`). Auditoría sin textos ni datos personales.
  Ver `docs/agenda/AGENDA-PUBLIC-02.md`.
- Migración aditiva `c27000000001`: tabla `agenda_policy_versions`, columnas de políticas en `agenda_booking_pages` y
  `policy_version_id` (FK) y `consent_at` en `agenda_appointments`.
- Migración aditiva `c26000000001`: tabla `agenda_booking_pages` y columna `public_token_hash` (única) en
  `agenda_appointments`. Variables nuevas: `AGENDA_PUBLIC_BASE_URL`, `AGENDA_PUBLIC_MIN_FILL_SECONDS`.
- Migración aditiva `c24000000001`: tabla `agenda_calendar_blocks`.
- Migración aditiva `c23000000001`: columnas `notes` y `cancel_reason` en `agenda_appointments`, tablas
  `agenda_appointment_items` y `agenda_appointment_history`.
- Migración aditiva `c22000000001`: tablas `agenda_booking_settings`, `agenda_appointments` y
  `agenda_appointment_resources` (las citas solo se leen en S4).
- Migración aditiva `c21000000001`: tablas `agenda_service_categories`, `agenda_services`, `agenda_service_variants`,
  `agenda_service_branches`, `agenda_service_resources`, `agenda_professionals`, `agenda_professional_services`,
  `agenda_professional_branches`, `agenda_professional_schedules` y `agenda_professional_time_off`.
- Migración aditiva `c20000000001`: tablas `branches`, `branch_schedules`, `schedule_exceptions` y `agenda_resources`.
- Migración aditiva `c19000000001`: `product_code` en `billing_plans` y `tenant_subscriptions` (`events` por
  defecto), índice `(tenant_id, product_code, status)`, tabla `tenant_terminology` y bandera `suite.agenda`.

### Cambiado
- **Rendimiento de Agenda** (AGENDA-QA-01): `agenda_booking_service.prefetch` carga por lotes profesionales,
  clientes, sucursales y conceptos de las citas (antes una consulta por cita). Con ~24 mil citas en MySQL: lista de
  30 días de 962 ms / 1,513 consultas a 50 ms / 14; corte de caja de 31 días de 3,206 ms / 5,172 a 209 ms / 23;
  calendario de 78 a 50 consultas. Mismas respuestas (sin cambios de contrato).
- **Contrato de `POST /public/agenda/{slug}/bookings` (AGENDA-PUBLIC-02):** ahora exige `accept_terms: true`. El
  endpoint solo existe en `development` (sin release, bandera `suite.agenda` apagada) y su único consumidor es el
  frontend, actualizado en el mismo sprint. Las páginas publicadas sin aviso de privacidad dejan de responder hasta que
  el negocio capture uno.
- Las suscripciones se evalúan **por producto** (una vigente por empresa y producto); `events` por defecto mantiene
  el comportamiento anterior en derechos, uso, asignación manual, Mercado Pago, organizaciones y métricas SaaS.
  El autoservicio de pago solo vende Events (`product_not_purchasable`); `change_plan` rechaza cambiar de producto
  (`product_mismatch`). `GET /billing/plans` incluye `product_code` y lista solo planes de Events.

## [1.7.0] — 2026-12-03

Sprint S5 del roadmap competitivo (COMP-00). Migraciones aditivas `c16000000001`, `c17000000001` y `c18000000001`
(ver `docs/operations/MIGRATION-v1.7.0.md`). Compatible con el frontend v1.7.0. Los cobros en línea (PAY-01) quedan
**apagados** hasta la revisión legal.

### Agregado
- **Plantillas de contrato** (CTR-01, S5): cláusulas reutilizables por empresa con variables de una lista cerrada
  (empresa, cliente, evento, contrato, cotización y calendario de pagos) en `/contract-templates` (CRUD, vista previa
  con un contrato, una predeterminada, baja lógica; auditado). `POST /contracts` acepta `template_id` opcional
  (sin él se usa la predeterminada o, si no hay, los términos de la cotización como antes) y
  `PUT /contracts/{id}/terms` fija los términos desde una plantilla o texto libre solo en contratos en borrador sin
  invitaciones de firma. El texto se guarda renderizado en el contrato. Migración aditiva `c18000000001`.
- **Recordatorios internos de pago** (PAY-03, S5): comando de cron idempotente `flask payments reminders` que avisa en
  la campana a quien gestiona pagos (`contracts.update`) de los plazos por vencer (3 días o menos) y vencidos (al
  vencer y cada 7 días); se vuelve a avisar si el plazo se reprograma. Nunca contacta al cliente final. Línea nueva
  en `deploy/scripts/crontab.example` y documentación en `docs/payments/PAY-02-03-CALENDARIO-Y-RECORDATORIOS.md`.
- **Calendario de pagos por contrato** (PAY-02, S5): plazos acordados con el cliente (etiqueta, fecha límite, monto,
  notas) en `GET|PUT /contracts/{id}/payment-schedule`. El estado de cada plazo (pagado, vencido, por vencer en 7 días,
  próximo) se deriva de los pagos confirmados aplicados en orden de vencimiento, con «hoy» en la zona horaria de la
  empresa; la suma no puede exceder el total y se informa lo no calendarizado. Solo contratos en borrador o activos;
  auditado. `GET /payments/installments/upcoming?days=` lista los plazos próximos y vencidos de la empresa.
  Migración aditiva `c17000000001` (`contract_payment_installments`).
- **Cobro con la cuenta de Mercado Pago de cada empresa** (PAY-01, S5), **apagado por defecto** con la bandera de
  plataforma `payments.mercadopago_connect` hasta la revisión legal:
  - Conexión por OAuth (`/payments/mercadopago/connection`, `…/authorize`, `…/oauth/callback`): `state` de un solo
    uso y PKCE; tokens cifrados con Fernet (`PAYMENTS_TOKEN_KEYS`), nunca expuestos por la API; renovación
    automática; desconexión que borra credenciales y cancela enlaces abiertos. Auditado.
  - Enlaces de pago de contratos (`/contracts/{id}/payment-links`, cancelar y verificar): preferencia de Checkout
    Pro con el token de la empresa, **sin comisión de EasiAcc**, sin exceder el saldo.
  - Notificaciones (`/payments/mercadopago/webhook/{public_id}`): el pago se consulta en la API con el token de la
    empresa y se acepta solo si coincide la referencia; un pago aprobado se registra como pago de contrato
    confirmado (método `mercadopago`); si el monto no coincide o excede el saldo queda pendiente para revisión;
    reembolsos y contracargos lo marcan `refunded`. Idempotente.
- Migración aditiva `c16000000001`: tablas `tenant_payment_connections`, `payment_oauth_states`,
  `contract_payment_links`; `contract_payments.status` admite `refunded`; bandera sembrada apagada.
- Diseño en `docs/payments/PAY-01-MERCADOPAGO-CONNECT.md`; variables nuevas en `.env.example`.

### Cambiado
- `ContractItem` y `ContractStatusHistory` declaran su llave primaria con la variante de SQLite (sin cambios en
  MySQL), lo que permite probar la creación de contratos en las pruebas unitarias.
- Los recibos muestran el método «Mercado Pago (en línea)».
- `GET /capabilities` agrega `features.online_payments` (estado de la bandera, informativo) para que la interfaz
  muestre la opción solo cuando la plataforma la activó.
- `tests/test_roles_catalog.py`: la ruta pública `…/oauth/callback` se agrega a la lista de rutas públicas
  esperadas (retorno del navegador desde Mercado Pago, protegido por `state` de un solo uso).

## [1.6.4] — 2026-12-03

Mantenimiento del backend; compatible con el frontend v1.6.2. Sin cambios de API ni migraciones nuevas.

### Agregado
- **OpenAPI de S1–S4** (TECH-04): `openapi.json` documenta las 32 operaciones de kits y disponibilidad, listas de
  preparación, edición/versiones/plantillas de cotizaciones, enlace de cotización para el cliente (rutas públicas),
  pipeline de ventas y métricas SaaS, con permisos, esquema de seguridad, parámetros y códigos de respuesta.
- `tests/test_openapi_coverage.py`: toda ruta nueva de `/api/v1` debe estar en `openapi.json`; las 161 rutas
  heredadas sin documentar quedan en `tests/openapi_undocumented_baseline.txt`, que solo puede reducirse. También
  verifica que cada operación documentada exista, que los parámetros de ruta estén declarados y que la
  especificación sea OpenAPI 3.0 válida (`openapi-spec-validator`, agregado a `requirements-ci.txt`).

### Corregido
- `openapi.json` ya es una especificación válida: se declararon 20 parámetros de ruta faltantes (WEB-01 y
  anteriores) y `QuoteItemInput.quantity` usa `exclusiveMinimum` booleano como exige OpenAPI 3.0.

## [1.6.3] — 2026-12-03

Mantenimiento del backend; compatible con el frontend v1.6.2. Sin cambios de API ni migraciones nuevas.

### Cambiado
- **Modelos alineados con la base** (TECH-03): las restricciones únicas de `roles`, `memberships` e
  `inventory_incident_charges` usan los nombres que ya tienen en MySQL, y `inventory_reservations` declara sus llaves
  foráneas por empresa (`fk_reservation_event_tenant`, `fk_reservation_item_tenant`). Sin migración ni cambios en la
  base; `flask db check` queda limpio.
- La CI del backend ejecuta `flask db check` después de migrar, para detectar diferencias entre modelos y migraciones.

## [1.6.2] — 2026-12-03

Mantenimiento. El backend pasa de v1.6.0 a v1.6.2 para alinear la versión con el frontend (no hubo v1.6.1 del
backend). Sin cambios de API ni migraciones nuevas.

### Cambiado
- `docs/PROJECT_STATUS.md` actualizado al estado de v1.6 (evidencia, funcionalidades, riesgos y bloqueadores).
- Los modelos declaran los índices `ix_reservation_status_expires` e `ix_quote_items_tenant_bundle` que ya crean
  las migraciones c11 y c12 (sin cambios en la base; `flask db check` deja de reportarlos).

## [1.6.0] — 2026-12-02

Sprint S4 del roadmap competitivo (COMP-00). Migraciones aditivas `c14000000001` y `c15000000001`
(ver `docs/operations/MIGRATION-v1.6.0.md`). Sin cambios de precios de planes.

### Añadido
- **Cotización interactiva por enlace** (CUSTOMER-PORTAL-01): enlace para el cliente final (token solo en hash, en el
  `#fragmento`, con vencimiento y revocación) para ver la cotización, descargar el PDF, aceptarla o pedir cambios sin
  cuenta; aceptar usa el flujo normal (partidas pendientes, kits) y rechaza versiones desactualizadas; notificación a
  la empresa y oportunidad ligada a Ganado. Migración aditiva `c15000000001`.
- **Edición de cotizaciones con versiones** (SALES-ADV-02): `PUT /quotes/<id>` en borrador o enviada guarda antes la
  versión anterior (`GET /quotes/<id>/versions[/<n>]`); **duplicar** (`POST /quotes/<id>/duplicate`, opcionalmente a
  otro evento) y **plantillas** (`/quote-templates`, `POST /quotes/<id>/save-as-template`). Migración aditiva
  `c14000000001`. Las cotizaciones con partidas de la red no se editan (se duplican).

## [1.5.0] — 2026-12-02

Sprints S1–S3 del roadmap competitivo (COMP-00). Migraciones aditivas `c10000000001` → `c13000000001`
(aplicar con `flask db upgrade`; ver `docs/operations/MIGRATION-v1.5.0.md`). Sin cambios de precios de planes.



### Añadido
- **Métricas SaaS de EasiAcc** (PLATFORM-ADV-01): `GET /api/v1/platform/metrics?month=YYYY-MM` con MRR, ARR, ARPU,
  empresas que pagan, pruebas vigentes, MRR por plan, churn y conversión de pruebas del mes, LTV, CAC, cobrado neto,
  egresos por categoría, flujo neto registrado, margen y serie de cobrado neto de 12 meses. Solo con
  `platform.finance.read`. Sin datos suficientes el valor es `null`; nunca se estima.
  Definiciones en `docs/finance/PLATFORM-ADV-01-METRICAS-SAAS.md`. Sin migración.
- **Kits de inventario** (INV-ADV-01): kits con componentes que se reservan juntos en un evento en una sola
  transacción, sin sobreventa (prueba concurrente en MySQL); disponibilidad del kit según el componente más escaso,
  liberación parcial o total y bloqueo de cambios de componentes con reservas activas.
- **Tiempos de preparación y limpieza** por artículo (INV-ADV-02) que amplían el periodo ocupado entre eventos.
- **Apartados temporales**: `hold_minutes` opcional al reservar, confirmación (`/confirm`) y tarea
  `scripts.expire_inventory_holds`; un apartado vencido deja de bloquear de inmediato.
  Migración aditiva `c11000000001`. Detalle en `docs/architecture/INV-ADV-01-02-PAQUETES-Y-DISPONIBILIDAD.md`.
- **Pipeline de ventas** (SALES-ADV-01): `GET /sales/pipeline` por etapa con valor, probabilidad (capturada o de la
  etapa), valor ponderado, totales y tasa de cierre; alta manual de oportunidades (`POST /sales/opportunities`) y
  cambio de etapa, valor y probabilidad (`PATCH`). Reutiliza las solicitudes de WEB-01 (ADR-C10). Migración aditiva
  `c13000000001` (`origin`, `title`, `estimated_value`, `probability`; `privacy_accepted_at` admite NULL para las manuales).
- **Listas de preparación y de carga** (LOG-ADV-01): `GET /events/<id>/pick-list` (JSON) y `pick-list.pdf?kind=`
  `preparation|loading`, por categoría, con aporte de kits, preparado en logística, ya entregado, por cargar, apartados
  marcados y hora sugerida para empezar a preparar. Sin migración.
- **Rol de plataforma «Finanzas»** (FIN-02, decisión del dueño): consulta finanzas y métricas SaaS de EasiAcc en solo
  lectura; lo asigna únicamente el dueño. Soporte y Auditoría siguen reservados.
- Decisiones de lanzamiento documentadas: sin revocar periodo por reembolso/contracargo, archivado bloqueado con
  renovación automática, solo MXN/USD sin tipo de cambio y **CFDI como requisito de lanzamiento** (CFDI-01).
- **Kits en cotizaciones** (INV-ADV-03): partida `bundle_id` (precio y descripción del kit por omisión); al aceptar la
  cotización se reservan los componentes en el evento sin sobreventa, o la aceptación se rechaza con el detalle del
  faltante. Las partidas de inventario sueltas no cambian. Migración aditiva `c12000000001`.
- **EasiAcc Web** (WEB-01, migración `c10000000001`): página pública por empresa generada en el servidor
  (`/e/<slug>` y host dedicado `eventos.easiacc.com/<slug>`), plantilla configurable (marca, colores, tipografía,
  secciones), catálogo digital que reutiliza ofertas e inventario sin exponer costos ni existencias, paquetes, galería
  con imágenes optimizadas (WebP, sin metadatos, cuotas), preguntas frecuentes, botón de WhatsApp, SEO (canonical,
  Open Graph, Schema.org, sitemap y robots) y código QR.
- Solicitudes de cotización en línea con folio `SOL-WEB-AAAA-000001`, prospectos sin duplicados, protección contra
  spam (token firmado, campo trampa, límites por IP y por empresa, Turnstile opcional) y consentimiento del aviso de
  privacidad de la empresa. No reservan inventario ni crean eventos o contratos.
- Seguimiento comercial (estados, responsable, actividades, próximo contacto, motivo de pérdida), conversión a cliente
  y borrador para el formulario de cotización existente; análisis interno de disponibilidad.
- Notificaciones dentro de la aplicación y por correo con reintentos e idempotencia; comandos `flask website …` para cron.
- Indicadores de la página (visitas, solicitudes, cotizado, aceptado y cobrado) y panel de plataforma (suspender,
  reactivar, acceso especial auditado).
- Derecho de plan `website` solo en Empresarial (sin cambios de precios); permisos `website.manage` y `website.requests`.
- Dependencia `segno` (QR). Documentación en `docs/web/` y rutas en `openapi.json`.

## [1.4.0] — 2026-11-28

### Añadido
- **Finanzas de EasiAcc** (FIN-01): ingresos por suscripciones verificadas en Mercado Pago, reembolsos y contracargos
  como movimientos separados, egresos propios capturados, flujo neto registrado por moneda, filtros, paginación y CSV.
- **Finanzas de cada empresa**: pagos de clientes confirmados (con evento y contrato), suscripción a EasiAcc como egreso
  sin duplicados, egresos con evento opcional, correcciones con motivo e historial, anulación, saldo por cobrar separado.
- Permisos `finance.read`/`finance.manage` (owner y admin) y `platform.finance.read|manage`, `platform.orgs.archive|restore` (dueño).
- **Administración de empresas** (TEN-ADM): detalle con estado y suscripción, archivado (baja lógica) y restauración,
  motivo y actor del último cambio, filtro de archivadas, bloqueo de archivado con renovación automática.
- Migración aditiva `c09000000001`. Documentación en `docs/finance/`, `docs/operations/MIGRATION-v1.4.0.md`,
  `docs/qa/FIN-01-TEST-RESULTS.md` y `docs/project/LAUNCH-FINDINGS-v1.4.0.md`.

### Cambiado
- Desactivar (suspender) una empresa exige motivo. Repetir el mismo estado responde `200` con `changed: false`.
- Empresas archivadas responden `403 tenant_archived` y no aparecen al elegir empresa.
- El webhook de Mercado Pago registra la fecha del reembolso o contracargo.

## [1.3.0] — 2026-11-28 (publicada junto con 1.4.0)

### Añadido
- **Perfiles de negocio y arquitectura modular** (MOD-01, migración `c08000000001`): 18 giros comerciales
  con plantillas de módulos recomendados, registro de 16 módulos con dependencias y capacidades,
  configuración por organización, módulos por plan (opcional) y bandera `modules.enforcement`.
- `CapabilityService`: validación en servidor de cada escritura según el módulo
  (`module_disabled`, `plan_upgrade_required`, `module_dependency_required`, `module_unavailable`).
- Desactivación segura: nunca borra datos; se bloquea con operaciones en curso
  (`module_has_active_operations`) o módulos dependientes.
- API de onboarding (borrador, vista previa, completar idempotente) y administración de plataforma
  (giros, plantillas versionadas, interruptor global, módulos por plan, banderas, adopción).
- Filtro por giro en el catálogo de la red (`?business_type=`) y `supplier_business_types`.
- Auditoría de giros, módulos, plantillas, planes y banderas con `correlation_id`.
- Documentación: `docs/architecture/MOD-01-MODULAR-ARCHITECTURE.md`, `docs/api/MOD-01-API.md`,
  `docs/security/MODULE-AUTHORIZATION.md`, `docs/operations/{MIGRATION,ROLLBACK}-v1.3.0.md`, `docs/qa/`, `docs/product/`.

### Cambiado
- Las organizaciones existentes quedan con perfil de compatibilidad y todos sus módulos activos (sin cambios visibles).
- Las organizaciones nuevas inician con Contratos, Pagos y Catálogo hasta completar el asistente.
- Partidas de inventario, catálogo o red en cotizaciones requieren el módulo activo.

## [1.2.0] — 2026-11-27

### Seguridad
- Dependencias actualizadas por vulnerabilidades conocidas (`pip-audit`): Flask 3.1.3, Werkzeug 3.1.9,
  flask-cors 6.0.0, python-dotenv 1.2.2 y Pillow 13.0.0. `pip-audit` sin hallazgos.

### Añadido
- **Roles administrativos con alcance** (ROLES-01): dueño y administrador de plataforma, promotor y roles reservados
  (soporte, finanzas, auditoría); transferencia de propiedad sin quedar sin dueño; alta y suspensión de
  organizaciones; invitaciones a roles de plataforma; enlaces de referido y prospectos; accesos temporales de solo
  lectura concedidos por la organización; bitácora `audit_events`. Ver `docs/ROLES_Y_CATALOGO.md`.
- **Catálogo de productos y servicios** (CAT-01): categorías globales con subcategorías, proveedores por organización,
  ofertas con modalidad de precio y tipo de confirmación, partidas mixtas en cotizaciones con precio pendiente fuera
  del total, portal del proveedor y bloqueo de aceptación con pendientes.
- **Catálogo compartido entre organizaciones** (NET-01, migración `c07000000001`): ofertas compartidas por elección,
  catálogo de la red, partidas de otra organización con costo y precio de venta, solicitudes recibidas con datos del
  evento y del cliente, confirmación exclusiva de la organización proveedora y auditoría.

- Migraciones aditivas `c06000000001` y `c07000000001`; script `scripts.grant_platform_owner` para designar al primer
  dueño de plataforma.

### Cambiado
- Las organizaciones suspendidas responden `403 tenant_suspended`.
- El panel global usa permisos de plataforma; `BILLING_OPERATOR_USER_IDS` se mantiene por compatibilidad.
- `/auth/me` incluye `platform` y el estado de cada empresa; `/auth/permissions` incluye `provider_id`.

## [1.1.2] — 2026-11-25

Sin cambios en el backend; se publica con el mismo número que el frontend (el despliegue usa un único `RELEASE_TAG`).

## [1.1.1] — 2026-11-25

### Documentación
- `docs/PUESTA_EN_MARCHA.md`: pasos para correo transaccional, webhook de Mercado Pago, revisión legal, backups,
  restauración y monitoreo externo.
- `deploy/LINODE.md` y ejemplos de configuración actualizados a `easiacc.com`, staging y `v1.1.0`.

## [1.1.0] — 2026-11-24 — EasiAcc Events 1.0

### Añadido
- **Identidad EasiAcc Events** (BRAND-01, #45 / frontend#21): logos, favicon, manifiesto web, manual de marca
  y configuración centralizada (`app/branding.py`, `src/app/core/brand.ts`). Los documentos y correos al cliente
  final conservan la identidad de cada empresa, con «Generado/Enviado con EasiAcc».
- **Landing comercial** en `easiacc.com` (WEB-01, #46 / frontend#23): precios leídos de MySQL vía
  `GET /api/v1/public/plans`, capturas reales, preguntas frecuentes y páginas legales (pendientes de texto final).
- **Miembros, sesión y contraseña** (AUTH-02, #43 / frontend#20): invitaciones por correo con roles
  (Administrador, Operativo, Solo lectura), cambio de rol y desactivación; sesión persistente con renovación y
  máximo de 12 h; recuperación de contraseña de un solo uso; cambiar contraseña revoca las sesiones.
- **Plan Gratuito** y cancelación al fin del periodo pagado.
- **Panel global**: precios versionados con auditoría, suscripciones, pagos e incidencias de conciliación.
- **Despliegue opción A en Linode** (DEPLOY-02, #44): guía, TLS verificado hacia MySQL administrado,
  Caddy con HTTPS automático para `app.easiacc.com`, `easiacc.com` y redirección de `www`.
- **Resumen de inventario** recuperado (INV-DASH-01, frontend#22).
- Nombres de empresa y rol en `/auth/me` y correos/roles en `/memberships` (UI-STD-02, #42).

### Cambiado
- Pantallas base estandarizadas con Tailwind/Flowbite (frontend#19); idioma **es-MX** y moneda MXN por defecto.
- Concepto de la suscripción en Mercado Pago: «EasiAcc Events - {plan}» (solo suscripciones nuevas).

### Corregido
- Mercado Pago: el plan anual usaba `frequency_type: years` (rechazado por la API); ahora 12 meses.
- Mercado Pago: checkouts abandonados bloqueaban nuevos intentos; ahora caducan a los 30 min.
- Descubrimiento de facturas: Mercado Pago rechazaba `limit=20`; ahora usa el tamaño de página del proveedor.
- Errores del proveedor diferenciados en la UI (rechazado, mal configurado, sin respuesta) y registrados sin
  datos sensibles.
- Dashboard: no mostraba los próximos eventos (fechas sin zona horaria → 400).
- Límites contables (usuarios, clientes, eventos) de 1 se mostraban como «Incluido».
- Se dejó de versionar `app/dotenv.env` (contenía la URL local de MySQL con contraseña).

### Seguridad
- Python 3.13: contexto TLS hacia MySQL que verifica el CA del proveedor; producción exige TLS a la base.
- Backups con `VERIFY_CA` y eliminación de respaldos incompletos.

## [1.0.0] — 2026-11-23

Primera versión estabilizada (backend `9076512`, frontend `28f5f0f`): auditoría y endurecimiento de billing y
Mercado Pago (verificación del cobro aprobado, cancelación confirmada por el proveedor, idempotencia), permiso
`billing.manage`, validación de configuración de producción, cabeceras de seguridad, límite de intentos,
imágenes de producción (gunicorn, nginx), build de producción del frontend reparado e interfaz de suscripciones.
