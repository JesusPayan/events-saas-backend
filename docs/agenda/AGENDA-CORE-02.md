# AGENDA-CORE-02 — Sprint 2: sucursales, horarios, excepciones y recursos

Rama `feature/AGENDA-CORE-02` (backend y frontend), sobre `feature/AGENDA-CORE-01`. Decisión D-04: `branches` es
una entidad **Core** de EasiAcc Suite (hoy solo la expone Agenda; POS y Vet la reutilizarán).

## Alcance entregado

| Funcionalidad | Estado |
|---|---|
| Sucursales: alta, edición, desactivar/reactivar (sin borrado) | Implementado y probado |
| Zona horaria IANA por sucursal (por defecto la de la empresa) y `slug` único por empresa | Implementado y probado |
| Horario semanal con varios intervalos por día (descansos) | Implementado y probado |
| Días especiales: cerrado u horario especial, por rango de fechas | Implementado y probado |
| Horario efectivo por día (`/hours`), base del motor de disponibilidad (S4) | Implementado y probado |
| Recursos por sucursal (tipo, capacidad 1–100), desactivar/reactivar | Implementado y probado |
| Límite de sucursales activas por plan (`agenda.branches`) | Implementado y probado |
| Pantallas «Sucursales», detalle con horario/días especiales y «Recursos» (frontend) | Ver CHANGELOG del frontend |

**No incluido (por diseño):** horarios de profesionales y su relación con sucursales (S3, junto con profesionales),
tipos de recurso configurables (lista cerrada en código: sala o cabina, silla, estación, equipo, otro), recursos
requeridos por servicio (S3) y cálculo de espacios disponibles (S4). Planes y precios de Agenda siguen pendientes (D-09).

## Reglas

- **Hora local.** `opens_at` / `closes_at` son hora de pared en la zona de la sucursal. Las citas (S5) se guardarán en
  UTC y se convertirán con esta zona.
- **Sin cruzar medianoche** (`closes_at` > `opens_at`, máximo 23:59). Un horario nocturno se captura como dos
  intervalos (hasta 23:59 y desde 00:00 del día siguiente). Máximo 6 intervalos por día; sin traslapes (contiguos sí).
- **Días especiales** (`schedule_exceptions`): fechas locales inclusivas, hasta 366 días, no pueden terminar antes de hoy
  (en la zona de la sucursal) ni traslaparse con otra excepción de la misma sucursal. Reemplazan el horario semanal en
  esos días. Un horario especial tiene un solo intervalo.
- **Horario efectivo** (`GET /agenda/branches/{id}/hours?from=&days=`): por día, `source` =
  `weekly` · `weekly_closed` · `exception_closed` · `exception_special_hours` · `branch_inactive`. `from` por defecto es
  hoy en la zona de la sucursal; `days` 1–62.
- **Nada se borra** salvo días especiales. Una sucursal desactivada no abre ningún día y no admite recursos nuevos ni
  reactivar los suyos. Un recurso no cambia de sucursal.
- **Concurrencia.** Las escrituras de horario y días especiales bloquean la fila de la sucursal (`FOR UPDATE`); las
  altas y reactivaciones con límite de plan bloquean la fila de la empresa.
- **Límite de plan.** Con `BILLING_ENFORCE_ENTITLEMENTS`, crear o reactivar una sucursal exige el derecho
  `agenda.branches` en el plan de Agenda (`NULL` = sin límite; si falta el derecho se rechaza con `feature_disabled`).
  **Los planes de Agenda (D-09) deben incluir `agenda.branches`.**

## API (`/api/v1`, todas con `require_app('agenda')`)

| Método y ruta | Permiso | Auditoría |
|---|---|---|
| `GET /agenda/branches[?include_inactive=true]` | `agenda.read` | — |
| `POST /agenda/branches` | `agenda.branches.manage` | `agenda.branch.created` |
| `GET /agenda/branches/{id}` (incluye `schedule`) | `agenda.read` | — |
| `PATCH /agenda/branches/{id}` | `agenda.branches.manage` | `agenda.branch.updated` / `activated` / `deactivated` |
| `PUT /agenda/branches/{id}/schedule` | `agenda.branches.manage` | `agenda.branch.schedule_updated` (antes/después) |
| `GET /agenda/branches/{id}/hours` | `agenda.read` | — |
| `GET /agenda/branches/{id}/exceptions[?from=&to=]` | `agenda.read` | — |
| `POST /agenda/branches/{id}/exceptions` | `agenda.branches.manage` | `agenda.branch.exception_created` |
| `DELETE /agenda/branches/{id}/exceptions/{exception_id}` | `agenda.branches.manage` | `agenda.branch.exception_deleted` |
| `GET /agenda/resources[?branch_id=&include_inactive=true]` | `agenda.read` | — |
| `POST /agenda/resources` | `agenda.resources.manage` | `agenda.resource.created` |
| `GET /agenda/resources/{id}` | `agenda.read` | — |
| `PATCH /agenda/resources/{id}` | `agenda.resources.manage` | `agenda.resource.updated` |

Errores (`error`): `branch_not_found`, `branch_name_taken`, `slug_taken`, `invalid_timezone`, `invalid_coordinates`,
`invalid_time`, `invalid_interval`, `overlapping_intervals`, `too_many_intervals`, `exception_overlap`,
`exception_in_past`, `date_range_too_long`, `hours_not_allowed`, `resource_name_taken`, `branch_inactive`,
`branch_change_not_allowed`, `invalid_capacity`, `billing_entitlement_denied`, entre otros (documentados en `openapi.json`).

## Despliegue

1. `flask --app app:create_app db upgrade` (migración aditiva `c20000000001`: cuatro tablas nuevas y vacías;
   probada upgrade → downgrade → upgrade en MySQL 8.0).
2. Sin datos que migrar ni comandos adicionales. La bandera `suite.agenda` sigue **apagada**.

Rollback: `flask db downgrade c19000000001` (borra las cuatro tablas y sus datos; solo es seguro si Agenda no se ha usado).

## Pruebas

- `tests/test_agenda_core02_branches.py` (58 pruebas, SQLite): acceso por app y permisos, validaciones, aislamiento
  entre empresas, slug y nombre únicos, desactivar/reactivar, límite de plan, horario (traslapes, contiguos, máximo
  por día, sin cruzar medianoche), días especiales (ciclo de vida, traslape, pasado, rangos), horario efectivo
  (excepciones, sucursal inactiva, «hoy» en otra zona) y recursos.
- Suite completa: 597 passed (MySQL + API de pruebas).
- Recorrido en navegador contra MySQL (escritorio y móvil sin desbordamiento): alta de sucursal, horario con descanso
  copiado a la semana, traslape rechazado, día especial reflejado en «Próximos 14 días», recursos (duplicado rechazado,
  desactivar) y desactivar la sucursal; auditorías registradas.
