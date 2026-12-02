# Migración y rollback v1.5.0 (S1–S3 del roadmap competitivo)

Cuatro migraciones **aditivas**, en orden: `c09000000001` → `c10000000001` → `c11000000001` → `c12000000001` →
`c13000000001`.

| Revisión | Hito | Cambios |
|---|---|---|
| `c10000000001` | WEB-01 | Tablas de página web, catálogo público, prospectos, solicitudes, actividades, notificaciones y estadísticas; derecho de plan `website` (Empresarial) y permisos `website.manage`/`website.requests`. |
| `c11000000001` | INV-ADV-01/02 | `inventory_items.prep_minutes`/`cleanup_minutes` (0), `inventory_reservations.expires_at` (NULL) y tablas `inventory_bundles`, `inventory_bundle_items`, `inventory_bundle_reservations` (vacías). |
| `c12000000001` | INV-ADV-03 | `quote_items.bundle_id` (NULL) con llave foránea por empresa y regla «kit = partida custom». |
| `c13000000001` | SALES-ADV-01 | `web_quote_requests.origin` ('web'), `title`, `estimated_value`, `probability` (NULL); `privacy_accepted_at` admite NULL. |

```bash
flask db upgrade          # c09000000001 → c13000000001
```
Verificación: `flask db current` → `c13000000001 (head)`; los artículos existentes tienen tiempos en 0 (su
disponibilidad no cambia) y las reservas existentes siguen confirmadas.

**Probado** cada migración con upgrade → downgrade → upgrade en la base de pruebas (MySQL 8) y la suite completa
(474 pruebas). **No ejecutado en producción.**

## Tareas programadas nuevas (`deploy/scripts/crontab.example`)
- `python -m scripts.expire_inventory_holds` cada 15 min (solo limpieza de apartados vencidos).
- Comandos `flask website …` de WEB-01 (notificaciones y recordatorios), según `docs/web/`.

## Orden de despliegue
1. Respaldo de la base de datos (y prueba de restauración).
2. Backend v1.5.0 (incluye las migraciones). Los contratos de API existentes no cambian; solo se agregan campos y rutas.
3. Frontend v1.5.0.

## Rollback
- `flask db downgrade c09000000001` y desplegar v1.4.1.
- **Pérdida de datos:** páginas web, solicitudes, prospectos y notificaciones (WEB-01); kits, sus reservas, tiempos y
  apartados (los apartados pendientes desaparecen); kits en cotizaciones; valor, probabilidad y título de las
  oportunidades y las oportunidades manuales quedan con `privacy_accepted_at` = fecha de alta. Exportar antes lo
  que se quiera conservar. Las reservas por artículo creadas desde kits se conservan.
