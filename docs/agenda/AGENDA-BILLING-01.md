# AGENDA-BILLING-01 — Sprint 13: planes administrables, límites y base de CFDI-01

Rama `feature/AGENDA-BILLING-01` (backend y frontend), desde `development`. Migración `c30000000001` (aditiva: dos
tablas nuevas). Alcance acordado con el dueño: **solo lo no bloqueado**. Los precios de Agenda (D-09) y el PAC (D-11)
siguen pendientes, así que no se siembra ningún precio y no se timbra nada real. Bandera `billing.cfdi` **apagada**,
`CFDI_PROVIDER=disabled`; `suite.agenda` sigue apagada.

## Alcance entregado

| Funcionalidad | Estado |
|---|---|
| Crear planes de Events o Agenda desde la plataforma (inactivos y sin precio) | Implementado y probado |
| Límites por producto (`agenda.access`, `agenda.branches`, `agenda.professionals`; derechos de Events) | Implementado y probado |
| Primer precio por moneda y periodicidad (después, versiones con `reprice`) | Implementado y probado |
| Activar o desactivar planes (exige precio, límites y, en Agenda, acceso) | Implementado y probado |
| Asignación manual de un plan de Agenda (endpoint existente, por producto) | Probado |
| Datos fiscales de la empresa (RFC, régimen, CP, uso del CFDI) | Implementado y probado |
| Registro de facturas de los pagos verificados, cola y reintentos | Implementado y probado (proveedor simulado) |
| Timbrado real con un PAC | **No incluido** (D-11) |
| Cancelación ante el SAT, notas de crédito, factura global | **No incluido** (pendiente con el contador) |
| Venta en línea de planes de Agenda | **No incluido** (sigue `product_not_purchasable` hasta D-09) |

## Planes (`plan_admin_service`, `app/api/billing_plans_admin.py`)

- Solo `platform.plans.manage` (dueño de plataforma y operadores heredados). Nunca es permiso de empresa.
- `POST /billing/admin/plans` crea el plan **inactivo** sin precio ni límites. Clave en minúsculas; `free` reservada.
- `PUT /billing/admin/plans/{id}/entitlements` reemplaza los límites; deben venir todos los derechos del producto
  (contables: número o vacío = ilimitado; incluidos: 0 o 1). Si el plan tiene **cualquier** suscripción responde
  `409 plan_in_use`: las condiciones contratadas no cambian; se crea otro plan.
- `POST /billing/admin/plans/{id}/prices` solo agrega el **primer** precio de una moneda (MXN/USD) y periodicidad
  (versión 1); si ya existe responde `409 price_exists_use_reprice`. Queda en `billing_price_audits` (`activate`, sin
  importe anterior) y en `audit_events`.
- `PATCH /billing/admin/plans/{id}` cambia nombre, descripción y `active`. El nivel gratuito no se activa, desactiva
  ni cambia de límites desde aquí.
- Desactivar un plan solo lo deja de ofrecer: las suscripciones vigentes no cambian.
- Un plan de Events activo aparece en el catálogo de Events (`/billing/plans` y la landing). Uno de Agenda no aparece
  ahí y no se vende en línea; se asigna desde la plataforma (`POST /billing/admin/tenants/{id}/subscriptions`, prueba
  hasta 30 días) mientras D-09 esté pendiente.

## CFDI-01 (base)

Facturas de **los cobros de EasiAcc a sus clientes** (suscripciones). Separado de la facturación de cada empresa (fuera
de alcance). Los certificados (CSD) se cargan en el PAC, nunca en EasiAcc (ADR-C05).

### Datos fiscales (`tenant_fiscal_profiles`)

- `GET|PUT /billing/fiscal-profile` con `billing.manage`. Una fila por empresa.
- Validaciones en el servidor (`sat_catalogs`): RFC con formato del SAT (12 caracteres = persona moral, 13 = física);
  RFC genéricos (`XAXX010101000`, `XEXX010101000`) rechazados (`generic_rfc_not_supported`) mientras no se decida la
  política para empresas sin RFC; régimen fiscal (`c_RegimenFiscal`) válido para el tipo de persona; código postal de
  5 dígitos; uso del CFDI G03 o S01 compatible con el régimen; correo opcional.
- La bitácora (`billing.fiscal_profile_created|updated`) solo guarda **qué campos** cambiaron, nunca los valores.
- Al guardar, las facturas de la empresa en `needs_fiscal_data` vuelven a la cola.
- **El contador debe validar** la lista de regímenes y usos y su compatibilidad antes del lanzamiento.

### Facturas (`billing_invoices`)

- Una por pago verificado (`billing_mp_payments`), creada por `mercadopago_service.reconcile_payment` **solo si la
  bandera `billing.cfdi` está encendida**. Se crea en un `SAVEPOINT` después de escribir el pago: un error de la
  factura nunca impide registrar el pago ni activar la suscripción.
- Sin datos fiscales: `needs_fiscal_data` (no hay factura global; política pendiente).
- `flask billing cfdi-run` (sugerido cada 15 min) timbra `pending` y `failed` con reintento vencido. No hace nada sin
  la bandera, sin proveedor (`CFDI_PROVIDER`) o sin datos del emisor. La factura se marca `stamping` y se confirma
  antes de llamar al PAC (sin bloqueos abiertos durante la llamada). Los datos del receptor se copian a la factura
  (`recipient`) al timbrar: corregirlos después no cambia una factura timbrada.
- Errores reintentables: espera de 15, 30, 60 y 120 minutos; al quinto intento queda `failed` (`max_attempts`).
  Rechazos: `failed` (`rejected`). La plataforma puede reintentar a mano (`POST /billing/admin/invoices/{id}/retry`,
  auditado).
- Reembolso o contracargo del pago: si la factura no se timbró se cancela en EasiAcc (`payment_reversed`); si ya se
  timbró se marca `review_reason = payment_reversed` para revisión manual. **No** se cancela ante el SAT ni se emite
  nota de crédito automáticamente.
- Una factura atorada en `stamping` (el proceso se detuvo durante la llamada) se revisa a mano con el PAC antes de
  cualquier reintento, para no timbrar dos veces.

### Emisor y conceptos (variables de entorno, **sin valores por defecto**)

`CFDI_ISSUER_RFC`, `CFDI_ISSUER_NAME`, `CFDI_ISSUER_REGIME`, `CFDI_ISSUER_POSTAL_CODE`, `CFDI_PRODUCT_KEY`,
`CFDI_UNIT_KEY`, `CFDI_PRICES_INCLUDE_TAX` (`true`/`false`), `CFDI_TAX_RATE` (decimal) y `CFDI_PAYMENT_FORM`
(`c_FormaPago`). Los define el contador; con cualquiera vacío el timbrado se omite (`issuer_not_configured`) y la
plataforma ve cuántos faltan (nunca sus valores). Método de pago `PUE` (el pago ya se recibió). Los importes se
calculan en el servidor con la tasa configurada.

### Proveedor (`cfdi_provider`)

`disabled` (por defecto) o `fake` (pruebas y desarrollo: folio aleatorio, `test_mode = true`, sin validez ante el
SAT; la interfaz lo marca como prueba). Cuando se elija el PAC se agrega su adaptador con la misma interfaz
(`stamp`/`cancel`), sus credenciales como secreto del entorno y su sandbox.

## API (`/api/v1`)

| Método y ruta | Permiso |
|---|---|
| `GET /billing/admin/plans?product=` | `platform.plans.manage` |
| `POST /billing/admin/plans` | `platform.plans.manage` |
| `PATCH /billing/admin/plans/{id}` | `platform.plans.manage` |
| `PUT /billing/admin/plans/{id}/entitlements` | `platform.plans.manage` |
| `POST /billing/admin/plans/{id}/prices` | `platform.plans.manage` |
| `GET /billing/admin/invoices?status&tenant_id&page` | `platform.billing.operate` |
| `POST /billing/admin/invoices/{id}/retry` | `platform.billing.operate` |
| `GET /billing/fiscal-profile` · `PUT /billing/fiscal-profile` | `billing.manage` |
| `GET /billing/invoices` | `billing.manage` |

Errores documentados en `openapi.json`.

## Frontend

- `/platform/plans` («Planes»): filtro por aplicación, nuevo plan, límites, primer precio y activar o desactivar. Sin
  importes precargados.
- `/platform/invoices` («Facturas (CFDI)»): estado de la configuración, filtros (incluido «Por revisar») y reintento.
- `/billing/fiscal` («Datos de facturación», `billing.manage`): formulario con los catálogos del servidor (régimen
  filtrado por tipo de persona) y facturas de la empresa.

## Pruebas

- `tests/test_agenda_billing01.py` (9 pruebas, SQLite): permisos (empresa, administrador de plataforma, sin sesión),
  ciclo de un plan de Agenda sin precios sembrados, validaciones, activación, catálogo de Events sin el plan de Agenda,
  asignación manual con acceso y límites de Agenda, `plan_in_use`, auditoría, nivel gratuito bloqueado, derechos de
  Events; datos fiscales (validaciones, persona física/moral, auditoría sin valores, aislamiento); sin bandera no hay
  factura; cola → datos fiscales → timbrado simulado (importes con IVA incluido), copia del receptor, reembolso después
  de timbrar; cancelación de no timbradas, reintentos con espera, rechazo definitivo, reintento manual auditado.
- Frontend: `tests/agenda-billing01.test.mjs` (5 pruebas).

## Decisiones pendientes

- **D-09**: precios, niveles y límites de los planes de Agenda (el dueño los captura en «Planes» cuando decida).
- **D-11**: PAC (proveedor, sandbox y credenciales).
- Contador: datos del emisor, CSD (en el PAC), clave de producto/unidad, tasa e inclusión de IVA, forma de pago,
  validación de regímenes y usos, política para empresas sin RFC (factura global o no), cancelaciones y notas de
  crédito por reembolsos.
