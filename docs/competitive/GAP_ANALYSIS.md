# Análisis de brechas y priorización (Fase 0)

## Método
RICE adaptado: **Score = (Alcance × Impacto × Confianza) / Esfuerzo**.
- Alcance (1–5): % de empresas objetivo que lo usarían cada mes (5 = casi todas).
- Impacto (0.5–3): efecto en adquisición, conversión, retención o reducción de errores/pérdidas.
- Confianza (0.5–1): evidencia de demanda (competidor + necesidad local + comentarios de clientes; **no hay datos de clientes reales todavía**, por eso la confianza máxima usada es 0.8).
- Esfuerzo: semanas-persona (20 h = 1).
Supuestos documentados por fila; reestimar con retroalimentación de los primeros clientes.

## Brechas priorizadas

| # | Iniciativa | Brecha que cierra | A | I | C | E | Score | Prioridad | Justificación comercial |
|---|---|---|---|---|---|---|---|---|---|
| 1 | STAB-01 Estabilización | MP en producción sin evidencia, webhook, restauración, monitoreo, merge WEB-01 | 5 | 3 | 0.8 | 0.8 | 15.0 | **P0** | Sin cobro confiable no hay negocio |
| 2 | INV-ADV-01 Paquetes/kits con reserva de componentes | Paquetes sin componentes | 4 | 3 | 0.8 | 2.0 | 4.8 | **P1** | Núcleo de renta de mobiliario; evita sobreventa al vender paquetes |
| 3 | INV-ADV-02 Disponibilidad con tiempos y reservas temporales | Sin tiempos de preparación/limpieza; sin apartados con vencimiento | 4 | 2 | 0.8 | 1.5 | 4.3 | **P1** | Evita conflictos reales entre eventos consecutivos |
| 4 | LOG-ADV-01 Listas de preparación y carga (PDF) | Pull sheets | 4 | 2 | 0.8 | 0.9 | 7.1 | **P1** | Reduce errores de carga; muy visible en demos |
| 5 | SALES-ADV-02 Edición, versiones, plantillas y duplicado de cotizaciones | Cotizaciones no editables | 5 | 2 | 0.8 | 1.8 | 4.4 | **P1** | Hoy obliga a rehacer cotizaciones |
| 6 | CUSTOMER-PORTAL-01 Cotización interactiva por enlace | Aceptar/pedir cambios en línea | 4 | 2 | 0.7 | 1.5 | 3.7 | **P1** | Acelera el cierre |
| 7 | PAY-01 Cobro a clientes finales (MP de cada empresa) + calendario de pagos + recordatorios | Pagos manuales | 4 | 3 | 0.6 | 2.5 | 2.9 | **P1** (requiere definición legal) | Cobrar a tiempo; GS lo resuelve con Stripe |
| 8 | SALES-ADV-01 Pipeline CRM (Kanban, valor, probabilidad, tareas) | CRM solo para solicitudes web | 3 | 2 | 0.7 | 1.5 | 2.8 | **P1** | Extiende WEB-01 a todos los orígenes |
| 9 | FIN-ADV-01 Rentabilidad por evento | Sin costos por evento | 3 | 2 | 0.7 | 1.8 | 2.3 | **P1** | Diferenciador frente a GS en mercado MX |
| 10 | PLATFORM-ADV-01 Métricas SaaS (MRR, churn, ARPU) | Sin métricas | 1 | 2 | 0.8 | 0.6 | 2.7 | **P2** | Decisiones del negocio EasiAcc |
| 11 | FISCAL-01 CFDI 4.0 vía PAC | Sin facturación | 4 | 3 | 0.6 | 3.0 | 2.4 | **P2** | Barrera de entrada local; costo variable por timbre |
| 12 | INV-ADV-03 QR/código de barras + PWA de escaneo | Sin escaneo | 3 | 2 | 0.7 | 2.2 | 1.9 | **P2** | Paridad con Advanced Inventory |
| 13 | WEB-CATALOG-02 Widget para sitios externos | Integración web | 2 | 2 | 0.7 | 1.0 | 2.8 | **P2** | Empresas con sitio propio |
| 14 | LOG-ADV-02 Vehículos, rutas manuales con mapa, comprobante con fotos | Dispatch | 3 | 2 | 0.6 | 3.0 | 1.2 | **P2** | Paridad parcial con Dispatch (sin auto-ruteo) |
| 15 | CAL-ADV-01 Calendario operativo + ICS | Calendario solo de eventos | 3 | 1 | 0.7 | 1.2 | 1.8 | **P2** | — |
| 16 | TEAM-ADV-01 Personal y cuadrillas | Sin personal | 2 | 2 | 0.6 | 2.5 | 1.0 | **P3** | Oportunidad (GS débil), demanda por validar |
| 17 | SUPPLIER-ADV-01 OC, CxP, subarrendamiento externo | Compras | 2 | 1 | 0.6 | 2.5 | 0.5 | **P3** | NET-01 cubre parte |
| 18 | INV-ADV-04 Multi-almacén, serializados, mantenimiento | Inventario avanzado | 2 | 1 | 0.6 | 4.0 | 0.3 | **P3** | Para empresas medianas |
| 19 | COMM-ADV-01 WhatsApp Business API | Canal | 3 | 1 | 0.5 | 2.0 | 0.8 | **P3** | Costo variable por conversación |
| 20 | Integración contable (CONTPAQi/Alegra/QuickBooks) | Contabilidad | 1 | 1 | 0.5 | 2.0 | 0.3 | **P4** | Primero exportaciones estándar |
| 21 | AI-ADV (búsqueda, borradores) | IA | 2 | 1 | 0.5 | 2.0 | 0.5 | **P4** | Costo variable; asistente, no autoridad |
| 22 | Auto-ruteo / optimización de rutas | Rutas | 1 | 1 | 0.5 | 3.0 | 0.2 | **P4** | Requiere datos operativos |

## Funcionalidades existentes que NO deben duplicarse
`clients`, `events`, `quotes`/`quote_items`/`quote_versions`/`quote_status_history`, `contracts` + firma (`contract_signature*`),
`contract_payments` + recibos, `inventory_items`/`categories`/`reservations`/`movements`/`incidents`/`charges`/`replenishments`/
capacidad, `logistics_orders`, `catalog_offers`/`providers`/red (NET-01), módulos (MOD-01), finanzas (FIN-01), estado de
empresas (TEN-ADM), roles de plataforma y auditoría (ROLES-01), página web, prospectos, notificaciones y
`notification_deliveries` (WEB-01), suscripciones Mercado Pago (BILL-03).

## Riesgos técnicos
1. **Cobro a clientes finales**: no mezclar con la cuenta de EasiAcc; requiere modelo legal/fiscal (cada empresa con su
   cuenta de Mercado Pago) y almacenamiento cifrado de credenciales.
2. **Concurrencia de reservas con paquetes**: reservar componentes en una transacción con bloqueo por artículo (ya existe el patrón en `inventory_capacity_control`).
3. **Trabajos en segundo plano**: hoy cron + tablas (patrón `notification_deliveries`); con varias instancias hace falta bloqueo (MySQL `GET_LOCK` o `SELECT … FOR UPDATE SKIP LOCKED`).
4. **Almacenamiento de imágenes** (evidencias, fotos): volumen local hasta ~100 empresas; luego Object Storage.
5. **CFDI**: credenciales fiscales (CSD) solo en el PAC; validar reglas vigentes del SAT.
6. **Deuda**: varias tablas antiguas con PK sin variante SQLite; cobertura e2e del frontend limitada a pruebas estáticas.
