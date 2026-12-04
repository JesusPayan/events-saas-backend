# ADR-002 — Planes y suscripciones por producto de la suite

- **Estado:** Aceptado — 2026-12-04 (decisión D-03).
- **Contexto:** Antes de AGENDA-CORE-01 cada consulta de suscripción tomaba «la suscripción más reciente de la
  empresa». Si una empresa contratara Agenda, esa suscripción habría reemplazado silenciosamente la de Events
  (límites, acceso, cancelación con Mercado Pago, métricas y listado de organizaciones).

## Decisión

- Columna `product_code` (código de `SUITE_APPS`, `'events'` por defecto) en `billing_plans` y en
  `tenant_subscriptions` (copia del plan al crear la suscripción). Migración aditiva `c19000000001`; las filas
  existentes quedan como `events`.
- **Una suscripción vigente por (empresa, producto).** Toda consulta de suscripción recibe el producto, con
  `events` por defecto, de modo que los llamadores existentes conservan exactamente su comportamiento:
  `entitlements_service`, `subscription_service`, `usage_service`, `subscription_admin_service`,
  `mercadopago_service`, `platform_service` (listado y estado de organizaciones) y `saas_metrics_service`.
- El producto de un derecho se deduce de su prefijo (`agenda.access` → `agenda`; sin prefijo → `events`), así que
  `entitlement(tenant, code)` y `require_entitlement` no cambian de firma.
- Nivel gratuito por producto (`SuiteApp.free_plan_code`): Events usa `free`; Agenda **no tiene** (fail-closed).
- Cambiar el plan de una suscripción a un plan de otro producto se rechaza (`product_mismatch`).
- El autoservicio de pago (Mercado Pago) **solo vende Events** (`product_not_purchasable` para otros productos)
  hasta que el dueño apruebe las condiciones comerciales de Agenda (D-09). La plataforma puede asignar pruebas
  manuales por producto con el flujo existente (`POST /billing/admin/tenants/{id}/subscriptions`).
- Las métricas SaaS y la columna «suscripción» del listado de organizaciones siguen mostrando solo Events; las métricas
  de la suite se agregarán cuando Agenda se venda.

## Consecuencias

- (+) Contratar Agenda nunca altera el acceso, los límites ni los cobros de Events (cubierto por pruebas).
- (+) Paquetes de suite posibles más adelante (planes que otorguen varios productos) sin romper este modelo.
- (−) `MPCheckout` no guarda el producto; mientras solo se venda Events no es necesario. Al vender Agenda por
  autoservicio deberá agregarse (migración aditiva).
