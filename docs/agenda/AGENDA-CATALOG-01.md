# AGENDA-CATALOG-01 — Sprint 3: servicios y profesionales

Rama `feature/AGENDA-CATALOG-01` (backend y frontend), sobre `feature/AGENDA-CORE-02`. Migración aditiva
`c21000000001`. Todo bajo `require_app('agenda')`; la bandera `suite.agenda` sigue **apagada**.

## Alcance entregado

| Funcionalidad | Estado |
|---|---|
| Categorías de servicios (opcionales; no se borran si tienen servicios) | Implementado y probado |
| Servicios: duración, preparación y limpieza (buffers), precio y moneda (MXN/USD), capacidad por cita | Implementado y probado |
| Anticipo por servicio: sin anticipo, monto fijo o porcentaje (cálculo en el servidor) | Implementado y probado |
| Variantes por servicio (nombre, duración, precio; hasta 20) | Implementado y probado |
| Sucursales donde se ofrece cada servicio y recursos que requiere (tipo y cantidad) | Implementado y probado |
| Profesionales: datos, color, cuenta de EasiAcc opcional, reservas en línea sí/no | Implementado y probado |
| Servicios por profesional con precio y duración especiales opcionales | Implementado y probado |
| Sucursales por profesional y horario semanal por sucursal (sin estar en dos a la vez) | Implementado y probado |
| Ausencias (vacaciones, incapacidad, personal, capacitación, otro), de día completo o parciales | Implementado y probado |
| Disponibilidad efectiva del profesional por día (sucursal ∩ profesional − ausencias) | Implementado y probado |
| Límite de profesionales activos por plan (`agenda.professionals`) | Implementado y probado |
| Pantallas «Servicios», detalle de servicio, «Profesionales» y detalle de profesional (frontend) | Ver CHANGELOG del frontend |

**No incluido (por diseño):** citas, calendario y cálculo de espacios libres considerando citas y recursos (S4/S5),
cobro de anticipos (S7, depende de PAY-01 y su revisión legal), fotos de servicios o profesionales y comisiones.
Planes y precios de Agenda siguen pendientes (D-09).

## Reglas

- **Duraciones** en minutos, múltiplos de 5: servicio y variante 5–720; preparación y limpieza 0–240.
- **Importes** `Decimal` de 0 a 999,999.99 con 2 decimales; la moneda es del servicio (MXN o USD, sin conversión).
- **Anticipo.** `fixed`: monto mayor a 0 y no mayor que el precio del servicio ni de sus variantes activas
  (`deposit_exceeds_price`). `percent`: 1–100 sobre el precio de la opción elegida, redondeado a centavos. El anticipo
  calculado se devuelve como `deposit_amount` (servicio y variantes); el frontend nunca lo calcula.
- **Variantes.** Se envían completas en cada guardado: las que traen `id` se actualizan, las nuevas se crean y las que
  faltan se eliminan (aún no hay citas que las referencien). Nombres únicos dentro del servicio.
- **Recursos requeridos** por tipo (`room`, `chair`, `station`, `equipment`, `other`), cantidad 1–5, sin repetir tipo.
  S4 los usará para reservar un recurso compatible de la sucursal.
- **Profesionales.** Nombre único por empresa; una cuenta de EasiAcc solo se vincula a un profesional y debe ser
  miembro activo. `linkable-members` solo expone `user_id` y correo de miembros sin vincular.
- **Horario del profesional** en hora local de cada sucursal; sin cruzar medianoche, hasta 6 intervalos por día y
  **sin traslapes entre sucursales** el mismo día. Solo en sucursales asignadas; quitar una sucursal con horario se
  rechaza (`branch_has_schedule`).
- **Ausencias** por fechas locales inclusivas (hasta 366 días); sin horas = día completo. Se pueden borrar.
- **Disponibilidad efectiva** (`GET /agenda/professionals/{id}/hours?branch_id=&from=&days=`): por día,
  intersección del horario efectivo de la sucursal (AGENDA-CORE-02) con el del profesional, menos ausencias.
  `reason` = `available` · `partial_time_off` · `time_off` · `not_scheduled` · `no_overlap_with_branch` ·
  `professional_inactive` · o el `source` de la sucursal cuando esta no abre. Todavía no descuenta citas.
- **Nada se borra** salvo categorías sin servicios, variantes y ausencias; servicios y profesionales se desactivan.
- **Límite de plan.** Con `BILLING_ENFORCE_ENTITLEMENTS`, crear o reactivar un profesional exige el derecho
  `agenda.professionals` en el plan de Agenda (`NULL` = sin límite; si falta, `feature_disabled`).
  **Los planes de Agenda (D-09) deben incluir `agenda.branches` y `agenda.professionals`.**

## API (`/api/v1`, todas con `require_app('agenda')`)

| Método y ruta | Permiso | Auditoría |
|---|---|---|
| `GET /agenda/service-categories` | `agenda.read` | — |
| `POST /agenda/service-categories` | `agenda.services.manage` | `agenda.category.created` |
| `PATCH /agenda/service-categories/{id}` | `agenda.services.manage` | `agenda.category.updated` |
| `DELETE /agenda/service-categories/{id}` | `agenda.services.manage` | `agenda.category.deleted` |
| `GET /agenda/services[?branch_id=&category_id=&include_inactive=true]` | `agenda.read` | — |
| `POST /agenda/services` | `agenda.services.manage` | `agenda.service.created` |
| `GET /agenda/services/{id}` (incluye variantes, recursos y profesionales) | `agenda.read` | — |
| `PATCH /agenda/services/{id}` | `agenda.services.manage` | `agenda.service.updated` / `activated` / `deactivated` |
| `GET /agenda/professionals[?branch_id=&service_id=&include_inactive=true]` | `agenda.read` | — |
| `GET /agenda/professionals/linkable-members` | `agenda.professionals.manage` | — |
| `POST /agenda/professionals` | `agenda.professionals.manage` | `agenda.professional.created` |
| `GET /agenda/professionals/{id}` (incluye servicios y horario) | `agenda.read` | — |
| `PATCH /agenda/professionals/{id}` | `agenda.professionals.manage` | `agenda.professional.updated` / `activated` / `deactivated` |
| `PUT /agenda/professionals/{id}/schedule` | `agenda.professionals.manage` | `agenda.professional.schedule_updated` |
| `GET /agenda/professionals/{id}/time-off[?from=]` | `agenda.read` | — |
| `POST /agenda/professionals/{id}/time-off` | `agenda.professionals.manage` | `agenda.professional.time_off_created` |
| `DELETE /agenda/professionals/{id}/time-off/{time_off_id}` | `agenda.professionals.manage` | `agenda.professional.time_off_deleted` |
| `GET /agenda/professionals/{id}/hours?branch_id=` | `agenda.read` | — |

## Pruebas

`tests/test_agenda_catalog01.py` (49 pruebas, SQLite): validaciones, anticipos, variantes, recursos, aislamiento entre
empresas, permisos, acceso delegado de solo lectura, horario sin traslapes entre sucursales, ausencias, disponibilidad
efectiva, límite de plan y auditoría. Suite completa: **646 passed**. Migración probada
`upgrade → downgrade → upgrade` en MySQL de pruebas.
