# CLAUDE.md — EasiAcc Events (backend)

Contexto del proyecto para asistentes de código. Léelo completo antes de cambiar algo.

## Producto
**EasiAcc Events** (siempre «EasiAcc», nunca «EasyAcc») es un SaaS multi-tenant para empresas del
sector de eventos en México: clientes, eventos, calendario, cotizaciones (PDF), contratos con firma
electrónica (OTP), pagos y recibos, inventario (reservas, movimientos, incidencias, cargos, reposición,
alertas de capacidad), logística, catálogo de servicios, proveedores, red entre organizaciones,
suscripciones con Mercado Pago, roles de plataforma, módulos por giro comercial, finanzas (EasiAcc y empresa)
y administración del ciclo de vida de empresas (activar, desactivar, archivar).

Repositorios (mismo dueño, `JesusPayan`):
- **Backend** (este): `events-saas-backend` — Flask + MySQL.
- **Frontend**: `event-saas-frontend` — Angular 20 (ver su `CLAUDE.md`).

Versión actual: **v1.8.0** (EasiAcc Suite y EasiAcc Agenda, apagada con `suite.agenda`; antes, v1.7.0 = S1–S5 del
roadmap competitivo: WEB-01, métricas SaaS, kits, tiempos y apartados, listas de preparación, pipeline de ventas, rol
«Finanzas», edición de cotizaciones con versiones y plantillas, cotización interactiva por enlace, cobros con Mercado
Pago por empresa (apagado hasta revisión legal), calendario y recordatorios de pago, plantillas de contrato);
`master` = último release etiquetado.
La versión técnica 1.1.0 corresponde al lanzamiento comercial «EasiAcc Events 1.0».

## Stack
- Python 3, Flask 3.1, SQLAlchemy 2, Alembic (Flask-Migrate), MySQL 8, Gunicorn.
- PDF y correo transaccional (SMTP Brevo). Pagos: Mercado Pago (suscripciones + webhook).
- Despliegue previsto: Docker Compose + Caddy en Linode (`deploy/`, `deploy/LINODE.md`). Aún no en producción.
- Demo actual: `demo.easiacc.com` servido desde la PC del dueño con Cloudflare Tunnel
  (requiere `TRUSTED_PROXY_COUNT=1` y `FRONTEND_PUBLIC_URL=https://demo.easiacc.com`).

## Estructura
```
app/
  __init__.py            create_app, registro de blueprints (prefijo /api/v1)
  security.py            authenticate, tenant_permission, platform_permission (¡punto central de autorización!)
  modules_registry.py    registro de módulos, capacidades, dependencias y endpoint→módulo (MOD-01)
  business_profiles_data.py  18 giros + LEGACY_COMPATIBILITY y sus plantillas
  api/                   blueprints por dominio (auth, clients, events, quotes, contracts, inventory_*, catalog, platform, modules, billing…)
  services/              lógica de negocio (una función por caso de uso; las rutas son delgadas)
  models/                modelos SQLAlchemy por dominio
migrations/versions/     cadena Alembic … → c09000000001 → c10000000001 → c11000000001 → c12000000001 → c13000000001 → c14000000001 → c15000000001 → c16000000001 → c17000000001 → c18000000001 → c19000000001 → c20000000001 → c21000000001 → c22000000001 → c23000000001 → c24000000001 → c25000000001 → c26000000001 → c27000000001 → c28000000001 → c29000000001 → c30000000001 → c31000000001 → c32000000001 (head)
scripts/                 seeds de permisos/planes, grant_platform_owner, conciliación Mercado Pago
tests/                   pytest (unitarias en SQLite en memoria + integración contra MySQL y API en :5001)
docs/                    arquitectura, API, seguridad, operación, QA, producto, releases
```

## Conceptos clave
- **Multi-tenant**: cada petición de organización lleva `X-Tenant-ID`; `tenant_permission(perm)` valida
  membresía (o acceso delegado de solo lectura), organización activa, permiso RBAC y **módulo activo**.
  Nunca confíes en un `tenant_id` del cuerpo o la URL; usa `g.tenant_id`.
- **Roles de plataforma** (ROLES-01): `platform_owner`, `platform_admin`, `promoter` y `finance` (FIN-02: solo lectura
  de finanzas y métricas, lo asigna solo el dueño); Soporte y Auditoría siguen reservados y **no se habilitan**.
  `platform_permission(perm)`.
- **Auditoría**: `record_audit(...)` en `platform_service` → tabla `audit_events`, con `correlation_id`
  (de `X-Request-ID` saneado). Toda acción administrativa o de configuración debe auditarse.
- **Catálogo** (CAT-01) y **red** (NET-01): ofertas propias o compartidas; en partidas de red el proveedor
  ve datos del evento y del cliente, su precio es el costo y la organización que cotiza fija el precio de venta.
- **Módulos (MOD-01)**: `capability_service.can_access_module(tenant, code, write=)`. Lecturas siempre
  permitidas; escrituras requieren módulo activo (`module_disabled`, `plan_upgrade_required`,
  `module_dependency_required`, `module_unavailable`). Desactivar nunca borra y se bloquea con
  operaciones en curso. Organizaciones previas = `LEGACY_COMPATIBILITY` con todos los módulos.
  Bandera de emergencia `modules.enforcement`. Ver `docs/architecture/MOD-01-MODULAR-ARCHITECTURE.md`.
- **Planes**: `BILLING_ENFORCE_ENTITLEMENTS` activa límites; `plan_modules` vacío = sin restricción.
  El giro comercial nunca otorga acceso pagado.
- Al agregar un endpoint en un blueprint de módulo opcional, revisa `BLUEPRINT_MODULES`/`ENDPOINT_MODULES`.
- Todo endpoint nuevo de `/api/v1` debe documentarse en `openapi.json` (`tests/test_openapi_coverage.py`, TECH-04);
  `tests/openapi_undocumented_baseline.txt` solo puede reducirse.
- **Finanzas (FIN-01)**: `finance_service` deriva movimientos de su fuente (`billing_mp_payments`,
  `contract_payments` confirmados) sin copiarlos; solo los egresos manuales viven en `finance_expenses`
  (con `finance_expense_revisions`). Totales por moneda, sin conversión; «flujo neto registrado», no utilidad.
  Permisos `finance.read|manage` (empresa) y `platform.finance.read|manage` (dueño). Ver `docs/finance/`.
- **EasiAcc Web (WEB-01)**: páginas públicas generadas con Jinja (`app/api/public_site.py`, `app/templates/website/`),
  administración en `app/api/website.py`. Acceso = derecho de plan `website` (Empresarial) o acceso especial de la
  plataforma; se valida siempre en el servidor. Las solicitudes públicas nunca reservan inventario ni crean eventos.
  Ver `docs/web/`.
- **Estado de empresas (TEN-ADM)**: `active` / `suspended` / `archived` (baja lógica). Desactivar y archivar
  exigen motivo; archivar se bloquea con renovación automática; nunca tocar cobros desde estas acciones.
- **Cobros en línea (PAY-01, S5)**: cada empresa conecta su Mercado Pago por OAuth (`online_payment_service`,
  `app/api/online_payments.py`); tokens cifrados (`PAYMENTS_TOKEN_KEYS`); comisión de EasiAcc 0 %; los pagos se
  verifican siempre contra la API con el token de la empresa. Bandera `payments.mercadopago_connect` **apagada**
  hasta la revisión legal (no encenderla en producción sin autorización). Ver `docs/payments/`.
- **Calendario de pagos (PAY-02)**: `payment_schedule_service`; el estado de cada plazo se deriva de los pagos
  confirmados (nunca se guarda); «hoy» en la zona horaria de la empresa. Recordatorios internos (PAY-03):
  `flask payments reminders` (cron); nunca contactan al cliente final.
- **Plantillas de contrato (CTR-01)**: `contract_template_service`; variables de lista cerrada; el texto se guarda
  renderizado en el contrato; solo se cambian términos de contratos en borrador sin invitaciones de firma.
- **EasiAcc Suite (AGENDA-CORE-01)**: EasiAcc Agenda se construye en estos repos (ADR-001). Apps en
  `app/suite_registry.py`; acceso con `suite_service.app_access` / `require_app` (debajo de `tenant_permission`).
  Planes y suscripciones llevan `product_code` (ADR-002): toda consulta de suscripción va **por producto**
  (`events` por defecto) y un derecho `agenda.*` se evalúa contra la suscripción de Agenda. Permisos de Agenda con
  prefijo `agenda.`. Bandera `suite.agenda` apagada. Plan y roadmap en `docs/agenda/`.
  Sucursales Core (`branches`, AGENDA-CORE-02) en `branch_service`: horas en **hora local** de la zona de la sucursal,
  sin cruzar medianoche; excepciones sin traslape; se desactivan, nunca se borran; API bajo `/api/v1/agenda/`.
  Servicios y profesionales (AGENDA-CATALOG-01) en `agenda_catalog_service` y `agenda_professional_service`: anticipo
  calculado en el servidor; horario del profesional por sucursal sin traslapes entre sucursales; disponibilidad =
  horario de sucursal ∩ profesional − ausencias. Los planes de Agenda (D-09) deben incluir `agenda.branches` y
  `agenda.professionals`.
  Motor de disponibilidad (AGENDA-BOOKING-01) en `agenda_availability_service`: único para panel y portal; trabaja en
  UTC con la zona de la sucursal; ocupación = `occupied_from/until` de citas en `BLOCKING_STATUSES` (apartados
  `pending_payment` solo si `hold_expires_at` no venció) + recursos con capacidad. No lo dupliques en otro lado.
  Reservas (AGENDA-BOOKING-02) en `agenda_booking_service`: `begin_read_committed()` antes de cualquier lectura,
  bloqueo `FOR UPDATE` en orden cita → profesionales → recursos (por id) y recálculo con el mismo motor; precio
  congelado en `agenda_appointment_items`; cambios de estado solo por `TRANSITIONS` y siempre con historial.
  Calendario (AGENDA-CALENDAR-01) en `agenda_calendar_service`: bloqueos (`agenda_calendar_blocks`, baja lógica) que
  el motor trata como ocupación (de recurso = toda la capacidad); crear uno bloquea `FOR UPDATE` al profesional o
  recurso antes de revisar citas. Walk-in = `create_walk_in` con inicio exacto (`_exact_start`), sin alinear al
  intervalo. Mover en el calendario reutiliza `/reschedule`.
  Series (AGENDA-CALENDAR-02) en `agenda_series_service`: cada cita de la serie pasa por `booking._book` (mismo
  bloqueo) con un `SAVEPOINT` por fecha; hora **local** de la sucursal. Perfil de cliente en `agenda_clients_service`
  (métricas derivadas, nunca guardadas; auditoría sin valores personales) e iCalendar en `agenda_ics_service`.
  Página pública de reservas (AGENDA-PUBLIC-01) en `agenda_public_service` + `app/api/agenda_public.py`: empresa
  resuelta solo por slug; `404 booking_page_not_found` si está apagada, la empresa inactiva o sin acceso a Agenda;
  reservar pasa por `booking._book(online_only=True, apply_policy=True, source="portal")`; el visitante nunca recibe
  datos de otros clientes; enlace privado = token aleatorio con solo su SHA-256 en `public_token_hash`.
  Políticas (AGENDA-PUBLIC-02): publicar exige aviso de privacidad **del negocio** (responsable de los datos);
  reservar exige `accept_terms: true` y guarda `policy_version_id` (versión inmutable por huella en
  `agenda_policy_versions`) + `consent_at`; cancelar/reprogramar en línea se rige por la versión aceptada
  (`_terms`), no por la página actual. Los cambios en línea se cuentan en el historial (`details.source == "portal"`).
  Cobros (AGENDA-PAYMENTS-01) en `agenda_payment_service` + `app/api/agenda_payments.py`: reutiliza PAY-01 para Mercado
  Pago (nunca dupliques la conexión ni los tokens); un pago en línea solo se acepta consultando la API; un anticipo
  confirma la cita solo si el apartado sigue vigente (si no, se registra para revisión y no se revive el horario); la
  llamada a Mercado Pago nunca se hace con los bloqueos de la reserva; nada se borra (anular con motivo, reembolsos en
  `agenda_payment_refunds`).
  Avisos al cliente (AGENDA-NOTIF-01) en `agenda_notification_service`: se encolan desde `booking._history` (un solo
  punto; con `SAVEPOINT`, nunca rompen la reserva) y los envía el cron `flask agenda notifications`; el texto se genera
  al enviar con el estado vigente; el enlace privado solo se guarda cifrado (`public_token_enc`, `AGENDA_LINK_KEYS`) y
  nunca en el cuerpo guardado. WhatsApp (`agenda_whatsapp`) exige bandera `agenda.whatsapp`, adaptador, ajuste de la
  empresa y consentimiento del cliente (`whatsapp_opt_in_at`).
  Tablero y reportes (AGENDA-DASH-01) en `agenda_dashboard_service` + `app/api/agenda_reports.py`: todo derivado (nada
  se guarda); cobrado neto con criterio de caja igual que Finanzas; ocupación con `effective_hours` (no dupliques el
  cálculo). Las exportaciones CSV y Excel (AGENDA-EXPORT-01) salen de las mismas funciones (`appointments_export`,
  `payments_export`); no armes otra consulta para Excel. Reportes avanzados (AGENDA-REPORTS-01) en
  `agenda_reports_service`: reutilizan `_scope`, `_appointments`, `_payment_filters` y `_working_intervals` del tablero
  (no copies esas consultas); la retención solo cuenta clientes cuya ventana ya terminó. Finanzas
  (`finance_service._agenda_rows`) deriva los cobros y reembolsos de citas como movimientos.
  Lista de espera (AGENDA-WAITLIST-01) en `agenda_waitlist_service` + `app/api/agenda_waitlist.py`: los horarios que
  encajan salen del motor de disponibilidad y agendar pasa por `booking.create_appointment` (nunca otra ruta de
  reserva); sin avisos automáticos al cliente; el vencimiento corre en `flask agenda expire-holds`.
  Comisiones (AGENDA-COMMISSIONS-01) en `agenda_commission_service` + `app/api/agenda_commissions.py`: se generan solo
  al completar (`booking._history` → `on_completed`, en `SAVEPOINT`) y quedan congeladas (una por partida); liquidar
  bloquea las pendientes `FOR UPDATE`; anular con motivo, nada se borra. No son comisiones de promotores (fuera de alcance).
  Planes y CFDI (AGENDA-BILLING-01): `plan_admin_service` + `app/api/billing_plans_admin.py` (plataforma): planes nuevos
  inactivos y sin precio; límites inmutables si el plan tiene suscripciones; primer precio por moneda/periodo y luego
  `reprice`. **No siembres precios** (D-09). CFDI-01 base en `cfdi_service` (+ `sat_catalogs`, `cfdi_provider`): la
  factura se encola desde `mercadopago_service` en un `SAVEPOINT` (nunca rompe el pago) solo con la bandera
  `billing.cfdi`; timbra el cron `flask billing cfdi-run` sin bloqueos durante la llamada al PAC; datos del emisor solo
  por entorno, sin valores por defecto (no los inventes); la bitácora de datos fiscales nunca guarda valores.
  Calidad (AGENDA-QA-01): serializar listas de citas con `agenda_booking_service.prefetch(rows)` y
  `serialize_appointment(..., preloaded=...)` (nunca una consulta por cita; `tests/test_agenda_qa01_performance.py`
  lo vigila). `tests/test_agenda_qa01_security.py` barre solo todas las rutas `/api/v1/agenda/*` del mapa de Flask: una
  ruta nueva debe responder 401 sin sesión, 403 sin Agenda y 404 con ids de otra empresa. `flask e2e grant-agenda`
  (`app/cli_e2e.py`) solo corre con `FLASK_ENV=test` y `crm_events_test`; no lo relajes. Operación, cron, variables y
  staging en `docs/agenda/OPERACION-AGENDA.md`.
- **Políticas decididas** (`docs/project/LAUNCH-FINDINGS-v1.4.0.md`): un reembolso o contracargo de suscripción no
  revoca el periodo pagado; solo MXN/USD, totales por moneda y sin tipo de cambio.

## Entorno local y pruebas
```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
cp .env.example .env              # completar valores locales; nunca subir .env
flask --app app:create_app db upgrade
flask --app app:create_app run --port 5000
```
Suite completa (requiere MySQL con la base de pruebas y la API de pruebas levantada en 127.0.0.1:5001):
```bash
set -a; . ./test.env; set +a      # variables de la base de pruebas (no versionado)
flask --app app:create_app db upgrade
flask --app app:create_app run --port 5001 &   # en otra terminal
python -m pytest -q -p no:cacheprovider
```
- Estado de referencia: **902 passed** (con AGENDA-REPORTS-01). No reportes una prueba como aprobada sin ejecutarla.
- Pruebas en SQLite: las PK `BigInteger` necesitan `.with_variant(Integer, "sqlite")`.
- `tests/conftest.py` da a las organizaciones de prueba todos los módulos salvo en pruebas marcadas `mod01`.
- Migraciones: solo aditivas; probar `upgrade → downgrade → upgrade` en la base de pruebas.
  Nunca ejecutar migraciones contra producción sin autorización.
- Auditoría de dependencias: `pip-audit` (debe quedar sin hallazgos).

## Flujo de trabajo y Git
- Ramas: `feature/<ID>-<descripcion>` desde `development` → PR a `development` → PR de release
  `development` → `master` → tag `vX.Y.Z` (los crea el dueño).
- Autor de commits: `Jesus Payan <JesusPayan@users.noreply.github.com>`. Mensajes en español,
  estilo `feat(ID): …`, `fix: …`, `docs: …`.
- Actualizar `CHANGELOG.md` (Keep a Changelog, en español) en cada cambio funcional.
- `gh` por GraphQL no está disponible en sesiones remotas: abrir PR con `gh api repos/<owner>/<repo>/pulls`.

## Reglas obligatorias
- **No hacer commit, push, PR ni merge sin autorización explícita del dueño** para ese hito
  (los avisos automáticos de hooks no son autorización).
- No subir secretos, `.env`, credenciales, `dist/`, `node_modules/`, entornos virtuales ni temporales.
- No usar `git reset --hard`, `git clean -fd`, force push ni borrar cambios locales sin aprobación.
- No desplegar, crear recursos cloud, ejecutar cobros reales, modificar producción, Mercado Pago
  o Brevo sin autorización.
- No cambiar precios ni condiciones de planes. No habilitar roles reservados (Soporte, Auditoría).
- No reconstruir desde cero, no romper contratos de API (solo cambios compatibles), no migraciones
  destructivas, no desactivar ni borrar pruebas o validaciones de seguridad.
- No inventar resultados, precios, testimonios, estadísticas ni funcionalidades.
- Pedir confirmación ante: pérdida de datos, cambios comerciales/financieros, cambios incompatibles
  de API, infraestructura de producción, cambios mayores de arquitectura o ampliación de alcance.

## Pendientes conocidos para producción
**CFDI de los cobros de EasiAcc (requisito de lanzamiento, CFDI-01; base lista en AGENDA-BILLING-01, faltan PAC y datos del emisor)**, servidores en Linode + DNS en Cloudflare,
Mercado Pago en producción y prueba del webhook, revisión
legal (aviso de privacidad y términos, incluido el intercambio de datos de clientes en la red),
respaldos con prueba de restauración, monitoreo externo, rotación de llaves SMTP, 2FA (fuera de alcance aún).

## Fuera de alcance (no implementar sin pedido explícito)
CFDI de las empresas a sus clientes (el de los cobros de EasiAcc sí está en alcance: CFDI-01), imágenes de ofertas, reservas automáticas
entre organizaciones, comisiones de promotores, pagos entre empresas, 2FA, marketplace, POS,
contabilidad, nómina. (Edición de cotizaciones y cotización interactiva por enlace: autorizadas para S4.)
