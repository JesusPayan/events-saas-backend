# Matriz de funcionalidades (Fase 0)

Estados EasiAcc: **IV** implementada y validada (pruebas automatizadas) · **IP** parcial · **IS** implementada sin pruebas suficientes ·
**NI** no implementada · **NA** no aplicable · **PV** pendiente de verificar. GS: ✔ incluido · ➕ complemento de pago · ✖ no documentado ·
? no verificado (ver fuentes en `COMPETITIVE_ANALYSIS.md`). Prioridad P0–P4 y esfuerzo en `GAP_ANALYSIS.md`.

| Funcionalidad | Goodshuffle Pro | EasiAcc Events | Evidencia | Brecha | Prioridad | Complejidad | Dependencias | Sprint |
|---|---|---|---|---|---|---|---|---|
| Clientes y eventos | ✔ | IV | `models/crm.py`, `event.py`; `test_client_isolation`, `test_event_isolation` | — | — | — | — | — |
| Calendario de eventos | ✔ | IP (eventos; sin entregas/personal/ICS) | `pages/events` calendario | Media | P2 | M | LOG-ADV | S7 |
| Inventario por cantidad, categorías, SKU | ✔ | IV | `inventory_item`, `inventory_category`; pruebas de inventario | — | — | — | — | — |
| Detección de conflictos / sobreventa | ✔ | IV | `inventory_reservations`, `inventory_capacity_control` (bloqueo), `test_inventory_reservation_isolation` | — | — | — | — | — |
| Tiempos de preparación/limpieza en disponibilidad | ? | NI | `get_availability` solo usa el rango del evento | Alta | P1 | M | — | S2 |
| Paquetes/kits con reserva de componentes | ✔ (paquetes en web/cotización) | IP (paquete = oferta del catálogo, sin componentes) | `catalog_offers.pricing_mode`, WEB-01 `is_package` | Alta | P1 | L | Reservas | S2 |
| Variantes, dimensiones, peso, ubicación física | ? | NI | — | Media | P3 | M | Multi-almacén | S9 |
| Unidades serializadas | ? (Advanced Inventory) | NI | — | Media | P3 | L | QR | S9 |
| Multi-almacén y transferencias | ➕ (Advanced Sales & Marketing, multi-sucursal) | NI | — | Media | P3 | L | — | S9 |
| Movimientos (salida/retorno) y conciliación | ✔ (fulfillment) | IV | `inventory_movement` (dispatch/return), `inventory_reconciliation_audit`, pruebas de seguridad | — | — | — | — | — |
| Daños, incidencias y cargos al cliente | ? | IV | `inventory_incident(_charge)`, `test_inventory_charges_security` | Ventaja | — | — | — | — |
| Mantenimiento preventivo/correctivo | ? | NI | — | Media | P3 | M | Incidencias | S9 |
| Códigos de barras / QR de inventario | ➕ Advanced Inventory | NI (QR solo para la página web) | `segno` en WEB-01 | Alta | P2 | M | — | S6 |
| Listas de preparación (pull sheets) | ✔ | IP (órdenes logísticas con cantidad requerida/preparada; sin PDF/agrupación) | `logistics_order_item.quantity_prepared` | Alta | P1 | S | — | S3 |
| Despacho: vehículos, conductores, rutas | ➕ Dispatch (IA auto-ruteo) | NI (estado de entrega sin vehículo/ruta) | `logistics_order` (dispatched/delivered) | Alta | P2 | L | Personal | S7 |
| Comprobante de entrega (foto, receptor) | ? (SMS de confirmación) | IP (notas y usuario de entrega) | `delivered_by`, `delivery_notes` | Media | P2 | M | Almacenamiento de imágenes | S7 |
| Personal y cuadrillas | ✖ (reportado como débil) | NI | — | Oportunidad | P3 | L | Calendario | S8 |
| Subarrendamiento | ? | IP (red entre organizaciones con costo y precio de venta) | NET-01 `catalog_service.build_network_item` | Media | P3 | M | Proveedores | S9 |
| Proveedores y órdenes de compra | ? | IP (proveedores internos y portal; sin OC/CxP) | `providers`, `provider.items` | Media | P3 | M | FIN-ADV | S9 |
| Cotizaciones con partidas mixtas e impuestos | ✔ | IV | `quote_calculator`, `test_quote_calculator`, CAT-01 | — | — | — | — | — |
| PDF de cotización | ✔ | IV | `GET /quotes/<id>/pdf` | — | — | — | — | — |
| Versiones de cotización | ? | IS (modelo `quote_versions` sin UI de comparación) | `models/quote_version.py` | Media | P2 | M | — | S4 |
| Plantillas de cotización, opcionales, alternativos | ? | NI | — | Media | P2 | M | — | S4 |
| Edición de cotizaciones emitidas | ✔ | NI (excluido en releases previos) | — | Alta | P1 | M | Versiones | S4 |
| Cotización interactiva por enlace (aceptar/pedir cambios) | ✔ | NI | — | Alta | P1 | M | Portal | S4 |
| Contratos con firma electrónica | ✔ | IV (OTP por correo, hash SHA-256, constancia, versiones PDF) | `contract_signature*`, `test_contract_document_integrity` | Ventaja | — | — | — | — |
| Plantillas/cláusulas de contrato | ? | IP (términos en contrato; sin plantillas variables) | `contract.terms_conditions` | Media | P2 | M | — | S5 |
| Pagos del cliente final en línea | ✔ (Stripe, transferencia instantánea) | NI (pagos de contrato se registran manualmente) | `contract_payment_service` | **Crítica** | P1 | L | Modelo legal de cobro por empresa | S5 |
| Calendarios de pago y recordatorios | ✔ | NI | — | Alta | P1 | M | Pagos, notificaciones | S5 |
| Recibos de pago | ? | IV | `payment_receipt_service`, `test_payment_receipt_pdf` | — | — | — | — | — |
| Facturación CFDI 4.0 | ✖ | NI | — | Oportunidad MX | P2 | L | PAC, datos fiscales | S6 |
| Suscripción SaaS y cobros recurrentes (EasiAcc) | NA | IP (MP sandbox OK; webhook y producción sin evidencia) | `mercadopago_service`, 96 pruebas de facturación | Crítica (P0) | P0 | S | Credenciales | S1 |
| CRM / pipeline de prospectos | ✔ (CRM básico; reseñas lo ven limitado) | IP (prospectos web con estados, actividades y conversión; sin Kanban/probabilidad/valor) | WEB-01 `web_leads`, `website_crm_service` | Media | P1 | M | WEB-01 | S3 |
| Automatización de seguimiento | ✔ (recordatorios) | IP (recordatorios de solicitudes web) | WEB-01 `queue_reminders` | Media | P2 | M | Comunicaciones | S5 |
| WhatsApp Business API | ✖ (SMS) | NI (enlaces wa.me manuales) | WEB-01 | Oportunidad MX | P3 | M | Meta, costos | S8 |
| Sitio web alojado por empresa | ✖ (no aloja) | IV en PR (WEB-01) | PR backend #60 / frontend #39, 16 pruebas | Ventaja | — | — | Merge | S1 |
| Widget para sitios externos | ➕ Website Integration | NI | — | Media | P2 | M | WEB-01 | S6 |
| Lista de deseos → solicitud de cotización | ✔ | IV en PR (WEB-01: productos y cantidades) | WEB-01 | — | — | — | — | — |
| Portal de clientes | ✖ / ? | NI | — | Media | P2 | L | Cotización interactiva, pagos | S5 |
| Finanzas: ingresos/egresos, flujo neto | ✔ (reportes financieros) | IV | FIN-01, 14 pruebas | Ventaja | — | — | — | — |
| Rentabilidad por evento | ? | NI | — | Alta | P1 | M | Costos por evento | S6 |
| Rentabilidad de inventario (ROI, utilización) | ? | NI | — | Media | P2 | M | Movimientos | S6 |
| Integración contable | ➕ QuickBooks | NI | — | Baja en MX | P3 | M | CFDI | S10 |
| Reportes y exportación | ✔ | IP (reportes de inventario CSV/Excel; finanzas CSV) | `inventory_report_export`, FIN-01 CSV | Media | P2 | M | — | S7 |
| Roles y permisos | ✔ | IV | ROLES-01, `test_roles_catalog` | — | — | — | — | — |
| Módulos/planes por empresa | ✔ (planes y complementos) | IV | MOD-01, `test_mod01_modules` | — | — | — | — | — |
| Aislamiento multiempresa | NA | IV | 8+ archivos `test_*isolation*`/security | — | — | — | — | — |
| Búsqueda con IA | ✔ beta | NI | — | Baja | P4 | M | Costos de IA | S10 |
| App móvil / PWA | ✔ app móvil (fulfillment) | IP (responsive; sin PWA/escaneo) | `site.webmanifest`, sin service worker | Media | P2 | M | QR | S6 |
| Red entre organizaciones | ✖ | IV | NET-01, `test_shared_catalog` | Ventaja | — | — | — | — |
| Español, MXN, Mercado Pago | ✖ | IV | Toda la interfaz | Ventaja | — | — | — | — |
| Panel de plataforma (empresas, finanzas, roles) | NA | IV | ROLES-01, FIN-01, TEN-ADM | — | — | — | — | — |
| Métricas SaaS (MRR, churn) | NA | NI | — | Media | P2 | S | FIN-01 | S3 |
