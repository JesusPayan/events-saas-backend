# LOG-ADV-01 — Listas de preparación y de carga

Sprint S3 del roadmap competitivo (COMP-00). Sin migración: se calculan con datos registrados y no cambian nada.

## API (módulo INVENTORY, permiso `inventory.read`)
| Método | Ruta | Respuesta |
|---|---|---|
| GET | `/events/<id>/pick-list` | JSON con evento, kits, artículos agrupados por categoría y totales |
| GET | `/events/<id>/pick-list.pdf?kind=preparation\|loading` | PDF descargable (`preparation` por omisión) |

## Contenido
- **Artículos**: reservas confirmadas del evento y apartados vigentes (marcados «apartado»); los apartados vencidos
  no aparecen. Agrupados por categoría de inventario («Sin categoría» al final).
- Por artículo: cantidad reservada, cuánto viene de **kits**, cantidad **preparada** en órdenes logísticas activas,
  cantidad **ya entregada** (movimientos de despacho) y **por cargar** = reservada − entregada.
- **Preparar a partir de**: inicio del evento menos el mayor tiempo de preparación de sus artículos (INV-ADV-02).
- Fechas en la zona horaria de la empresa.

## PDF
- **Lista de preparación**: casillas para marcar, SKU, artículo, cantidad, de kits, preparado y notas; total de
  artículos y unidades y aviso de apartados sin confirmar.
- **Lista de carga**: solo lo pendiente de cargar (sin apartados), con firmas de entrega (almacén) y recepción
  (transporte).

## Pruebas
`tests/test_pick_lists.py` (agrupación, kits, apartados, entregas, totales, PDF y aislamiento entre empresas) y
`tests/pick-lists.test.mjs` en el frontend.
