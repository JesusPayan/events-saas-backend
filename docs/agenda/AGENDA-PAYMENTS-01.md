# AGENDA-PAYMENTS-01 — Sprint 10: anticipos, pagos manuales, reembolsos y conciliación

Rama `feature/AGENDA-PAYMENTS-01` (backend y frontend), desde `development`. Migración aditiva `c28000000001`.
Todo sigue detrás del acceso a Agenda (bandera `suite.agenda` **apagada**). El cobro en línea reutiliza PAY-01
(`online_payment_service`: conexión OAuth de Mercado Pago por empresa, tokens cifrados) y depende de la bandera
`payments.mercadopago_connect`, que sigue **apagada** hasta la revisión legal (D-10). Sin cambios de precios ni de
comisiones (EasiAcc no cobra comisión).

## Alcance entregado

| Funcionalidad | Estado |
|---|---|
| Cobros manuales por cita (efectivo, tarjeta en terminal, transferencia, otro), anticipo o pago, sin exceder el saldo | Implementado y probado |
| Anular un registro manual equivocado (con motivo; nunca se borra) | Implementado y probado |
| Reembolsos totales o parciales con motivo; varios por cobro; historial por reembolso | Implementado y probado |
| Anticipo en línea desde el portal: apartado `pending_payment`, Checkout Pro de la empresa, confirmación por notificación | Implementado y probado (API simulada) |
| Reembolso de pagos en línea por la API de Mercado Pago (con la bandera) | Implementado y probado (API simulada) |
| Conciliación: «Revisar en Mercado Pago» por enlace y cron `flask agenda reconcile-payments` | Implementado y probado |
| Reporte de cobros por fecha de pago (corte de caja) con totales por moneda y forma de pago | Implementado y probado |
| Pantallas: tarjeta «Cobros» en la cita, «Cobros» en el menú, anticipo en el portal y en «Mi cita», ajustes | Ver CHANGELOG del frontend |

**No incluido:** cobro del saldo restante en línea (solo el anticipo), propinas, comisiones de profesionales (P1),
integración con Finanzas (S12), CFDI (S13 / CFDI-01), terminal física integrada.

## Modelo

- `agenda_appointment_payments`: `kind` (`deposit`/`payment`), `method` (`cash`, `card`, `transfer`, `other`,
  `mercadopago`), `status` (`confirmed`, `pending` = pago en línea por revisar, `refunded`, `cancelled`), `amount`,
  `refunded_amount` (neto = amount − refunded), moneda congelada de la cita, `review_reason`, `provider_payment_id`
  (único por empresa). Un cobro manual queda confirmado al registrarse; `created_by` nulo = pago en línea.
- `agenda_payment_refunds`: una fila por reembolso (`source`: `manual`, `mercadopago` = pedido por la API,
  `provider` = informado por Mercado Pago, p. ej. hecho en su cuenta o contracargo).
- `agenda_payment_links`: preferencia de Checkout Pro del anticipo (`public_id` para la notificación,
  `external_reference` aleatoria, vence con el apartado).
- `agenda_booking_pages.online_deposits` (apagado) y `deposit_hold_minutes` (10–1440, por defecto 30).
- Resumen de la cita (`payments` en el detalle): precio y anticipo congelados, cobrado neto, saldo, por revisar.

## Flujo del anticipo en línea

1. La página tiene `online_deposits` y el cobro en línea está disponible (bandera + configuración + conexión activa).
   Encenderlo sin eso → `409 online_payments_unavailable`. Si la bandera se apaga después, el portal vuelve a la
   regla anterior (`pending_confirmation`, cobro en el negocio).
2. Reserva de un servicio con anticipo → `pending_payment` con `hold_expires_at = ahora + deposit_hold_minutes`
   (el motor ya respeta el apartado). Después de confirmar la reserva (nunca con sus bloqueos) se crea la preferencia;
   si Mercado Pago falla, la cita queda apartada y el cliente reintenta con `POST /public/agenda/manage/pay`.
3. La notificación (`/payments/mercadopago/webhook/agenda/<public_id>`) solo dispara la consulta del pago con el token
   de la empresa; se acepta si `external_reference` coincide.
4. Aprobado, monto y moneda correctos y apartado vigente → cobro confirmado y la cita pasa a `confirmed` (o
   `pending_confirmation` si la página no confirma automáticamente), con historial (`changed_by` nulo).
5. **Pago tardío** (apartado vencido o cita cancelada): el dinero se registra como recibido con `review_reason`, la cita
   **no** se revive (el horario pudo ocuparse) y se avisa a la empresa para reprogramar o reembolsar.
   **Monto distinto**: cobro `pending` (no cuenta en el saldo) y aviso.
6. Cancelar la cita (cliente o personal) cierra los enlaces abiertos; si el cliente cancela con cobros, se avisa a la
   empresa (la devolución la decide su política).

## Reembolsos y conciliación

- Manual: registra que la empresa devolvió el dinero por fuera (permiso `agenda.payments.refund`, motivo obligatorio).
- Mercado Pago: `POST /v1/payments/{id}/refunds` con el token de la empresa y clave de idempotencia
  `eaa-refund-<cobro>-<n>`; sin la bandera → `409 online_refund_unavailable` (reembolsar en la cuenta y conciliar).
- Conciliación: la consulta del pago iguala `transaction_amount_refunded` (y `refunded`/`charged_back` = total) sin
  duplicar lo ya registrado. Cron sugerido cada 10 min: `flask agenda reconcile-payments` (revisa enlaces abiertos de
  los últimos 3 días y marca vencidos los expirados).

## Permisos

Ya existían en el catálogo de Agenda: `agenda.payments.manage` (registrar, anular, revisar enlace) y
`agenda.payments.refund` (reembolsar); consultar cobros pide `agenda.read` y el corte de caja `agenda.reports.read`.
Las plantillas de rol **no cambian**: dueño y administrador los tienen; «Personal» no. Si recepción debe cobrar, el
dueño puede asignarlo o decidir cambiar la plantilla (pendiente de decisión).

## API (`/api/v1`)

| Método y ruta | Permiso |
|---|---|
| `GET /agenda/appointments/{id}/payments` | `agenda.read` |
| `POST /agenda/appointments/{id}/payments` | `agenda.payments.manage` |
| `POST /agenda/appointments/{id}/payments/{pid}/cancel` | `agenda.payments.manage` |
| `POST /agenda/appointments/{id}/payments/{pid}/refund` | `agenda.payments.refund` |
| `POST /agenda/payment-links/{id}/sync` | `agenda.payments.manage` |
| `GET /agenda/payments?from&to&branch_id&method` | `agenda.reports.read` |
| `POST /public/agenda/manage/pay` | Público (token en el cuerpo) |
| `POST /payments/mercadopago/webhook/agenda/{public_id}` | Público (consulta la API) |

Cambios compatibles: `booking.payment` en las respuestas públicas, `payments` en el detalle de la cita, campos nuevos
en la página de reservas. El slug `pago` queda reservado (regreso de Mercado Pago a `/reservar/pago`).

## Pruebas

- `tests/test_agenda_payments01.py` (28 pruebas, SQLite, Mercado Pago simulado): cobros manuales y validaciones,
  permisos y aislamiento, anular, reembolsos parciales y totales, configuración, anticipo en línea de punta a punta,
  confirmación manual, sin anticipo en línea, falla del proveedor y reintento, pago tardío, monto distinto,
  notificaciones ajenas, cancelación, reembolso por API y conciliación, contracargo, cron, reporte y slug reservado.
- Suite completa (SQLite + integración MySQL con la API en :5001): **813 passed**.
- Migración probada `upgrade → downgrade → upgrade` en MySQL de pruebas; `db check` sin diferencias.
- Recorrido en la base de desarrollo con el frontend y una API de Mercado Pago simulada (sin red ni cobros): anticipo en
  línea, aprobación por notificación, cita confirmada, cobro con tarjeta, reembolso parcial y corte de caja. Datos y
  bandera restaurados.
