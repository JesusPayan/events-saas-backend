# Análisis competitivo — EasiAcc Events vs Goodshuffle Pro (Fase 0, 2026-12-01)

## Método y limitaciones
- **Fuentes de Goodshuffle Pro (GS):** el dominio `pro.goodshuffle.com` **no es accesible desde el entorno de desarrollo**
  (bloqueo de red). La información proviene de búsqueda web: resultados que citan su página de precios, su calculadora
  de precios, su blog de novedades (mayo, agosto y septiembre de 2026), su centro de ayuda y sitios de reseñas (Capterra,
  Software Advice, GetApp, SpotSaaS). Todo dato de GS se marca con su confiabilidad: **[V]** vendedor (blog/ayuda/precios
  citados), **[3]** tercero (reseña/comparativa), **[?]** no verificado. **Antes de publicar cualquier comparación comercial,
  validar en el sitio oficial** (agregar `pro.goodshuffle.com` y `help.goodshuffle.com` a la red permitida).
- **EasiAcc Events:** se verificó el código de ambos repositorios (`development` + PR abiertos de WEB-01). Ver evidencias en
  `FEATURE_MATRIX.md`.

## Goodshuffle Pro — oferta pública (resumen)
| Área | Hallazgo | Fuente |
|---|---|---|
| Planes | Lite desde **39 USD/mes**; Standard **99 USD/mes** (algunas reseñas citan 139 USD, posiblemente desactualizado); prueba gratis | [V] pricing; [3] Capterra/SpotSaaS |
| Incluido en Lite | Proyectos, cotizaciones y contratos ilimitados; inventario ilimitado; **detección de conflictos** (doble reserva); chat 24/7 | [V] pricing |
| Usuarios adicionales | Se cobran aparte (p. ej. +195 USD/mes por 5 usuarios en Lite) | [3] |
| Cotización → contrato → pago | Un solo enlace con **firma electrónica y pago en línea**, calendarios de pago y recordatorios | [3] |
| Pagos | Stripe; **pagos bancarios instantáneos** (mayo 2026) | [V] blog |
| Inventario avanzado (complemento) | **Códigos de barras y escaneo**, sobre «Fulfillment» móvil; ≈ 7–9 USD/usuario/mes | [V] ayuda |
| Fulfillment | **Pull sheets digitales** (listas de preparación) | [3] |
| Dispatch (complemento) | Rutas de entrega, conductores y cuadrillas, **auto-ruteo con IA**, cobro por vehículo; confirmaciones por SMS | [3] / [V] blog |
| Integración web (complemento) | Widgets de inventario, servicios y paquetes en WordPress/Squarespace/Wix/Webflow; **lista de deseos → cotización**; **no aloja el sitio** | [3]; ≈ 79–89 USD/mes [V] calculadora |
| QuickBooks Online (complemento) | Sincroniza contratos y pagos; ≈ 39–49 USD/mes | [V] calculadora |
| Advanced Sales & Marketing | Multi-marca / multi-sucursal; prueba 30 días | [V] ayuda |
| IA | **Búsqueda con IA** de inventario (beta mayo 2026, más rápida sept. 2026) | [V] blog |
| Personal | Programación de personal reportada como **débil** por usuarios | [3] Capterra |
| Portal de clientes | No se encontró un portal con inicio de sesión; el cliente interactúa por enlaces | [3] / [?] |
| Mercado | EE. UU.; inglés; USD; QuickBooks/Stripe. **Sin CFDI, Mercado Pago ni español** documentados | [3] / [?] |

## Posicionamiento de EasiAcc Events (verificado en código)
**Fortalezas propias** que GS no documenta: español y MXN nativos; Mercado Pago; **página web alojada por empresa**
(WEB-01, en PR); **red entre organizaciones** (catálogo compartido entre proveedores, NET-01); módulos por giro
(MOD-01); finanzas de la empresa y de la plataforma (FIN-01); firma de contratos con OTP, hash SHA-256 y constancia PDF;
cargos por daños con autorización; alertas de capacidad y reposiciones.

**Brechas principales frente a GS** (detalle en `GAP_ANALYSIS.md`): paquetes/kits con reserva de componentes; tiempos de
preparación/limpieza en la disponibilidad; cotización interactiva con pago en línea del cliente final; calendarios y
recordatorios de pago; códigos de barras/QR de inventario; listas de preparación; despacho con vehículos y rutas;
pipeline CRM completo; integración contable; widget para sitios externos.

## Oportunidades comerciales (México / LATAM)
1. **CFDI 4.0 vía PAC**: barrera de entrada real para software extranjero; alto valor percibido.
2. **Cobro a clientes finales con Mercado Pago** (y SPEI), usando la cuenta de cada empresa: GS depende de Stripe/EE. UU.
3. **Página web alojada + catálogo + solicitudes** incluida en el plan (GS cobra la integración web aparte y no aloja).
4. **WhatsApp** como canal principal de seguimiento (en México supera al SMS/correo).
5. **Rentabilidad por evento e inventario** en pesos, con costos reales (personal, transporte, proveedores).
6. **Red entre organizaciones**: subarrendar faltantes a otras empresas EasiAcc (base ya existe en NET-01).

## Fuentes
- [Goodshuffle Pro — Event Rental Software Pricing](https://pro.goodshuffle.com/pricing) (citada por los buscadores; no se pudo abrir)
- [Pricing calculator](https://pro.goodshuffle.com/pricing-calculator)
- [New in May '26: AI Search, Instant Bank Payments](https://pro.goodshuffle.com/blog/ai-search-instant-bank-payments-event-rental-software-updates/)
- [New in Sep '26: Advanced Sales & Marketing, Faster AI Search](https://pro.goodshuffle.com/blog/advanced-sales-marketing-ai-search-event-rental-software-updates/)
- [Aug '26 Updates: Inventory Saved Views](https://pro.goodshuffle.com/blog/inventory-saved-views-faster-goodshuffle-pro/)
- [Advanced Inventory Overview and Setup (help)](https://help.goodshuffle.com/en/articles/12979366-advanced-inventory-overview-and-setup)
- [Advanced Sales and Marketing: Overview & Pricing (help)](https://help.goodshuffle.com/en/articles/15354392-advanced-sales-and-marketing-overview-pricing)
- [Capterra — Goodshuffle Pro](https://www.capterra.com/p/167364/Goodshuffle-Pro/) · [Pricing](https://www.capterra.com/p/167364/Goodshuffle-Pro/pricing/) · [Reviews](https://www.capterra.com/p/167364/Goodshuffle-Pro/reviews/)
- [Software Advice](https://www.softwareadvice.com/retail/goodshuffle-profile/) · [GetApp](https://www.getapp.com/industries-software/a/goodshuffle-pro/) · [SpotSaaS](https://www.spotsaas.com/product/goodshuffle-pro)
- [Comparativa (tercero): rentalbookingsoftware.com](https://rentalbookingsoftware.com/goodshuffle-pro-alternative-open-source-rental-software/)
- [Reseña (tercero): emilyfostercreative.com](https://emilyfostercreative.com/goodshuffle-pro-for-event-rental-companies/)
