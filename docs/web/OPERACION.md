# EasiAcc Web — Operación, despliegue y rollback

## Variables de entorno (backend)

| Variable | Ejemplo | Uso |
|---|---|---|
| `WEBSITE_PUBLIC_HOST` | `eventos.easiacc.com` | Host dedicado que sirve `/<slug>`, `robots.txt` y `sitemap.xml`. Vacío = solo `/e/<slug>` |
| `WEBSITE_PUBLIC_BASE_URL` | `https://eventos.easiacc.com` | URL base de canonical, QR y enlaces. Vacío = `FRONTEND_PUBLIC_URL/e` |
| `WEBSITE_STORAGE_MB` / `WEBSITE_MAX_IMAGES` / `WEBSITE_MAX_UPLOAD_MB` | `150` / `80` / `8` | Cuotas por empresa |
| `TURNSTILE_SITE_KEY` / `TURNSTILE_SECRET_KEY` | — | Opcional (Cloudflare Turnstile, gratuito) |
| `RATELIMIT_WEBSITE_REQUEST` | `5 per minute;20 per hour` | Opcional; límite de envíos por IP |

Nueva dependencia: `segno==1.6.6` (QR, puro Python). `pip-audit` sin hallazgos.

## Infraestructura

1. **DNS**: registro `eventos.easiacc.com` → servidor (A/AAAA o CNAME).
2. **Caddy**: definir `WEBSITE_DOMAIN=eventos.easiacc.com` en `env/stack.env` y descomentar el bloque
   `{$WEBSITE_DOMAIN}` del `Caddyfile` (certificado automático; enruta al backend).
3. **nginx del frontend** (ya incluido): `/e/`, `/web-media/`, `/web-assets/` y `/e-sitemap.xml` al backend.
4. **Cron** (`deploy/scripts/crontab.example`): correos pendientes cada 5 min, recordatorios cada hora y limpieza
   semanal de imágenes huérfanas (`flask --app app:create_app website …`).
5. **Imágenes**: carpeta `uploads/web/<tenant>/` dentro del volumen `uploads` (incluido en `backup.sh`).
   Migrar a Object Storage cuando el disco lo requiera (≈ 100+ empresas activas).

**Demo (túnel de Cloudflare en la PC)**: con el proxy de `ng serve` ya funciona `https://demo.easiacc.com/e/<slug>`.
Para el host dedicado en la demo, agrega en el túnel una ruta pública `eventos-demo.easiacc.com` → `HTTP 127.0.0.1:5000`
y define `WEBSITE_PUBLIC_HOST=eventos-demo.easiacc.com`, `WEBSITE_PUBLIC_BASE_URL=https://eventos-demo.easiacc.com`.

## Migración `c10000000001`

```bash
flask --app app:create_app db upgrade
```
Crea 11 tablas vacías, agrega el derecho `website` (1 en Empresarial, 0 en Básico/Profesional; **sin cambiar precios**)
y los permisos `website.manage`/`website.requests` a los roles existentes. Probada upgrade → downgrade → upgrade en
la base de pruebas. **No ejecutada en producción.**

Orden de despliegue: respaldo → backend (migración) → frontend → DNS/Caddy del host público → cron.

## Rollback

- Sin migrar: despublicar no es necesario; basta con quitar el derecho `website` del plan o no habilitar el host.
- Volver a v1.4.x: `flask db downgrade c09000000001` y desplegar la versión anterior. **Elimina** páginas, prospectos,
  solicitudes y notificaciones del módulo (exportarlos antes); las imágenes quedan en disco hasta borrarlas a mano
  (`uploads/web/`). Clientes, eventos y cotizaciones creados desde solicitudes se conservan.
