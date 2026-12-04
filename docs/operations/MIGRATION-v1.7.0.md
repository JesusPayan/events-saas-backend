# Migración y rollback v1.7.0 (S5 del roadmap competitivo)

Tres migraciones **aditivas**, en orden: `c15000000001` → `c16000000001` → `c17000000001` → `c18000000001`.

| Revisión | Hito | Cambios |
|---|---|---|
| `c16000000001` | PAY-01 | Tablas `tenant_payment_connections`, `payment_oauth_states`, `contract_payment_links` (vacías); `contract_payments.status` admite `refunded` (se amplía la restricción, sin tocar datos); bandera `payments.mercadopago_connect` sembrada **apagada**. |
| `c17000000001` | PAY-02 | Tabla `contract_payment_installments` (vacía). |
| `c18000000001` | CTR-01 | Tabla `contract_templates` (vacía). |

```bash
flask db upgrade          # c15000000001 → c18000000001
```
Verificación: `flask db current` → `c18000000001 (head)`; `flask db check` sin diferencias.

**Probado** cada migración con upgrade → downgrade → upgrade en la base de pruebas (MySQL 8) y la suite completa
(512 pruebas). **No ejecutado en producción.**

## Configuración
- **PAY-01** (solo si se va a probar o usar; la función está apagada por defecto): `MP_CONNECT_CLIENT_ID`,
  `MP_CONNECT_CLIENT_SECRET`, `MP_CONNECT_REDIRECT_URI`, `MP_CONNECT_WEBHOOK_BASE_URL`, `PAYMENTS_TOKEN_KEYS`
  (secretos solo como secretos del entorno) y opcionales `MP_CONNECT_WEBHOOK_SECRET`, `MP_CONNECT_AUTH_URL`,
  `MP_CONNECT_USE_PKCE`. Ver `.env.example` y `docs/payments/PAY-01-MERCADOPAGO-CONNECT.md`.
  **No encender la bandera en producción sin la revisión legal y autorización del dueño.**
- **PAY-03**: programar `flask --app app:create_app payments reminders` cada hora (línea nueva en
  `deploy/scripts/crontab.example`).

## Orden de despliegue
1. Respaldo de la base de datos (y prueba de restauración).
2. Backend v1.7.0 (incluye las migraciones). Los contratos de API existentes no cambian; `POST /contracts` acepta
   además `template_id` opcional y la respuesta de capacidades agrega `features`.
3. Frontend v1.7.0.
4. Cron de recordatorios de pago.

## Rollback
- `flask db downgrade c15000000001` y desplegar v1.6.4 / frontend v1.6.2.
- La bajada de `c16000000001` se **detiene** si existen pagos de contrato en estado `refunded` (para no perder ese
  estado); resolverlos manualmente antes.
- **Pérdida de datos:** conexiones de Mercado Pago, enlaces de pago, calendarios de pagos y plantillas de contrato.
  Los términos ya aplicados a contratos y los pagos registrados se conservan.
