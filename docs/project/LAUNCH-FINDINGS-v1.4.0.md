# Hallazgos previos al lanzamiento (v1.4.0)

| # | Impacto | Hallazgo | Evidencia | Estado / siguiente paso |
|---|---|---|---|---|
| 1 | Alto | Nunca se ha probado Mercado Pago de punta a punta (sandbox o producción): alta, renovación, rechazo, cancelación y webhook. | Sin credenciales sandbox; solo pruebas simuladas (96 de facturación pasan). | Crear credenciales de prueba en MP, configurar `MP_ACCESS_TOKEN`/`MP_WEBHOOK_SECRET` de sandbox y ejecutar el guion de `docs/MERCADOPAGO.md`. |
| 2 | Alto | No hay evidencia de restauración de un respaldo de producción. | Solo restauración local (FIN-01-TEST-RESULTS). | En el servidor: `deploy/scripts/backup.sh` y `restore-check.sh`; guardar la salida. |
| 3 | Medio | Comisiones de MP no llegan en la integración actual. | `reconcile_payment` usa facturas de `preapproval` sin `fee_details`. | Capturarlas como egreso manual; evaluar consultar `/v1/payments/<id>` para obtener `fee_details`. |
| 4 | Medio | Reembolsos parciales de suscripción no se detectan (estado sigue `approved`). | `effective_payment_status`. | Leer `transaction_amount_refunded` del pago; requiere prueba en sandbox. |
| 5 | **Alto (bloquea lanzamiento)** | No hay facturación fiscal (CFDI) de los cobros de EasiAcc. | El dueño decidió que se requiere antes del lanzamiento (decisión 3). | Proyecto CFDI-01: PAC, datos fiscales del emisor y del receptor, timbrado tras pago verificado (ver abajo). |
| 6 | Bajo | `contract_payments.paid_at` no se captura; la fecha de cobro es la de confirmación. | `register_payment`. | Agregar «fecha de pago» al registrar pagos (mejora posterior). |
| 7 | Bajo | No hay devoluciones a clientes en el sistema. | — | Mejora posterior si el negocio la necesita. |
| 8 | Corregido | Faltaba motivo obligatorio y archivado para empresas; finanzas inexistentes. | Esta entrega. | ✔ |

## Decisiones del propietario (resueltas el 2026-12-02)
1. **Baja con renovación automática**: se mantiene bloquear el archivado hasta cancelar la renovación
   (`subscription_renewal_active`). Sin cambio de código.
2. **Reembolso o contracargo de suscripción**: **no se revoca** el periodo ya pagado; se registra en la bitácora
   (`mp_payment_reversed`) y en finanzas como reembolso. Sin cambio de código.
3. **CFDI antes del lanzamiento: sí.** Pasa a ser requisito de salida (hallazgo 5) → proyecto CFDI-01.
4. **Rol «Finanzas» habilitado** (FIN-02): consulta finanzas y métricas SaaS de EasiAcc en solo lectura
   (`platform.finance.read`); no registra egresos ni administra empresas, planes, cobros o roles. Solo el dueño lo
   asigna o revoca. Soporte y Auditoría siguen reservados.
5. **Monedas**: solo MXN/USD, totales por moneda y **sin tipo de cambio** ni consolidación. Sin cambio de código.

## CFDI-01 — lo que se necesita para empezar (pendiente del propietario)
Diseño acordado en ADR-C05: adaptador a un PAC por API; los certificados (CSD) se cargan en el PAC, nunca en EasiAcc;
la facturación de EasiAcc queda separada de la de cada empresa.
- Elegir PAC (comparar precio por timbre, API, sandbox y soporte de complementos; confirmar precios vigentes con el
  proveedor, no se estiman aquí).
- Datos fiscales del emisor (EasiAcc): RFC, razón social, régimen fiscal, código postal del domicilio fiscal y CSD
  cargado en el PAC.
- Credenciales de sandbox del PAC como secreto del entorno (nunca en el chat ni en el repositorio).
- Definiciones: datos fiscales que se pedirán a cada empresa al suscribirse (RFC, razón social, régimen, CP, uso de
  CFDI), factura global al público en general cuando no los proporcione, y momento de timbrado (al verificarse el pago).
- Cancelación y nota de crédito para reembolsos (consistente con la decisión 2: el acceso no se revoca).
