# SALES-ADV-01 — Pipeline de ventas (Kanban)

Sprint S3 del roadmap competitivo (COMP-00). Siguiendo ADR-C10, **no hay un segundo modelo de prospectos**: cada
`web_quote_requests` es una oportunidad y su `status` es la etapa del tablero. Migración aditiva `c13000000001`.

## Datos nuevos en `web_quote_requests`
- `origin`: `web` (sitio público; todas las existentes) o `manual` (capturada por el equipo).
- `title`, `estimated_value` (≥ 0) y `probability` (0–100), opcionales.
- `privacy_accepted_at` admite NULL: solo las solicitudes web registran aceptación del aviso de privacidad; no se
  simula una aceptación para las manuales. El *downgrade* rellena con la fecha de alta para restaurar NOT NULL.

## Etapas y valores
Etapas: Nueva, Pendiente de contacto, Contactado, En análisis, Cotización enviada, En negociación, Ganado, Perdido
(«Cancelado» queda fuera del tablero). Perder exige motivo.

- **Valor** = `estimated_value`; si no hay, total de la cotización vinculada; si no, presupuesto del cliente; si no,
  0 con `value_source = none` (se muestra «Sin valor capturado»; nunca se estima).
- **Probabilidad** = la capturada o, si no, la de la etapa: 10, 10, 20, 30, 50, 70, 100, 0 %.
- **Valor ponderado** = valor × probabilidad. Totales: abiertas, valor abierto, ponderado, ganadas y tasa de
  cierre (ganadas ÷ cerradas; vacía sin cierres). Montos en MXN.

## API (módulo COMMERCIAL_QUOTES)
| Método | Ruta | Permiso |
|---|---|---|
| GET | `/sales/pipeline?assigned=me\|none&origin=web\|manual&source=&search=` | `quotes.read` |
| GET | `/sales/assignees` | `quotes.read` |
| POST | `/sales/opportunities` | `quotes.create` |
| PATCH | `/sales/opportunities/<id>` (etapa, motivo, valor, probabilidad, título, responsable, próximo contacto) | `quotes.create` |

Los cambios quedan en la bitácora de la solicitud (`web_lead_activities`). Una oportunidad manual reutiliza el
prospecto existente con el mismo correo o teléfono.

## Acceso a datos de contacto
El tablero muestra nombre del prospecto, folio, fecha y valor a quien tiene `quotes.read`; correo y teléfono completos
siguen en la vista de solicitudes de «Mi página web» (`website.requests`).
