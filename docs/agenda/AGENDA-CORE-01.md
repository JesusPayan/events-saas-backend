# AGENDA-CORE-01 — Sprint 1: núcleo de EasiAcc Suite

Rama `feature/AGENDA-CORE-01` (backend y frontend). Decisiones: ADR-001 y ADR-002.

## Alcance entregado

| Funcionalidad | Estado |
|---|---|
| Catálogo de apps de la suite (`app/suite_registry.py`) | Implementado y probado |
| Planes y suscripciones por producto (`product_code`) | Implementado y probado (MySQL + SQLite) |
| Acceso por app en el servidor (`suite_service.app_access`, `require_app`) | Implementado y probado |
| `GET /api/v1/suite/apps`, `GET /api/v1/suite/apps/{app}/access` | Implementado, probado y en OpenAPI |
| Terminología configurable de Agenda (`GET|PUT /api/v1/suite/terminology/agenda`) | Implementado, probado y en OpenAPI |
| Permisos `agenda.*` en las plantillas de rol + `flask suite sync-roles` | Implementado y probado |
| Bandera `suite.agenda` (apagada) | Sembrada por la migración |
| Selector de apps y portal «Mis aplicaciones» (frontend) | Ver CHANGELOG del frontend |

**No incluido (por diseño):** planes y precios de Agenda (pendiente D-09), venta de Agenda por autoservicio,
funcionalidad operativa de Agenda (sucursales, servicios, citas: S2 en adelante).

## Reglas de acceso

| App | Visible | Accesible |
|---|---|---|
| Events | Siempre | Toda organización activa (sin cambios) |
| Agenda | Con `suite.agenda` encendida | Bandera + suscripción de Agenda vigente con `agenda.access` (sin nivel gratuito) |
| Resto | Siempre, como «próximamente» | Nunca |

Razones de denegación (`reason`): `app_coming_soon`, `app_unavailable`, `not_subscribed`, `subscription_inactive`,
`period_expired`, `period_not_started`, `trial_expired`, `feature_disabled`, `limit_reached`.

## Permisos de Agenda

| Rol | Permisos `agenda.*` |
|---|---|
| owner, admin | Todos (`AGENDA_PERMISSIONS`) |
| staff | `agenda.read`, `create`, `update`, `cancel`, `reschedule`, `customers.read`, `customers.manage` |
| viewer | `agenda.read` |
| provider | Ninguno |

Los permisos solo surten efecto si la empresa tiene acceso a Agenda. Los roles específicos de Agenda (recepcionista,
profesional, cajero, contador, gerente de sucursal) se agregarán junto con los módulos que los usan (S2–S5).

## Despliegue

1. `flask --app app:create_app db upgrade` (migración aditiva `c19000000001`; probada upgrade → downgrade → upgrade en MySQL 8.0).
2. `flask --app app:create_app suite sync-roles` (idempotente; agrega los permisos `agenda.*` a los roles existentes).
3. No encender `suite.agenda` en producción hasta tener planes de Agenda aprobados y la funcionalidad de S2+.

Rollback: `flask db downgrade c18000000001` (elimina `tenant_terminology`, las columnas `product_code` y la bandera).
Solo es seguro si no existen planes ni suscripciones de un producto distinto de `events`.

## Pruebas

`tests/test_agenda_core01_suite.py` (27 pruebas): reglas del registro, filas existentes como Events, visibilidad y
acceso por bandera y suscripción, aislamiento entre empresas, que una suscripción de Agenda no reemplace la de Events
ni se otorguen derechos entre productos, catálogo de planes de Events, asignación manual por producto
(`product_mismatch`), autoservicio que nunca vende Agenda, listado de organizaciones, terminología (permisos,
validación, presets, restablecer, auditoría, aislamiento) y sincronización de roles.
