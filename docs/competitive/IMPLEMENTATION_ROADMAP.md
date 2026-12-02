# Roadmap priorizado (Fase 0)

Versión real: **v1.4.1** publicada (backend y frontend); `development` + **WEB-01 en PR** (backend #60, frontend #39).
Las horas incluyen desarrollo, pruebas y documentación (estimaciones ±30 %, sin revisión de código del dueño).

| Sprint | Iniciativas | Horas | Release propuesta | Entregable verificable |
|---|---|---|---|---|
| S1 | STAB-01: merge WEB-01, prueba Mercado Pago sandbox de punta a punta (con tus credenciales), webhook, restauración en servidor, monitoreo externo; métricas SaaS (PLATFORM-ADV-01) | 18–28 | v1.5.0 (WEB-01) | Evidencias de cobro/webhook/restauración; WEB-01 en master |
| S2 | INV-ADV-01 Paquetes con componentes + INV-ADV-02 Disponibilidad con tiempos y reservas temporales | 60–80 | v1.6.0 | Paquete reserva componentes sin sobreventa (prueba concurrente) |
| S3 | LOG-ADV-01 Listas de preparación/carga + SALES-ADV-01 Pipeline Kanban | 40–55 | v1.7.0 | PDF de preparación por evento; Kanban con valor y probabilidad |
| S4 | SALES-ADV-02 Edición/versiones/plantillas + CUSTOMER-PORTAL-01 Cotización interactiva | 55–75 | v1.8.0 | Cliente acepta o pide cambios por enlace seguro |
| S5 | PAY-01 Cobro con Mercado Pago de cada empresa + calendario de pagos y recordatorios (tras definición legal) + plantillas de contrato | 55–75 | v1.9.0 | Pago real sandbox de un cliente final conciliado |
| S6 | FIN-ADV-01 Rentabilidad por evento/inventario + FISCAL-01 CFDI (PAC) + widget externo | 90–120 | v1.10.0 | Factura timbrada en ambiente de pruebas del PAC |
| S7 | LOG-ADV-02 Vehículos/rutas/comprobantes + CAL-ADV + reportes | 70–95 | v1.11.0 | Ruta con paradas y comprobante con foto |
| S8+ | QR/PWA, personal, proveedores/OC, multi-almacén, WhatsApp, contabilidad, IA | 250+ | v2.x | Según demanda real |

## Calendario estimado (S1–S7, 390–530 h)
| Dedicación | Duración |
|---|---|
| 10 h/semana | 39–53 semanas |
| 20 h/semana | 20–27 semanas |
| 30 h/semana | 13–18 semanas |

## Dependencias
STAB-01 → todo. INV-ADV-01 → INV-ADV-02 → LOG-ADV-01. SALES-ADV-02 → CUSTOMER-PORTAL-01 → PAY-01. FIN-ADV-01 requiere costos
(personal/transporte/proveedores) → mejor tras LOG-ADV-02/SUPPLIER. FISCAL-01 requiere datos fiscales por empresa y PAC contratado.

## Primer sprint recomendado
**S1 (estabilización)** porque sin cobros verificados no conviene vender, y es corto. **Primer sprint de desarrollo: S2
(paquetes + disponibilidad)**: es el núcleo del negocio de renta, la brecha más visible frente a Goodshuffle Pro y la base
de cotizaciones, catálogo web y listas de preparación.
