# Hallazgos previos al lanzamiento (v1.4.0)

| # | Impacto | Hallazgo | Evidencia | Estado / siguiente paso |
|---|---|---|---|---|
| 1 | Alto | Nunca se ha probado Mercado Pago de punta a punta (sandbox o producción): alta, renovación, rechazo, cancelación y webhook. | Sin credenciales sandbox; solo pruebas simuladas (96 de facturación pasan). | Crear credenciales de prueba en MP, configurar `MP_ACCESS_TOKEN`/`MP_WEBHOOK_SECRET` de sandbox y ejecutar el guion de `docs/MERCADOPAGO.md`. |
| 2 | Alto | No hay evidencia de restauración de un respaldo de producción. | Solo restauración local (FIN-01-TEST-RESULTS). | En el servidor: `deploy/scripts/backup.sh` y `restore-check.sh`; guardar la salida. |
| 3 | Medio | Comisiones de MP no llegan en la integración actual. | `reconcile_payment` usa facturas de `preapproval` sin `fee_details`. | Capturarlas como egreso manual; evaluar consultar `/v1/payments/<id>` para obtener `fee_details`. |
| 4 | Medio | Reembolsos parciales de suscripción no se detectan (estado sigue `approved`). | `effective_payment_status`. | Leer `transaction_amount_refunded` del pago; requiere prueba en sandbox. |
| 5 | Medio | No hay facturación fiscal (CFDI): «facturación automatizada» = cobro recurrente de MP. | Fuera de alcance acordado. | Decisión comercial (ver abajo). |
| 6 | Bajo | `contract_payments.paid_at` no se captura; la fecha de cobro es la de confirmación. | `register_payment`. | Agregar «fecha de pago» al registrar pagos (mejora posterior). |
| 7 | Bajo | No hay devoluciones a clientes en el sistema. | — | Mejora posterior si el negocio la necesita. |
| 8 | Corregido | Faltaba motivo obligatorio y archivado para empresas; finanzas inexistentes. | Esta entrega. | ✔ |

## Decisiones comerciales pendientes del propietario
1. ¿Qué hacer con una empresa que pide baja y tiene renovación automática? (hoy: bloquear el archivado hasta cancelar).
2. ¿Política de reembolso/contracargo de suscripciones (revocar acceso o no)? Hoy no se revoca el periodo.
3. ¿Se requiere CFDI para los cobros de EasiAcc antes del lanzamiento?
4. ¿Quién además del dueño debe ver las finanzas de EasiAcc (habilitar el rol reservado «Finanzas»)?
5. ¿Moneda adicional a MXN/USD o tipo de cambio para consolidar?
