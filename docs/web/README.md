# EasiAcc Web (WEB-01) — Página web, catálogo digital y solicitudes de cotización

Módulo Premium de EasiAcc Events: cada empresa con el plan **Empresarial** (o con acceso especial de la
plataforma) tiene su página pública, su catálogo digital y un formulario de cotización conectado a su CRM
y al flujo de cotizaciones existente.

| Documento | Contenido |
|---|---|
| Este archivo | Diagnóstico, arquitectura, componentes, flujo comercial, modelo de datos, URLs y API |
| [SEGURIDAD.md](SEGURIDAD.md) | Análisis de amenazas y controles |
| [OPERACION.md](OPERACION.md) | Variables de entorno, DNS/Caddy, cron, migración, despliegue y rollback |
| [MANUALES.md](MANUALES.md) | Manual de usuario (empresa) y de administración (plataforma) |
| [COSTOS-Y-PROPUESTA.md](COSTOS-Y-PROPUESTA.md) | Costos, escenarios, límites y propuesta comercial |
| [PRUEBAS.md](PRUEBAS.md) | Plan y evidencias de pruebas |

## 1. Diagnóstico (WEB-00)

Reutilizado: catálogo de ofertas (CAT-01), inventario y disponibilidad (`inventory_reservations.get_availability`),
cotizaciones (`POST /quotes`, cálculo en backend), clientes, eventos, derechos por plan (`BillingPlanEntitlement`,
`entitlements_service`), auditoría (`record_audit`), correo (`email_service`), Pillow, volumen `uploads` (respaldado),
`flask-limiter` con Redis, Caddy con TLS automático y nginx del frontend.

No existía: página pública por empresa, prospectos/CRM, notificaciones dentro de la aplicación, imágenes de catálogo.

Decisiones: páginas generadas en el servidor con Jinja (no Angular SSR); host público dedicado
(`eventos.easiacc.com/<slug>`) con respaldo `/e/<slug>` en cualquier host; derecho `website` solo en Empresarial
(sin cambiar precios); Turnstile opcional; testimonios, consulta pública de disponibilidad, dominios propios,
WhatsApp API e IA fuera del MVP.

## 2. Componentes

```mermaid
flowchart LR
  V[Visitante] -->|HTTPS| C[Caddy]
  C -->|eventos.easiacc.com| B[Flask backend]
  C -->|app / demo| N[nginx + Angular]
  N -->|/api, /e/, /web-media/, /web-assets/| B
  B --> DB[(MySQL)]
  B --> U[(Volumen uploads/web)]
  B --> R[(Redis: límites)]
  B --> M[SMTP Brevo]
  A[Empresa en EasiAcc] --> N
```

- `app/api/public_site.py`: páginas HTML (Jinja), formulario sin JavaScript, imágenes, sitemap, robots, API pública JSON.
- `app/api/website.py`: administración (empresa), notificaciones y panel de plataforma.
- `app/services/website_service.py`: acceso Premium, contenido, publicación, imágenes, catálogo, solicitudes,
  notificaciones, estadísticas. `website_crm_service.py`: prospectos, seguimiento y paso a cotización.
- `app/templates/website/classic.html` + `app/web_assets/site.{css,js}`: plantilla «Clásica» configurable.
- Frontend: `pages/website/*` (Resumen, Configuración y diseño, Catálogo y paquetes, Galería, Solicitudes),
  `pages/platform/platform-websites`, campana de notificaciones y precarga de `pages/quotes/quote-form`.

## 3. Flujo comercial

```mermaid
sequenceDiagram
  participant V as Visitante
  participant P as Página pública
  participant E as Empresa (EasiAcc)
  V->>P: Visita /e/<slug> (QR, redes, Google)
  V->>P: Envía solicitud (token firmado + aviso de privacidad)
  P->>E: Solicitud SOL-WEB-AAAA-000001 + prospecto + notificación + correos
  Note over P: No reserva inventario, no bloquea fechas, no crea eventos ni contratos
  E->>E: Contacta (WhatsApp/llamada), registra seguimiento
  E->>E: Liga o crea cliente (acción explícita)
  E->>E: Generar cotización → formulario existente precargado (evento en borrador)
  E->>E: Cotización → aceptación → contrato → pagos (flujo actual)
```

## 4. Modelo de datos (migración `c10000000001`, aditiva)

```mermaid
erDiagram
  tenants ||--o| websites : tiene
  tenants ||--o{ website_media : sube
  tenants ||--o{ website_catalog_items : publica
  catalog_offers ||--o| website_catalog_items : "referencia (opcional)"
  inventory_items ||--o| website_catalog_items : "referencia (opcional)"
  tenants ||--o{ website_faqs : tiene
  tenants ||--o{ web_leads : recibe
  web_leads ||--o{ web_quote_requests : envía
  web_quote_requests ||--o{ web_quote_request_items : incluye
  web_quote_requests ||--o{ web_lead_activities : registra
  web_quote_requests }o--o| clients : "liga"
  web_quote_requests }o--o| events : "evento en borrador"
  web_quote_requests }o--o| quotes : "cotización"
  users ||--o{ tenant_notifications : recibe
  tenants ||--o{ notification_deliveries : envía
  tenants ||--o{ website_daily_stats : agrega
```

Restricciones: slug único global; una página por empresa; partida web referencia exactamente una oferta **o** un
artículo de la misma empresa (único por fuente); folio único por empresa (serializado con bloqueo de fila);
prospecto único por correo normalizado y búsqueda por teléfono normalizado; notificación única por usuario y clave;
correo único por clave (idempotencia).

## 5. URLs públicas

| Entorno | URL |
|---|---|
| Producción (recomendado) | `https://eventos.easiacc.com/<slug>` (`WEBSITE_PUBLIC_HOST`, bloque Caddy) |
| Cualquier host (demo, dominio principal) | `https://demo.easiacc.com/e/<slug>` |
| Sitemap | `https://eventos.easiacc.com/sitemap.xml` o `/e-sitemap.xml` |

Borradores, páginas suspendidas (plan o plataforma) y empresas inactivas responden `404` con `X-Robots-Tag: noindex`
y una página genérica (no revela el motivo).

## 6. API

Documentada en `openapi.json` (etiquetas «EasiAcc Web», «EasiAcc Web (público)» y «Plataforma»). Resumen:

- Empresa (`X-Tenant-ID`): `GET/PATCH /website`, `POST /website/publish|unpublish`, `GET /website/preview`,
  `GET /website/qr.png|svg`, `GET/POST /website/media`, `PATCH/DELETE /website/media/<id>`,
  `GET/POST /website/catalog`, `PATCH/DELETE /website/catalog/<id>`, `GET/POST /website/faqs`, `PATCH/DELETE /website/faqs/<id>`,
  `GET /website/analytics`, `GET /website/quote-requests`, `GET/PATCH /website/quote-requests/<id>`,
  `POST …/activities`, `POST …/convert-to-client`, `POST …/quote-draft`, `GET /notifications`, `POST /notifications/<id>/read|read-all`.
- Público: `GET /api/v1/public/websites/<slug>`, `GET …/catalog`, `POST …/quote-requests`; HTML `GET /e/<slug>`, `POST /e/<slug>/solicitud`.
- Plataforma: `GET /platform/websites`, `POST /platform/websites/<tenant>/suspend|reactivate|grant|revoke-grant`.

Permisos: `website.manage` (owner, admin) y `website.requests` (owner, admin, staff). Configurar, subir imágenes
y publicar exigen además el acceso Premium vigente; consultar y atender solicitudes existentes siempre está permitido.
