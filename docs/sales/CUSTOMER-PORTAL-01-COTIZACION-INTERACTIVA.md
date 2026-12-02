# CUSTOMER-PORTAL-01 — Cotización interactiva por enlace

Sprint S4 del roadmap competitivo (COMP-00), autorizado por el dueño. Migración aditiva `c15000000001`
(tabla `quote_share_links`).

## Flujo
1. La empresa marca la cotización como **enviada** y pulsa «Generar enlace» (`POST /quotes/<id>/share-link`,
   `quotes.create`). Recibe una sola vez `https://<frontend>/cotizacion#token=…` para copiar o enviar por WhatsApp.
2. El cliente abre el enlace sin crear cuenta: ve empresa, evento, conceptos, cantidades, precios, totales, notas y
   términos; descarga el PDF; **acepta** (nombre + confirmación) o **pide cambios** (mensaje).
3. La empresa ve en el detalle de la cotización: vigencia del enlace, cuántas veces se abrió y la respuesta. Recibe
   una notificación (usuarios con `quotes.read`) y la respuesta queda en el historial de la cotización.

## Reglas y seguridad
- Token aleatorio de 32 bytes; en la base solo se guarda su **hash SHA-256**. Viaja en el `#fragmento` (no llega a
  servidores ni a registros de acceso) y la página lo quita de la barra de direcciones; la API pública lo recibe en el
  **cuerpo** de peticiones POST.
- Vence con la vigencia de la cotización (fin del día) o a los 30 días si no tiene. Generar uno nuevo revoca el
  anterior; también se puede desactivar. Empresas suspendidas o archivadas: el enlace no funciona.
- La vista pública nunca expone costos internos, proveedores de la red, ids ni datos de otras cotizaciones.
- **Aceptar** usa el mismo flujo que la empresa (`change_quote_status`): bloquea con partidas pendientes, respeta la
  vigencia y reserva componentes de kits (INV-ADV-03). Si la cotización cambió después de que el cliente la abrió
  (huella `fingerprint`), responde `quote_changed` y pide revisar la versión vigente. La acción se registra con el
  usuario que generó el enlace y la nota «Aceptada en línea por el cliente: <nombre>».
- Si una oportunidad del pipeline (SALES-ADV-01) está ligada a la cotización, pasa a **Ganado**.
- Límites por IP: `RATELIMIT_PUBLIC_QUOTE` (ver/PDF, 60/h) y `RATELIMIT_PUBLIC_QUOTE_RESPONSE` (aceptar/cambios, 10/h).

## API
| Método | Ruta | Acceso |
|---|---|---|
| POST | `/quotes/<id>/share-link` | `quotes.create` (solo `sent`) |
| GET | `/quotes/<id>/share-link` | `quotes.read` (estado, sin token) |
| POST | `/quotes/<id>/share-link/revoke` | `quotes.create` |
| POST | `/public/quotes/view` · `/public/quotes/pdf` | público, `{token}` |
| POST | `/public/quotes/accept` `{token, full_name, accept_terms: true, fingerprint}` | público |
| POST | `/public/quotes/request-changes` `{token, full_name, message}` | público |

## Pendiente legal
El texto de aceptación es una confirmación simple (nombre + casilla), no una firma electrónica avanzada; para
contratos se mantiene la firma con OTP existente. Revisar con el área legal junto con el aviso de privacidad.

## Pruebas
`tests/test_quote_portal.py` (ver, PDF, huella, aceptar, pedir cambios, notificación, revocación, vencimiento,
partidas pendientes, aislamiento y paso a Ganado) y `tests/quote-portal.test.mjs`.
