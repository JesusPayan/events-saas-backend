# PAY-01 — Cobro con la cuenta de Mercado Pago de cada empresa

Estado: **en desarrollo (S5)** · Bandera: `payments.mercadopago_connect` (**apagada por defecto**).

## Decisiones del dueño (2026-12-03)
- Conexión por **OAuth**: la empresa autoriza a EasiAcc desde su cuenta de Mercado Pago; nunca pega su token.
- **Comisión de EasiAcc: 0 %** en esta versión. No se envía `marketplace_fee`. Activar una comisión es una
  decisión comercial y fiscal posterior (requiere aprobación del dueño y revisión de su contador).
- **Revisión legal en paralelo**: se desarrolla y prueba en el sandbox de Mercado Pago; la bandera no se enciende
  en producción hasta contar con la revisión de términos y aviso de privacidad (borrador en
  `event-saas-frontend/docs/legal/PAY-01_CLAUSULAS_BORRADOR.md`).

## Alcance de la primera versión
1. Conectar, consultar y desconectar la cuenta de Mercado Pago de la empresa (Configuración).
2. Generar un **enlace de pago** (Checkout Pro) para un anticipo o abono de un contrato activo.
3. Registrar automáticamente el pago aprobado como `contract_payments` **confirmado** (método `mercadopago`),
   con lo que aparece en saldo, recibos y Finanzas sin cambios en esos módulos.
4. Reflejar reembolsos y contracargos: el pago queda en estado `refunded` y deja de sumar al saldo y a Finanzas.
5. Reconciliación manual por enlace («Verificar pago») si una notificación no llegó.

Fuera de esta versión: pagos desde la cotización interactiva, calendario de pagos y recordatorios (siguientes
entregas de S5), reembolsos iniciados desde EasiAcc (se hacen en el panel de Mercado Pago), comisión.

## Flujo
```
Empresa ──POST /payments/mercadopago/connection/authorize──▶ EasiAcc (state + PKCE, 10 min)
Empresa ──▶ auth.mercadopago.com/authorization ──▶ autoriza ──▶ GET /payments/mercadopago/oauth/callback
EasiAcc ──POST api.mercadopago.com/oauth/token──▶ access/refresh token (cifrados) ──▶ redirige a /settings/payments
Usuario ──POST /contracts/{id}/payment-links──▶ preferencia con el token de la empresa ──▶ enlace para el cliente
Cliente paga ──▶ Mercado Pago ──▶ POST /payments/mercadopago/webhook/{public_id}
EasiAcc ──GET /v1/payments/{id} (token de la empresa)──▶ valida referencia, monto y moneda ──▶ contract_payment
```

## Seguridad
- **Tokens cifrados** con Fernet (`cryptography`) usando `PAYMENTS_TOKEN_KEYS` (llaves separadas por coma; la
  primera cifra, todas descifran → rotación sin pérdida). Nunca se devuelven por la API ni se registran en logs.
- **OAuth**: `state` aleatorio de un solo uso (se guarda solo su hash), caduca en 10 minutos y queda ligado a
  empresa y usuario; PKCE S256 (`MP_CONNECT_USE_PKCE`, activado por defecto).
- **Notificaciones**: no se confía en el contenido. Con el `public_id` del enlace se identifica la empresa y se
  consulta el pago en la API de Mercado Pago con el token de esa empresa; solo se acepta si su
  `external_reference` coincide con el enlace. Si `MP_CONNECT_WEBHOOK_SECRET` está configurado, además se valida
  `x-signature` (HMAC-SHA256 del manifiesto `id;request-id;ts`).
- **Idempotencia**: referencia `MP-{payment_id}` única por contrato; reintentos y notificaciones repetidas no
  duplican pagos.
- Montos: si el pago aprobado no coincide con el enlace (monto/moneda) o excede el saldo, se registra como
  `pending` con una nota y se notifica a la empresa para que lo resuelva; nunca se confirma de más.
- Permisos: conexión `billing.manage`; enlaces `contracts.update`; consulta `contracts.read`. Módulo
  `COMMERCIAL_PAYMENTS`. Todas las acciones administrativas se auditan (`record_audit`).
- Con la bandera apagada: no se puede conectar ni crear enlaces (`feature_disabled`); las notificaciones de
  enlaces ya creados se siguen procesando para no perder pagos.

## Datos (migración aditiva `c16000000001`)
- `tenant_payment_connections`: conexión por empresa (estado `active|revoked|error`, `mp_user_id`, `live_mode`,
  tokens cifrados, caducidad, quién y cuándo conectó/desconectó).
- `payment_oauth_states`: intentos de autorización (hash del `state`, verificador PKCE cifrado, caducidad, uso).
- `contract_payment_links`: enlaces de pago (`public_id`, `external_reference`, monto, moneda, tipo, preferencia,
  URL, estado `open|paid|cancelled|expired`, último estado de Mercado Pago, pago de contrato asociado).
- `contract_payments.status` admite además `refunded` (se amplía la restricción; no se modifica ningún dato).
- Bandera `payments.mercadopago_connect` sembrada **apagada**.

## Configuración (variables de entorno; secretos solo como secretos del entorno)
| Variable | Uso |
|---|---|
| `MP_CONNECT_CLIENT_ID` | ID de la aplicación de EasiAcc en Mercado Pago Developers |
| `MP_CONNECT_CLIENT_SECRET` | Secreto de la aplicación (**secreto**) |
| `MP_CONNECT_REDIRECT_URI` | URL de retorno registrada en la aplicación, p. ej. `https://demo.easiacc.com/api/v1/payments/mercadopago/oauth/callback` |
| `MP_CONNECT_WEBHOOK_BASE_URL` | Base pública de notificaciones, p. ej. `https://demo.easiacc.com/api/v1/payments/mercadopago/webhook` |
| `MP_CONNECT_WEBHOOK_SECRET` | Firma de notificaciones de la aplicación (opcional, **secreto**) |
| `MP_CONNECT_AUTH_URL` | Por defecto `https://auth.mercadopago.com/authorization` |
| `MP_CONNECT_USE_PKCE` | `1` (por defecto) si la aplicación tiene PKCE habilitado |
| `PAYMENTS_TOKEN_KEYS` | Llaves Fernet (**secreto**); generar con `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |

## Pendiente de verificar en sandbox
- Que la aplicación acepte `platform_id=mp` junto con PKCE y el dominio de autorización para México.
- Que las notificaciones a `notification_url` de una preferencia creada con el token del vendedor lleguen firmadas
  con el secreto de la aplicación (si no, se mantiene la validación por consulta a la API, que es suficiente).
- Prueba de punta a punta: conectar con un usuario de prueba vendedor, pagar con un usuario de prueba comprador,
  ver el pago confirmado en el contrato, en el recibo y en Finanzas; reembolsar desde el panel y ver `refunded`.
