# FIN-01 / TEN-ADM — Finanzas y administración de empresas (v1.4.0)

## 1. Diagnóstico previo (código existente)

| Área | Dónde | Qué registraba | ¿Dinero cobrado? |
|---|---|---|---|
| Suscripciones | `app/models/billing.py` (`TenantSubscription`, `SubscriptionAudit`) | Estado, periodo pagado, auditoría de estados | No (estado comercial) |
| Pagos de suscripción | `app/models/mercadopago.py` (`MPPayment`), `services/billing/mercadopago_service.py:reconcile_payment` | Solo cobros **aprobados** verificados contra Mercado Pago; importe, moneda, estado; reembolso/contracargo cambia el estado | **Sí** (fecha = verificación) |
| Webhooks MP | `MPWebhookEvent` + `MPPayment.provider_payment_id` único + `SELECT … FOR UPDATE` | Deduplicación e idempotencia | — |
| Pagos de clientes | `app/models/contract_payment.py`, `services/contract_payment_service.py` | `pending → confirmed / cancelled`; `paid_at` nunca se llenaba, sí `confirmed_at` | **Sí**, solo `confirmed` |
| Reembolsos a clientes | — | No existían | — |
| Gastos / contabilidad | — | No existían (ninguna función reutilizable) | — |
| Comisiones de MP | — | La integración (facturas de `preapproval`) no recibe `fee_details` | No verificable |
| Estado de empresas | `Tenant.status` (`active`/`suspended`), `platform_service.set_organization_status`, `security.tenant_permission` | Suspender/reactivar con auditoría; motivo opcional | — |
| Auditoría | `audit_events` (`record_audit`, con `correlation_id`) | Acciones administrativas | — |
| Exportación | `services/inventory_csv_export.build_csv` (protección contra fórmulas) | Reutilizada | — |

## 2. Fuentes y reglas financieras

| Vista | Movimiento | Fuente | Fecha efectiva | Signo |
|---|---|---|---|---|
| EasiAcc | Ingreso «Suscripción» | `billing_mp_payments` (todas las filas: solo se insertan cobros aprobados) | `created_at` (verificación) | + |
| EasiAcc | Reembolso / contracargo | misma fila con estado `refunded`/`charged_back` | `reversed_at` (nuevo) | − |
| EasiAcc | Egreso | `finance_expenses` `scope='platform'` | `expense_date` | − |
| Empresa | Ingreso «Anticipo/Pago de cliente» | `contract_payments` `status='confirmed'` | `paid_at` o `confirmed_at` | + |
| Empresa | Egreso «Suscripción EasiAcc» | `billing_mp_payments` de sus checkouts (`mp_payment:<id>`) | `created_at` | − |
| Empresa | Reembolso recibido de EasiAcc | reverso de esa suscripción | `reversed_at` | + |
| Empresa | Egreso | `finance_expenses` `scope='tenant'` | `expense_date` | − |

- **Sin doble descuento:** el ingreso original se conserva y el reverso es un movimiento aparte; cada fila de origen
  produce exactamente un movimiento por tipo, con id estable `<fuente>:<id>`.
- **Reprocesos y concurrencia:** se heredan de la conciliación de MP (`provider_payment_id` único + bloqueo de fila);
  `reversed_at` se fija una sola vez. Alta de egresos de empresa con `Idempotency-Key` (tabla `api_idempotency_keys`).
- **Moneda:** importes `Decimal`/`NUMERIC(14,2)`; totales **por moneda**, sin conversión (no existe tipo de cambio trazable).
- **Periodo:** fechas locales inclusivas (`tenants.timezone` para la empresa; `PLATFORM_TIMEZONE`, por omisión
  `America/Mazatlan`, para EasiAcc). Por omisión, el mes en curso.
- **Métrica:** «Flujo neto registrado» = entradas − salidas; se etiqueta explícitamente como no contable.
- **Información separada (empresa):** saldo por cobrar de contratos activos y pagos registrados sin confirmar; no suman al flujo.
- **Correcciones:** editar exige motivo y opcionalmente `version` (bloqueo optimista); anular exige motivo y es idempotente.
  Historial inmutable en `finance_expense_revisions` (actor, motivo, antes/después) y evento en `audit_events`.
- **Historia incompleta (sin estimaciones):** reversos anteriores a v1.4.0 no tienen fecha → se informan como
  `undated_reversals` y no entran a totales; las comisiones de MP deben capturarse como egreso manual; los reembolsos
  parciales de suscripción no se detectan; no existen devoluciones a clientes.
- **CSV:** mismos filtros, permisos y alcance que la vista; incluye BOM UTF-8 y protección contra fórmulas.

## 3. Permisos

| Acción | Permiso | Quién lo tiene |
|---|---|---|
| Ver/exportar finanzas de la empresa | `finance.read` | owner, admin (migración para roles existentes) |
| Registrar/corregir/anular egresos de la empresa | `finance.manage` | owner, admin |
| Ver/exportar finanzas de EasiAcc | `platform.finance.read` | dueño de plataforma |
| Registrar egresos de EasiAcc | `platform.finance.manage` | dueño de plataforma |
| Desactivar / reactivar empresa | `platform.orgs.manage` | dueño y administrador de plataforma |
| Archivar empresa | `platform.orgs.archive` | dueño de plataforma |
| Restaurar desde el archivo | `platform.orgs.restore` | dueño de plataforma |

Los permisos globales no abren las finanzas de ninguna empresa (exigen membresía). Los accesos delegados
(soporte/capacitación) conservan su alcance de solo lectura **sin** finanzas. El rol reservado «Finanzas» sigue deshabilitado.

## 4. Ciclo de vida de una empresa

```
active ──(motivo)──▶ suspended ──▶ active
  │                      │
  └──(motivo, sin renovación automática)──▶ archived ──(motivo, platform.orgs.restore)──▶ active
```
- El estado administrativo es independiente de la suscripción y de las cuentas personales.
- Se evalúa en **cada petición** (`tenant_permission`): las sesiones ya emitidas pierden acceso de inmediato
  (`tenant_suspended` / `tenant_archived`); las demás empresas de la misma persona siguen disponibles.
- Archivar = baja lógica: datos e historial intactos; fuera de listados activos y del selector de empresa;
  visible con el filtro «Archivadas».
- **Archivar se bloquea** (`409 subscription_renewal_active`) si la suscripción del proveedor sigue renovándose;
  primero debe cancelarse con el flujo existente. Ninguna acción emite reembolsos ni cambia cobros.
- Repetir el mismo estado devuelve `changed: false` (reintento seguro). Transiciones inválidas → `409 invalid_transition`.
- Auditoría: `organization.suspend|activate|archive|restore` con estado anterior, nuevo, motivo, resultado y
  estado de la suscripción; rechazos como `organization.status_rejected`.

## 5. API

Empresa (`X-Tenant-ID`): `GET /finance/options`, `GET /finance/summary`, `GET /finance/movements`,
`GET /finance/movements.csv`, `POST /finance/expenses`, `GET|PATCH /finance/expenses/<id>`,
`POST /finance/expenses/<id>/void`. Filtros: `from`, `to`, `type`, `category`, `currency`, `event_id`, `page`, `per_page`.

Plataforma: los mismos bajo `/platform/finance/...` con filtro `tenant_id` en lugar de `event_id`.
Empresas: `GET /platform/organizations?status=active|suspended|archived`, `GET /platform/organizations/<id>`,
`PATCH /platform/organizations/<id>/status` (`{status, reason}`; responde `changed`).

**Cambio de contrato:** desactivar (suspender) ahora **exige** `reason`; antes era opcional.
