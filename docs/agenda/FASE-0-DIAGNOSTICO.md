# EasiAcc Agenda — Fase 0: diagnóstico, arquitectura y plan

**Fecha:** 2026-12-04 · **Estado:** aprobado por el dueño el 2026-12-04 (D-01 a D-08 y D-13); D-09 a D-12 pendientes.

> Convención: **Verificado** = lo ejecuté o lo leí en el código en esta sesión. **Declarado** = lo dice la
> documentación y no lo comprobé. **Propuesto** = no existe aún.

---

## 1. Diagnóstico técnico

### 1.1 Repositorios analizados

| Repositorio | Rama / commit | Tamaño | Pruebas ejecutadas hoy (MySQL 8.0.46 local) |
|---|---|---|---|
| `events-saas-backend` (EasiAcc Events v1.7.0) | `master` 07cd79d | ~30.8 k líneas Python en `app/`, ~100 tablas, 45 migraciones | **512 passed** (suite completa + API de pruebas en :5001) ✅ Verificado |
| `event-saas-frontend` (Angular 20.3) | `master` 58448b2 | 221 archivos en `src/app` | **65/65** `node --test` ✅ Verificado |
| `agenda-saas` (privado, «Agenda SaaS») | `development` e469010 = **solo Fases 1–2** | — | — |
| `agenda-saas` rama `feature/fase-10-produccion` | fe2c4f8 | +22.8 k líneas / 186 archivos sobre `development`; 13.2 k líneas Python | **211 passed** backend · **28/28** Karma ✅ Verificado. E2E no ejecutado. |

### 1.2 Hallazgo principal: ya existe una aplicación de agenda, pero aislada del ecosistema

`agenda-saas` es una aplicación **independiente** (identidad, empresas, roles, planes, suscripciones y cobros propios)
con un stack distinto al de Events:

| Aspecto | EasiAcc Events | agenda-saas | Consecuencia |
|---|---|---|---|
| Llaves primarias | `BIGINT` autoincremental | `CHAR(36)` UUID | Los modelos no se pueden «conectar» tal cual |
| Sesión | Token firmado `itsdangerous` ligado a la contraseña (no JWT, aunque `Flask-JWT-Extended` está en `requirements.txt`) | JWT + refresh rotativo + MFA TOTP + tabla de sesiones | Dos sistemas de login → no hay cambio de app sin re-login |
| Tareas en segundo plano | Cron (`flask … reminders`) + tablas de trabajo (ADR-C03) | Celery + Redis (worker y beat) | Agenda añade 2 servicios y un broker |
| Validación | Manual en servicios | Pydantic 2 | Estilos distintos |
| Planes y cobros | `billing_plans`, `billing_plan_entitlements`, `tenant_subscriptions`, Mercado Pago | Tablas propias `subscription_plans`, `subscriptions`, `coupons`, `subscription_invoices` | Facturación duplicada |
| Marca | EasiAcc | «Agenda SaaS» | Requiere rebranding |

**Estado de Git de agenda-saas (Verificado):** las Fases 3–10 nunca llegaron a `development`. Los PR #2–#10 se
fusionaron en cadena *entre ramas feature* (10→9→8…→2) y sólo el #11 (Fase 2) entró a `development`. El README de
`development` dice «Fases 1 y 2 de 10»; el de `fase-10` dice «10/10 implementadas y probadas localmente».

### 1.3 Calidad observada

- **Events:** sólido y disciplinado — autorización centralizada (`app/security.py`: `tenant_permission`,
  `platform_permission`), módulos y entitlements (MOD-01), auditoría con `correlation_id`, idempotencia
  (`api_idempotency_keys`), OpenAPI con prueba de cobertura, migraciones aditivas probadas up/down/up, pruebas de
  aislamiento multiempresa y de concurrencia.
- **agenda-saas (fase-10):** motor de disponibilidad bien diseñado (`services/availability.py`, 326 líneas) y reserva
  transaccional (`services/booking.py`): `SELECT … FOR UPDATE` del profesional, en orden de id para evitar
  interbloqueos, y recálculo de disponibilidad ya con el bloqueo; holds con expiración; `Idempotency-Key`; firma
  `x-signature` de Mercado Pago; prueba de concurrencia; montos en `Numeric(12,2)`.

### 1.4 Deuda técnica y brechas

| # | Brecha | Dónde | Severidad |
|---|---|---|---|
| D1 | Sin **recursos** (cabinas, sillas, salas) en el motor; sólo se bloquea al profesional | agenda-saas | Alta (requisito §10, §13) |
| D2 | Estados `pending_payment` y `expired` no existen (hay holds aparte) | agenda-saas | Media |
| D3 | Sin lista de espera, citas recurrentes, ICS, evaluaciones, fidelización, paquetes prepagados, inventario | agenda-saas | P1/P2 |
| D4 | **CFDI no implementado** en ningún repo (CFDI-01 es requisito de lanzamiento de Events) | ambos | Bloqueante de producción |
| D5 | Cobros de empresas a sus clientes (PAY-01) existen pero la bandera está **apagada** hasta revisión legal | Events | Bloquea anticipos en línea |
| D6 | Sesión sin revocación por dispositivo ni MFA | Events | Media (recepciones con equipos compartidos) |
| D7 | `billing_plans` no distingue **producto** (Events/Agenda): un plan = toda la cuenta | Events | Alta para la suite |
| D8 | Events no tiene **sucursales** (sí zona horaria por empresa, `America/Mazatlan` por defecto) | Events | Alta para Agenda |
| D9 | Producción aún no existe (demo en la PC del dueño vía Cloudflare Tunnel) | Infra | Bloqueante de producción |
| D10 | Pruebas locales en MySQL 8.0; agenda-saas documenta 8.4 | Ambos | Baja (confirmar versión de producción) |

---

## 2. Inventario de funcionalidades existentes

### EasiAcc Events (Verificado en código; funcionalidad completa declarada en CLAUDE.md v1.7.0)
Identidad y membresías · roles por empresa + roles de plataforma (`platform_owner/admin/promoter/finance`) · invitaciones ·
módulos por giro (18 giros, MOD-01, incluye `SPACE_BOOKING` «próximamente») · planes, precios versionados,
entitlements y suscripciones con Mercado Pago + webhook + conciliación · clientes (`clients`) · eventos y calendario ·
cotizaciones (versiones, plantillas, PDF, enlace interactivo) · contratos con firma OTP y plantillas · pagos, plazos,
recibos y recordatorios internos · cobros en línea por empresa vía OAuth de Mercado Pago (apagado) · inventario
completo (reservas, movimientos, incidencias, cargos, reposición, paquetes, alertas) · logística y listas de
preparación · catálogo y red entre organizaciones · finanzas (empresa y plataforma) · métricas SaaS · EasiAcc Web
(páginas públicas Jinja, leads, QR con `segno`, Turnstile) · auditoría · estado de empresas (activa/suspendida/archivada) ·
notificaciones internas (`tenant_notifications`, `notification_deliveries`).

### agenda-saas `fase-10` (Verificado: 211 pruebas en verde; alcance por código y CHANGELOG)
Registro de negocio con prueba de 14 días · login, MFA, refresh, sesiones · sucursales con horario y zona horaria ·
profesionales, servicios, categorías, paquetes de catálogo · horarios y excepciones (festivos, vacaciones, ausencias,
bloqueos) · **motor de disponibilidad** · **reservas transaccionales con holds** · máquina de estados (7 estados) ·
portal público por slug con enlace firmado para consultar/cancelar/reagendar · pagos manuales y Mercado Pago
(adaptador `fake`, webhook firmado, reembolsos) · notificaciones correo y WhatsApp Cloud API con plantillas ·
CRM (etiquetas, segmentos) · finanzas, gastos, comisiones y liquidaciones · dashboard (38 consultas) · cupones y
facturación de plataforma · retención/anonimización · rotación de llave de cifrado · subida de imágenes · Prometheus,
Sentry opcional, scripts de despliegue con rollback.

---

## 3. Matriz de reutilización

| Necesidad de Agenda | Fuente | Decisión propuesta |
|---|---|---|
| Usuarios, login, empresas, membresías | Events `identity`, `tenant`, `security.py` | **Reutilizar tal cual** (habilita cambio de app sin re-login) |
| Roles y permisos | Events (roles por empresa) | Reutilizar; sembrar permisos `agenda.*` y roles de Agenda (recepcionista, profesional, cajero…) |
| Módulos / feature flags | Events MOD-01 + `feature_flags` | Reutilizar; registrar módulos `AGENDA_*` |
| Planes y entitlements | Events `billing_*` | **Extender** con dimensión producto (D7) |
| Suscripción con Mercado Pago | Events BILL-03 | Reutilizar |
| Cobros de la empresa a su cliente | Events PAY-01 (`online_payment_service`) | Reutilizar para anticipos (requiere encender bandera tras revisión legal) |
| Auditoría, idempotencia, correlation id | Events | Reutilizar |
| Clientes | Events `clients` | Reutilizar + tabla de extensión `agenda_client_profiles` (preferencias, favorito, inasistencias, consentimientos) |
| Finanzas | Events FIN-01 (deriva movimientos de su fuente) | Reutilizar: añadir pagos de citas como fuente |
| Notificaciones / tareas | Events cron + `notification_deliveries` | Reutilizar patrón; portar plantillas y adaptador WhatsApp de agenda-saas |
| Inventario y consumibles | Events INVENTORY | Reutilizar (Fase 6) |
| Landing premium | Events WEB-01 (Jinja, SEO, QR) | Reutilizar plantillas (Fase 6) |
| Motor de disponibilidad y reservas | agenda-saas | **Portar** (UUID→BIGINT, Pydantic→validación del estilo Events) y **extender** con recursos |
| Portal público de reservas (Angular) | agenda-saas | Portar componentes, rebrand EasiAcc |
| Calendario visual, dashboard | agenda-saas | Portar |
| Comisiones | agenda-saas | Portar (Fase 6) |
| MFA, refresh rotativo, sesiones | agenda-saas | Candidato a mejorar el Core más adelante (decisión D-07) |
| Celery/Redis | agenda-saas | **No** adoptar ahora (ADR-C03) |

Estimo que portar ahorra **~35–40 %** del esfuerzo frente a escribir el motor y el portal desde cero, y conserva 211
pruebas como especificación ejecutable.

---

## 4. Arquitectura propuesta para EasiAcc Suite

**Monolito modular sobre el backend existente de Events**, coherente con `docs/ROADMAP_V2.md` y los ADR-C01…C10 ya
propuestos en `docs/competitive/ARCHITECTURE_DECISIONS.md`. Sin microservicios.

```mermaid
flowchart TB
  subgraph SPA["Angular (event-saas-frontend)"]
    SW[Selector de apps /suite]
    EV[/events, /clients, … rutas actuales/]
    AG[/agenda/** lazy/]
    PUB[Portal público de reservas]
  end
  subgraph API["Flask /api/v1 (events-saas-backend)"]
    CORE[Core: identidad, empresas, roles, módulos,<br/>planes por producto, pagos, auditoría, notificaciones]
    EVM[Dominio Events]
    AGM[Dominio Agenda /api/v1/agenda]
    PUBAPI[/api/v1/public/agenda/]
  end
  DB[(MySQL 8 — un esquema, tablas agenda_*)]
  CRON[Cron + tablas de trabajo<br/>SKIP LOCKED]
  SW --> CORE; EV --> EVM; AG --> AGM; PUB --> PUBAPI
  CORE --> DB; EVM --> DB; AGM --> DB; CRON --> DB
  AGM -. usa .-> CORE
  EVM -. usa .-> CORE
```

Principios:
1. **Sin refactor masivo:** el Core sigue donde está (`app/security.py`, `app/models/identity.py`, `billing`, `modules_registry`).
   Sólo lo nuevo de la suite va en `app/suite/`. La extracción física del Core se pospone hasta que exista una 3.ª app.
2. **Catálogo de apps** como registro en código (igual que `modules_registry.py`): `events` (disponible), `agenda`
   (disponible al lanzarse), demás «próximamente» y **no contratables**.
3. **Planes por producto:** columna `product_code` en `billing_plans` (default `events`, migración aditiva) y una
   suscripción vigente por `(tenant, product)`. Paquetes de suite como planes con varios productos (fase posterior).
4. **Entitlements** en backend: `feature_code` con prefijo `agenda.` (p. ej. `agenda.max_professionals`,
   `agenda.commissions`), validados en `tenant_permission` + `capability_service`.
5. **Una sola SPA**: mismo origen y mismo token ⇒ cambio Events↔Agenda sin login. Selector en el encabezado.
6. **Portal público:** `agenda.easiacc.com/<slug>` servido por la misma SPA (Caddy enruta por host); landing premium por WEB-01.

## 5. Arquitectura específica de EasiAcc Agenda

```
app/agenda/
  models/      branches*, resources, services, professionals, schedules, appointments, holds, payments…
  services/    availability.py (motor), booking.py (transaccional), state_machine.py, policies.py, notifications.py
  api/         blueprint /api/v1/agenda/* (panel) y /api/v1/public/agenda/* (portal)
  cli.py       flask agenda expire-holds | reminders | no-show-sweep  (cron cada minuto)
```
\* *Sucursales*: propongo crearlas como entidad **Core** (`branches`) porque POS y Vet también las necesitarán (decisión D-04).

**Motor de reservas (invariantes):**
- Disponibilidad = horario sucursal ∩ horario profesional − excepciones − citas − holds activos, con duración +
  preparación + limpieza, anticipación mínima y horizonte máximo; reglas en la zona IANA de la sucursal; persistencia en UTC.
- Confirmación: en una transacción `READ COMMITTED`, bloquear `FOR UPDATE` filas de **profesional(es) y recursos en
  orden de id**, recalcular, insertar cita + ocupación de recursos, o devolver `409 slot_unavailable`.
- Hold de pago (`pending_payment`) con `expires_at`; expiración por cron y además ignorado en consultas si ya venció.
- Estados: `pending_confirmation, pending_payment, confirmed, checked_in, in_progress, completed, canceled, no_show, expired`;
  transiciones en tabla única, historial con usuario, motivo, estado anterior y fecha.
- Precio, impuestos y anticipo **congelados** en `agenda_appointment_items` al reservar.
- Pagos confirmados sólo por webhook/consulta a la API del proveedor con el token de la empresa (PAY-01).

## 6. Modelo de datos preliminar

Todas con `tenant_id BIGINT NOT NULL` + FK compuestas `(tenant_id, id)` donde aplique, `created_at/updated_at/created_by`,
`DECIMAL(12,2)` para dinero, `DATETIME` en UTC.

| Tabla | Propósito | Claves e índices relevantes |
|---|---|---|
| `branches` (Core) | Sucursal: dirección, teléfono, zona IANA, geo, políticas | UQ `(tenant_id, slug)` |
| `branch_schedules`, `schedule_exceptions` | Horario semanal y festivos/ausencias/bloqueos (sucursal o profesional) | IX `(tenant_id, branch_id, weekday)` |
| `agenda_resources`, `agenda_resource_types` | Cabinas, sillas, salas con capacidad | UQ `(tenant_id, branch_id, name)` |
| `agenda_service_categories`, `agenda_services`, `agenda_service_variants` | Duración, precio, impuestos, anticipo fijo/%, buffers, capacidad, visibilidad | IX `(tenant_id, status)` |
| `agenda_service_branches`, `agenda_service_resources` | Disponibilidad por sucursal (precio especial) y recursos requeridos | PK compuesta |
| `agenda_professionals` (+ `user_id` opcional) | Ficha, color, estado | UQ `(tenant_id, user_id)` |
| `agenda_professional_services`, `agenda_professional_branches`, `agenda_professional_schedules` | Autorizaciones, precio especial, horarios | PK compuesta |
| `agenda_appointments` | Cita: cliente, sucursal, profesional, `start_at/end_at`, `occupied_from/until`, estado, origen, totales | IX `(professional_id, occupied_from, occupied_until)`, `(tenant_id, start_at)`, `(branch_id, start_at)` |
| `agenda_appointment_items` | Servicios con precio histórico | FK cita |
| `agenda_appointment_resources` | Ocupación de recursos | IX `(resource_id, occupied_from, occupied_until)` |
| `agenda_appointment_status_history` | Auditoría de estados | IX `(appointment_id, created_at)` |
| `agenda_appointment_holds` | Reserva temporal | IX `(professional_id, expires_at)` |
| `agenda_appointment_payments` | Vínculo cita ↔ pago (PAY-01 / manual) | UQ `(provider, provider_payment_id)` |
| `agenda_cancellation_policies` | Ventanas, reembolsos, tolerancia, restricciones por inasistencia | — |
| `agenda_client_profiles` | Extensión de `clients`: favorito, inasistencias, consentimientos | UQ `(tenant_id, client_id)` |
| `agenda_booking_pages` | Slug público, textos, políticas, redes | UQ `slug` global |
| `agenda_waitlist` (P1) | Lista de espera con oferta exclusiva y expiración | — |
| `agenda_commissions`, `agenda_commission_settlements` (P1) | Comisiones y liquidaciones sin duplicados | UQ `(appointment_item_id)` |
| `agenda_customer_packages`, `agenda_package_redemptions`, `agenda_loyalty_*`, `agenda_reviews`, `agenda_calendar_integrations` (P2) | Fases posteriores | — |
| Reutilizadas | `clients`, `tenants`, `users`, `memberships`, `roles`, `billing_*`, `tenant_payment_connections`, `notification_deliveries`, `audit_events`, `api_idempotency_keys`, `feature_flags` | Migraciones aditivas únicamente |

Retención: cancelaciones e historial conservados; anonimización de clientes inactivos portada de agenda-saas (opt-in por empresa).

## 7. Estrategia de integración con Events

1. Rama `feature/AGENDA-CORE-01` desde `development` en ambos repos (convención del CLAUDE.md: `feature/<ID>-<descripcion>`).
2. **Sólo migraciones aditivas** (default `events` en `product_code`; tablas nuevas `agenda_*`). Probar up→down→up.
3. Blueprints nuevos; ningún endpoint existente cambia de contrato. OpenAPI actualizado (TECH-04).
4. **La suite de 512 pruebas de Events y las 65 del frontend son puerta obligatoria** en cada PR de Agenda.
5. Organizaciones existentes: Agenda queda **sin contratar**; no cambia su acceso ni su plan.
6. agenda-saas queda como **repositorio donante de solo lectura** (no se borra); se portan archivos con referencia al commit origen.

## 8. Riesgos

| Riesgo | Prob. | Impacto | Mitigación |
|---|---|---|---|
| Regresión en Events por cambios de Core (planes por producto) | Media | Alto | Migración aditiva, pruebas de billing existentes + nuevas, bandera de emergencia |
| Error en la portación (UUID→BIGINT, Celery→cron) | Media | Medio | Portar también las 211 pruebas como especificación |
| Doble reserva con recursos compartidos | Baja | Alto | Bloqueo ordenado profesional+recursos; prueba de N hilos ⇒ 1 éxito |
| CFDI sin PAC elegido | Alta | Bloqueante | Decidir PAC en S1; adaptador + sandbox |
| Revisión legal de PAY-01 retrasa anticipos | Media | Alto | Lanzar con pago en sucursal/manual; anticipo en línea tras aprobación |
| Costos y aprobación de plantillas WhatsApp (Meta) | Media | Medio | Correo primero; WhatsApp como complemento con tope por empresa |
| Producción inexistente (demo en PC) | Alta | Bloqueante | Ejecutar DEPLOY-02 (Linode) antes de la beta |
| Capacidad de 30 h/semana, una persona | Alta | Alto | Priorización P0 estricta; P2/P3 nunca bloquean |
| Precios inconsistentes (Events 299/699/1,499 vs. Agenda 199/349/599) | — | Comercial | Decisión del dueño (D-09) |
| Sesiones sin revocación en equipos compartidos | Media | Medio | Cierre de sesión por inactividad en recepción; MFA/sesiones en P1 |

## 9. Roadmap por sprints (2 semanas ≈ 60 h)

| Sprint | Fase | Entregable | Rama | Horas |
|---|---|---|---|---|
| S0 | 0 | Este diagnóstico, ADRs, esqueleto de `docs/` | `docs/AGENDA-FASE0` | 20 |
| S1 | 1 | Catálogo de apps, selector, planes por producto, módulos y permisos `agenda.*`, terminología configurable | `feature/AGENDA-CORE-01` | 60 |
| S2 | 1 | Sucursales (Core), horarios, excepciones, recursos | `feature/AGENDA-CORE-02` | 60 |
| S3 | 1 | Servicios (variantes, buffers, anticipo) y profesionales | `feature/AGENDA-CATALOG-01` | 60 |
| S4 | 2 | Motor de disponibilidad con recursos + pruebas de zona horaria | `feature/AGENDA-BOOKING-01` | 60 |
| S5 | 2 | Reserva transaccional, holds, máquina de estados, historial, concurrencia | `feature/AGENDA-BOOKING-02` | 60 |
| S6 | 2 | Calendario (día/semana/mes/profesional/recurso), arrastrar y soltar, bloqueos, walk-ins | `feature/AGENDA-CALENDAR-01` | 60 |
| S7 | 2 | Lista de citas, búsqueda, citas recurrentes, CRM (perfil de cliente), ICS | `feature/AGENDA-CALENDAR-02` | 60 |
| S8 | 3 | Portal público, enlaces firmados, QR, Turnstile | `feature/AGENDA-PUBLIC-01` | 60 |
| S9 | 3 | Políticas de cancelación, aviso de privacidad, pulido móvil | `feature/AGENDA-PUBLIC-02` | 40 |
| S10 | 4 | Anticipos (PAY-01), pagos manuales, reembolsos, conciliación | `feature/AGENDA-PAYMENTS-01` | 60 |
| S11 | 4 | Notificaciones correo + recordatorios; adaptador WhatsApp (sandbox) | `feature/AGENDA-NOTIF-01` | 60 |
| S12 | 4 | Dashboard, reportes básicos, integración con Finanzas | `feature/AGENDA-DASH-01` | 60 |
| S13 | 4 | Planes y límites de Agenda, administración de plataforma, **CFDI-01** (compartido con Events) | `feature/AGENDA-BILLING-01` | 60 (+ CFDI según PAC) |
| S14 | 5 | Seguridad, rendimiento, E2E, regresión de Events, documentación, staging | `feature/AGENDA-QA-01` | 60 |
| S15 | 5 | Beta con 5–10 negocios y correcciones | — | 60 |

## 10. Estimación de horas

| Bloque | Horas |
|---|---|
| P0 hasta lanzamiento (S0–S15) | ~880 h |
| Contingencia 15 % | ~130 h |
| **Total a lanzamiento comercial** | **~1,000 h ≈ 33 semanas a 30 h/semana (≈ 7.5 meses)** |
| Fase 6 (P1/P2): comisiones 40, inventario de consumibles 60, lista de espera 40, evaluaciones 40, fidelización y paquetes 80, marketing 80, landing premium 40, sincronización Google/Outlook 60, IA 80+ | ~520 h |

Rango de incertidumbre: ±20 %. CFDI depende del PAC elegido y puede añadir 40–80 h.

## 11. Costos operativos (estimaciones, a verificar con cotización vigente)

Base: supuestos de `docs/competitive/UNIT_ECONOMICS.md` (servidor 4 GB ≈ 24 USD, +1 nodo cada ~400 empresas, tipo de
cambio 18). Agenda **comparte** el despliegue de Events, así que su costo fijo incremental es casi nulo; lo que crece es
lo variable por cita.

| Empresas activas | Infraestructura compartida (MXN/mes, estimado) | Variable propio de Agenda | Quién paga |
|---|---|---|---|
| 10 | ≈ 900 | Correo dentro de la capa gratuita | EasiAcc |
| 100 | ≈ 1,600 | Correo: ~100 × 300 citas × 3 mensajes ≈ 90 k/mes → plan de pago de Brevo (verificar precio) | EasiAcc |
| 500 | ≈ 3,800 | ≈ 450 k correos/mes; almacenamiento de fotos (Object Storage) | EasiAcc |
| 1,000 | ≈ 6,500 | ≈ 900 k correos/mes; segundo nodo; respaldo externo | EasiAcc |
| Todas | — | WhatsApp por conversación (Meta), comisiones de Mercado Pago, timbres CFDI | **La empresa** (complemento / su propia cuenta) |

Los volúmenes de citas por empresa (300/mes) son una **hipótesis** que la beta debe medir. Costos fijos: dominio,
servidor, respaldos. Variables: correo, WhatsApp, almacenamiento, timbres, IA.

## 12. Backlog priorizado

- **P0 (lanzamiento):** selector de apps · planes por producto y entitlements · sucursales · recursos · servicios ·
  profesionales y horarios · motor de disponibilidad · reservas sin duplicados · máquina de estados e historial ·
  calendario día/semana/profesional · portal público móvil con enlaces seguros y QR · políticas de cancelación ·
  pago en sucursal y manual · anticipo en línea (sujeto a legal) · correo de confirmación y recordatorios ·
  dashboard y reportes básicos · CFDI de la suscripción EasiAcc · aislamiento multiempresa · respaldos probados.
- **P1:** WhatsApp · citas recurrentes · lista de espera · comisiones · ICS · exportación CSV/Excel · MFA y sesiones ·
  PWA · reportes avanzados.
- **P2:** inventario de consumibles · paquetes prepagados · fidelización · evaluaciones · marketing · landing premium ·
  sincronización con Google/Outlook · CFDI de la empresa a su cliente.
- **P3:** IA (asistente, predicción de demanda), dominios personalizados, apps nativas.

## 13. Dependencias externas

Mercado Pago (credenciales sandbox/producción y revisión legal de PAY-01) · PAC para CFDI 4.0 · Meta WhatsApp Business
(verificación del negocio y plantillas) · Brevo (plan según volumen) · Linode + DNS en Cloudflare (`agenda.easiacc.com`) ·
revisión jurídica (aviso de privacidad, términos, políticas) · Google/Microsoft OAuth (P2).

## 14. Decisiones que requieren su aprobación

| ID | Decisión | Mi recomendación |
|---|---|---|
| D-01 | Construir Agenda **dentro** de `events-saas-backend` / `event-saas-frontend` (monolito modular) en lugar de mantener agenda-saas aparte | **Sí** — única forma de compartir login, empresas y cobros sin duplicar |
| D-02 | Portar código y pruebas de agenda-saas `fase-10` y dejar ese repo como donante de solo lectura | Sí |
| D-03 | Añadir `product_code` a `billing_plans` y permitir una suscripción vigente por producto | Sí (cambio en billing de Events, aditivo) |
| D-04 | `branches` como entidad Core | Sí |
| D-05 | Reutilizar `clients` con tabla de extensión de Agenda | Sí |
| D-06 | Cron + tablas de trabajo; sin Celery | Sí (ADR-C03) |
| D-07 | Mantener el login actual; MFA y sesiones revocables como P1 del Core | Sí |
| D-08 | Una sola SPA con selector; portal público en `agenda.easiacc.com/<slug>` | Sí |
| D-09 | Precios de Agenda (199/349/599 MXN) y su relación con los de Events; paquetes de suite | Decisión comercial suya |
| D-10 | Lanzar con anticipo en línea apagado si la revisión legal de PAY-01 no concluye | Sí |
| D-11 | Elegir PAC para CFDI-01 | Decisión suya |
| D-12 | Confirmar 30 h/semana y fecha objetivo de beta | Decisión suya |
| D-13 | Autorizar commits, push y PR en las ramas `feature/AGENDA-*` (el CLAUDE.md exige autorización explícita por hito) | Necesaria para iniciar S1 |

## 15. Criterios de aceptación

**Por sprint (definición de terminado):** pruebas nuevas en verde + 512 de Events y 65 del frontend sin regresión ·
migración probada up→down→up · OpenAPI y CHANGELOG actualizados · auditoría de acciones administrativas · prueba de
aislamiento entre empresas por endpoint nuevo · `pip-audit` y `npm audit` sin hallazgos críticos · PR con CI en verde.

**De lanzamiento:** los 22 criterios de la §44 del prompt maestro, más los 16 casos críticos de la §40, cada uno con
prueba automatizada y evidencia. No se declarará listo para producción con criterios pendientes.

---

### Siguiente paso
Al aprobar D-01…D-08 y D-13, inicio **S1 (`feature/AGENDA-CORE-01`)** en ambos repos desde `development`, con
el ADR-001 (arquitectura de la suite) y el ADR-002 (planes por producto) como primeros documentos en `docs/adr/`.
