# EasiAcc Web — Pruebas y evidencias (2026-12-01)

| Suite | Resultado |
|---|---|
| Backend `pytest` completo (MySQL + API en :5001) | **459 passed** (antes 443; 16 nuevas en `tests/test_web01_website.py`) |
| Frontend `npm test` | **35 pass** (5 nuevas en `tests/website.test.mjs`) |
| `ng build` | Compila sin errores (solo la advertencia CSS conocida) |
| `pip-audit` | Sin vulnerabilidades conocidas |
| Migración `c10000000001` | upgrade → downgrade → upgrade en base de pruebas; upgrade en desarrollo |

Ajustes a pruebas existentes: `test_billing_catalog_seed.py` (24 derechos en vez de 21 por el nuevo derecho `website`)
y `test_fin01_finance.py` («hoy» calculado en la zona de las empresas, no en UTC; fallaba cerca de medianoche UTC).

## Escenarios automatizados
Empresa Premium crea y publica; sin plan no configura ni publica; publicación y despublicación; unicidad y reglas del
slug; acceso público sin autenticación; escape de contenido y lista blanca de campos; productos privados no visibles;
catálogo sin cruce de empresas; carga segura de imágenes (contenido real, metadatos, cuota, en uso); solicitud con folio,
prospecto, notificación y correos sin reservar inventario ni crear eventos; duplicados; validaciones (aviso, contacto,
fecha, cantidades, producto no disponible); manipulación de precios y de `tenant_id`; token, campo trampa y envío
demasiado rápido; formulario HTML sin JavaScript; límite de tasa; CRM (estados, motivo de pérdida, responsable,
actividades, búsqueda) y aislamiento; convertir en cliente sin duplicar y cotización con el flujo existente; analítica;
vencimiento de suscripción (suspende, conserva, reactiva); suspensión y acceso especial de plataforma con límites por rol;
notificaciones con reintento y recordatorios idempotentes; vista previa, QR, sitemap, robots y host dedicado.

## Navegador (Playwright, servidores locales, base de desarrollo)
Acceso especial a Eventos Luna → configuración (marca, colores, logo, portada, textos, contacto, SEO, aviso) → catálogo
(4 productos con fotos) y FAQ → galería → publicar → página pública sin sesión con UTM de Instagram → solicitud enviada
(folio `SOL-WEB-2026-000001`) → móvil 390 px sin desplazamiento horizontal → solicitudes → detalle con disponibilidad →
llamada registrada → cotización precargada y guardada (`/quotes/4`) → notificación en la campana → panel de plataforma.
Sin errores de API, JavaScript ni de consola.

## No ejecutado
Despliegue del host `eventos.easiacc.com` (requiere DNS y autorización), Turnstile real (requiere claves), envío real de
correo por Brevo desde este entorno, pruebas de carga y revisión con lector de pantalla.
