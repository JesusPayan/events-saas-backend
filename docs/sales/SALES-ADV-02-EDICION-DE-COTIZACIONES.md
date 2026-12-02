# SALES-ADV-02 — Edición de cotizaciones con versiones, duplicado y plantillas

Sprint S4 del roadmap competitivo (COMP-00), autorizado por el dueño el 2026-12-02 (antes «fuera de alcance»).
Migración aditiva `c14000000001` (tabla `quote_templates`); las versiones usan la tabla existente `quote_versions`.

## Edición (`PUT /quotes/<id>`, permiso `quotes.create`)
- Solo en estado `draft` o `sent`; aceptadas, rechazadas, vencidas y canceladas → 409 `not_editable`.
- Campos: `valid_until`, `notes`, `terms_conditions`, `items` (formato de `POST /quotes`) y `change_note` opcional.
  Cliente y evento no cambian (para otro evento se duplica).
- Antes de aplicar, se guarda en `quote_versions` la foto completa anterior (`v1`, `v2`, …). Las partidas nuevas se
  validan igual que al crear (permisos, módulos, catálogo, kits) y se recalculan los totales. El estado no cambia.
- El historial registra «Cotización editada; la versión anterior se guardó como vN» y el motivo.
- Cotizaciones con partidas de la red (NET-01) no se editan (`network_items_locked`): cambiarlas descartaría la
  respuesta del proveedor. Se duplican y se cancela la original.

## Versiones
`GET /quotes/<id>/versions` (resumen) y `GET /quotes/<id>/versions/<n>` (foto completa, solo lectura).

## Duplicar (`POST /quotes/<id>/duplicate`, cuerpo opcional `{client_id, event_id}`)
Crea un borrador nuevo con las mismas partidas (inventario, kits, ofertas, red y precios pendientes), notas y términos,
pasando por las validaciones de `POST /quotes`. El historial de la copia dice de qué folio viene.

## Plantillas
| Método | Ruta | Permiso |
|---|---|---|
| GET/POST | `/quote-templates` (`?include_inactive=1`) | `quotes.read` / `quotes.create` |
| GET/PATCH | `/quote-templates/<id>` (nombre, descripción, activa) | `quotes.read` / `quotes.create` |
| POST | `/quotes/<id>/save-as-template` `{name}` | `quotes.create` |

Una plantilla guarda partidas en el formato de `POST /quotes`, notas y términos; se validan al usarse. Las partidas
de la red no se guardan en plantillas. Nombre único por empresa. «Eliminar» = desactivar.

## Pruebas
`tests/test_quote_editing.py` (versiones, estados no editables, duplicado con inventario/kit/precio pendiente,
plantillas, aislamiento) y `tests/quote-editing.test.mjs`.
