# EasiAcc Web — Seguridad y protección de datos

## Modelo de amenazas (superficie pública)

| Amenaza | Control implementado | Prueba |
|---|---|---|
| Acceso cruzado entre empresas / IDOR | Empresa resuelta solo por slug (público) o por sesión+membresía (admin); toda consulta filtra `tenant_id`; un `tenant_id` del visitante se ignora | `test_duplicates_validation_and_price_or_tenant_manipulation`, `test_crm_flow_status_activities_and_isolation`, `test_catalog_reuses_offers_and_inventory_without_crossing_companies` |
| Manipulación de precios | El formulario no acepta precios; partidas solo `id`+`quantity` de productos publicados y cotizables; la cotización la calcula el motor actual | ídem (`items[].price` → 422) |
| Exposición de datos internos | API y HTML con lista blanca de campos: sin costos, márgenes, proveedores, existencias ni IDs internos de oferta/inventario | `test_public_page_escapes_content_and_exposes_only_public_fields` |
| XSS | Jinja con autoescape; no se acepta HTML; JSON-LD con `</` escapado; URLs de redes y mapas validadas (https y dominios permitidos); CSP estricta (`default-src 'none'`, scripts solo propios) | ídem, `test_slug_rules_and_content_validation` |
| Spam / bots | Token firmado con antigüedad mínima, campo trampa, límite por IP (`5/min;20/h`) y por empresa (`200/día`), duplicados en 10 min, Turnstile opcional | `test_anti_spam_token_honeypot_and_html_form_without_javascript`, `test_rate_limit_on_public_requests` |
| Archivos maliciosos | Pillow valida el contenido real (JPEG/PNG/WebP), límite de píxeles (bombas de descompresión), 8 MB; se recodifica a WebP sin metadatos; nombres aleatorios; servidos solo con patrón `[hex32]_(lg|md|sm).webp` | `test_image_upload_validates_content_strips_metadata_and_enforces_quota` |
| Consumo excesivo | Cuotas por empresa (150 MB / 80 imágenes), paginación, límites de longitud en todos los campos, límites de tasa en páginas | ídem |
| Enumeración | Página 404 genérica para inexistente, borrador o suspendida (`noindex`) | `test_premium_company_creates…` |
| CSRF | Formulario público sin sesión ni cookies (no hay credenciales que abusar) y token firmado por página; la API administrativa usa Bearer (no cookies) | — |
| Clickjacking | `frame-ancestors 'none'` y `X-Frame-Options: DENY`; vista previa en iframe `sandbox` sin scripts | — |
| Acceso sin plan | Derecho `website` validado en el servidor en cada escritura y en la página pública (falla cerrado) | `test_company_without_premium_cannot_configure_or_publish`, `test_expired_subscription…` |
| Pérdida de solicitudes | La solicitud se confirma antes de enviar correos; fallos de correo quedan en `notification_deliveries` con reintentos | `test_notifications_inbox_retries_and_reminders` |

## Datos personales

- El visitante acepta el **aviso de privacidad de la empresa** (responsable de sus prospectos); se guarda la fecha y
  el hash del texto aceptado. EasiAcc actúa como encargado; su propio aviso no sustituye al de la empresa.
- Las comunicaciones promocionales requieren una casilla aparte (opcional) con fecha de consentimiento.
- No se guardan IP ni agente de usuario de los visitantes; las estadísticas son conteos diarios sin cookies.
- Correos y teléfonos se normalizan solo para evitar duplicados dentro de la misma empresa.
- Retención: los prospectos permanecen mientras exista la empresa; la eliminación o anonimización a petición del
  titular (derechos ARCO) debe atenderla la empresa — pendiente de una herramienta dedicada (fase 2).
- **No afirmamos cumplimiento legal**: los textos deben revisarlos un profesional (LFPDPPP).

## Auditoría

`website.updated`, `website.published`, `website.unpublished`, `website.media_uploaded`, `website.media_deleted`,
`website.catalog_item_added`, `website.catalog_item_removed`, `website.platform_suspended`,
`website.platform_reactivated`, `website.access_granted`, `website.access_revoked` (con actor y `correlation_id`).
Las actividades comerciales de cada solicitud quedan en `web_lead_activities`.
