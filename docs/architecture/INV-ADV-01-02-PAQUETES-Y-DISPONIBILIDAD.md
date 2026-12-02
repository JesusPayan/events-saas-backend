# INV-ADV-01 + INV-ADV-02 — Paquetes de inventario y disponibilidad con tiempos y apartados

Sprint S2 del roadmap competitivo (COMP-00). Migración aditiva `c11000000001` (revisa `c10000000001`, WEB-01).

## INV-ADV-01 — Paquetes (kits)
- Tablas: `inventory_bundles` (código único por empresa, nombre, precio de renta, activo),
  `inventory_bundle_items` (artículo + cantidad por paquete) e `inventory_bundle_reservations`
  (paquetes reservados por evento).
- Un paquete **no tiene existencias propias**. Su disponibilidad es la del componente más escaso:
  `min(disponible ÷ cantidad por paquete)`.
- Reservar N paquetes suma `N × cantidad` a la reserva de cada componente del evento
  (`inventory_reservations`, una fila por artículo como siempre) **en una sola transacción**: si un
  componente no alcanza no se reserva nada (`insufficient_inventory` con el SKU y lo disponible).
- Concurrencia: los artículos se bloquean (`SELECT … FOR UPDATE`) en orden de id, el mismo bloqueo que
  usa la reserva individual, así que dos solicitudes simultáneas no sobrevenden ni se interbloquean.
  Prueba: `tests/integration/test_inventory_bundle_concurrency.py` (MySQL + API real).
- Reducir o liberar el paquete resta lo mismo de cada componente, sin bajar de lo ya entregado
  (`quantity_below_dispatched`).
- Con reservas activas no se pueden cambiar los componentes de un paquete (`bundle_in_use`).
- **Desviación de ADR-C01**: en lugar de una columna `bundle_id` en `inventory_reservations` (que choca
  con la restricción única evento + artículo), la trazabilidad vive en `inventory_bundle_reservations`.
  La reserva por artículo es el total del evento (suelto + paquetes). Si alguien edita a mano la reserva
  suelta de un componente, el paquete libera solo lo que aportó y nunca baja de cero.

### API (módulo INVENTORY)
| Método | Ruta | Permiso |
|---|---|---|
| GET/POST | `/inventory/bundles` (`?include_inactive=1`) | inventory.read / inventory.create |
| GET/PATCH | `/inventory/bundles/<id>` | inventory.read / inventory.update |
| GET | `/inventory/bundles/<id>/availability?event_id=` o `?starts_at=&ends_at=` | inventory.read |
| GET/POST | `/events/<id>/bundle-reservations` (`{bundle_id, quantity}` fija la cantidad) | inventory.read / inventory.create |
| PATCH | `/events/<id>/bundle-reservations/<bundle_id>/cancel` | inventory.update |

Con `event_id`, `bundles_available` es el total que puede tener ese evento (ya incluye lo que tiene).

## INV-ADV-02 — Tiempos entre eventos y apartados temporales
- `inventory_items.prep_minutes` y `cleanup_minutes` (0–10080, 0 por defecto: los artículos existentes
  no cambian). El artículo queda ocupado de (inicio − preparación) a (fin + limpieza); dos eventos chocan
  si quedan a menos de preparación + limpieza uno del otro. Lo aplica `get_availability`, que usan la
  reserva individual, la de paquetes y el cambio de fechas de un evento.
- Cambiar los tiempos de un artículo no revalida reservas existentes (igual que bajar existencias);
  el faltante se ve en los reportes de capacidad.
- Apartado temporal: `POST /events/<id>/reservations` acepta `hold_minutes` (15–10080). La reserva queda
  `held` con `expires_at` y bloquea existencias solo mientras no vence. Sin el campo, nada cambia.
  - `PATCH /events/<id>/reservations/<id>/confirm` la vuelve `reserved` (revalida disponibilidad;
    `hold_expired` si ya venció). Una reserva confirmada no puede volver a apartado
    (`reservation_already_confirmed`).
  - Un apartado no se despacha (los movimientos exigen `reserved`) ni se mezcla con paquetes
    (`component_on_hold`).
  - `python -m scripts.expire_inventory_holds` marca `expired` los vencidos (cron cada 15 min en
    `deploy/scripts/crontab.example`). Es solo limpieza: el vencimiento ya libera aunque no corra.

## Pruebas
`tests/test_inventory_bundles_availability.py` (4 escenarios en SQLite) y la prueba concurrente en MySQL.
Frontend: `tests/inventory-bundles.test.mjs`.
