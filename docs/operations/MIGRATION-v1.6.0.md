# Migración y rollback v1.6.0 (S4 del roadmap competitivo)

Dos migraciones **aditivas**, en orden: `c13000000001` → `c14000000001` → `c15000000001`.

| Revisión | Hito | Cambios |
|---|---|---|
| `c14000000001` | SALES-ADV-02 | Tabla `quote_templates` (vacía). Las versiones usan la tabla existente `quote_versions`. |
| `c15000000001` | CUSTOMER-PORTAL-01 | Tabla `quote_share_links` (vacía; solo hashes de token). |

```bash
flask db upgrade          # c13000000001 → c15000000001
```
Verificación: `flask db current` → `c15000000001 (head)`.

**Probado** cada migración con upgrade → downgrade → upgrade en la base de pruebas (MySQL 8) y la suite completa
(482 pruebas). **No ejecutado en producción.**

## Configuración
- `FRONTEND_PUBLIC_URL` debe ser la URL pública del frontend: con ella se arman los enlaces `/cotizacion#token=…`.
- Opcionales: `RATELIMIT_PUBLIC_QUOTE` (60/h) y `RATELIMIT_PUBLIC_QUOTE_RESPONSE` (10/h) por IP.

## Orden de despliegue
1. Respaldo de la base de datos (y prueba de restauración).
2. Backend v1.6.0 (incluye las migraciones). Los contratos de API existentes no cambian; solo se agregan rutas.
3. Frontend v1.6.0 (incluye la página pública `/cotizacion`).

## Rollback
- `flask db downgrade c13000000001` y desplegar v1.5.0.
- **Pérdida de datos:** plantillas de cotización y enlaces para clientes (los enlaces enviados dejan de funcionar).
  Las versiones guardadas en `quote_versions` y las aceptaciones registradas en el historial se conservan.
