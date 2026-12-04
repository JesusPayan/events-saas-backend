# PAY-02 y PAY-03 — Calendario de pagos y recordatorios

## PAY-02: calendario de pagos por contrato
- Plazos por contrato (`contract_payment_installments`): concepto, fecha límite, importe y notas; hasta 24.
  Se guardan completos con `PUT /contracts/{id}/payment-schedule` (lista vacía = sin calendario). Auditado.
- Reglas: fechas en orden, suma ≤ total del contrato; solo contratos en borrador o activos.
- El **estado no se guarda**: se deriva de los pagos de contrato **confirmados**, aplicados en orden de vencimiento.
  `paid` (cubierto), `overdue` (vencido), `due_soon` (vence en 7 días o menos), `upcoming`.
  «Hoy» se calcula en la zona horaria de la empresa (`tenants.timezone`).
- `GET /payments/installments/upcoming?days=N` (1–90): plazos sin cubrir de contratos activos que vencen en los
  próximos N días, incluidos los vencidos. Lo usa el panel («Pagos por cobrar»).

## PAY-03: recordatorios internos
- Comando idempotente `flask --app app:create_app payments reminders` (cron cada hora; ver
  `deploy/scripts/crontab.example`).
- Crea notificaciones dentro de EasiAcc (campana) para los usuarios con `contracts.update` de empresas activas:
  - **Por vencer**: un aviso cuando faltan 3 días o menos.
  - **Vencido**: un aviso al vencer y otro cada 7 días mientras siga sin cubrirse.
  - La deduplicación incluye la fecha límite: si el plazo se reprograma, se vuelve a avisar.
- **Nunca contacta al cliente final.** Enviar recordatorios por correo al cliente requiere decisión del dueño
  (comunicación con terceros, plantillas y consentimiento).
