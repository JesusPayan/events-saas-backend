# PLATFORM-ADV-01 — Métricas SaaS de EasiAcc

Pantalla `/platform/metrics` (frontend) y endpoint `GET /api/v1/platform/metrics?month=YYYY-MM` (backend).
Permiso: `platform.finance.read` (solo dueño de plataforma). Sin migración: todo se calcula con tablas existentes.

## Fuentes
| Dato | Tabla |
|---|---|
| Estado y precio de cada empresa | última fila de `tenant_subscriptions` por empresa + `billing_plan_prices` + `billing_plans` |
| Altas, bajas y conversiones del mes | `subscription_audits` (cambios de estado registrados) |
| Cobrado y reversos | `billing_mp_payments` (solo pagos verificados; reversos por `reversed_at`) |
| Egresos y CAC | `finance_expenses` con `scope = platform`, activos, en MXN |
| Empresas por estado | `tenants.status` |

## Definiciones
- **MRR**: suma del precio mensual (anual ÷ 12) de la última suscripción de cada empresa en `active` o `past_due`
  con periodo vigente. Excluye pruebas, canceladas y vencidas.
- **ARR**: MRR × 12. **ARPU**: MRR ÷ empresas que pagan.
- **Churn del mes**: empresas que pasaron de `active/past_due` a `canceled/expired` ÷ empresas que pagaban al inicio
  del mes (estimadas como pagan hoy − nuevas del mes + perdidas del mes). **Solo para el mes en curso**: no existe foto
  histórica de suscripciones, así que en meses pasados el valor es `null`.
- **Conversión de pruebas**: `trialing → active` del mes ÷ pruebas asignadas en el mes.
- **LTV**: ARPU ÷ churn mensual. `null` si no hubo churn (no se extrapola).
- **CAC**: egresos de la categoría «publicidad» del mes ÷ empresas nuevas que pagan en el mes. `null` sin datos.
- **Cobrado neto**: pagos verificados − reembolsos/contracargos del mes. Es flujo, no utilidad contable.
- **Margen**: (cobrado neto − egresos registrados) ÷ cobrado neto.

## Limitaciones conocidas
- MRR, ARR, ARPU, empresas que pagan y pruebas son la foto actual aunque se elija un mes pasado; la respuesta lo
  indica con `is_current_month` y `snapshot_note`.
- Montos en MXN (los precios vigentes están en MXN); egresos en otra moneda no entran al cálculo.
- Las métricas son tan confiables como la bitácora de suscripciones y el webhook de Mercado Pago; hasta probar el
  webhook en producción (pendiente de STAB-01) deben leerse como indicativas.

## Pruebas
`tests/test_platform_saas_metrics.py` (escenario con 5 empresas, pagos, reembolso y egresos; mes sin datos; mes
inválido; permisos) y `tests/saas-metrics.test.mjs` en el frontend.
