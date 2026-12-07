# AGENDA-QA-01 — Sprint 14: seguridad, rendimiento, E2E, regresión de Events, documentación y staging

Cierre de calidad de EasiAcc Agenda antes de encenderla en un entorno real. **No se desplegó nada ni se crearon
recursos:** staging queda preparado (configuración y runbook) y requiere la autorización del dueño.

## Alcance entregado

| Entregable | Estado |
|---|---|
| Barrido automático de seguridad de **todas** las rutas privadas de Agenda | Implementado y probado |
| Mediciones de rendimiento con ~24 mil citas en MySQL y corrección de consultas N+1 | Implementado y medido |
| Prueba que impide volver al N+1 (número de consultas constante) | Implementado y probado |
| E2E de Agenda (Playwright): panel por API y página pública con navegador | Implementado y ejecutado |
| Regresión E2E de Events y suites completas | Ejecutada (ver resultados) |
| `flask e2e grant-agenda` (solo `FLASK_ENV=test` + `crm_events_test`) | Implementado y probado |
| Runbook de operación (`OPERACION-AGENDA.md`), cron y variables de entorno, configuración de staging | Documentado; sin desplegar |

## 1. Seguridad

`tests/test_agenda_qa01_security.py` recorre el mapa de rutas de Flask (no una lista a mano): una ruta nueva bajo
`/api/v1/agenda/` entra sola al barrido. Hoy son **71 combinaciones método-ruta (52 rutas)**.

| Comprobación | Resultado |
|---|---|
| Sin sesión → 401 en las 71 | Pasa |
| Empresa sin suscripción de Agenda → 403 en las 71, también en lecturas; sin `X-Tenant-ID` → 400/403 | Pasa |
| Otra empresa con Agenda usando los ids de la primera (sucursal, servicio, profesional, excepción, ausencia, recurso, categoría, bloqueo, cita, cliente, cobro, serie) → nunca 2xx, lecturas 404, el nombre del cliente nunca aparece en la respuesta y los datos de la primera no cambian | Pasa (36+ rutas con id) |
| Listados y reportes con filtros por ids ajenos (citas, calendario, disponibilidad, tablero, CSV, corte de caja, clientes, recursos, bloqueos) → sin datos de la otra empresa | Pasa |

Además, revisado:
- Las 9 rutas públicas `/api/v1/public/agenda/*` tienen límite por IP (`@limiter.limit`); la reserva, además, por página.
- `pip-audit`: sin vulnerabilidades conocidas. `npm audit --omit=dev`: 0.
- El token del enlace privado de la cita va en el `#fragmento` del navegador y en el cuerpo de las peticiones, nunca
  en la URL de la API (lo verifica también el E2E).

## 2. Rendimiento

Script de medición fuera del repositorio. Datos: 1 empresa, 3 sucursales, 12 profesionales, 10 servicios, 2,000
clientes, **23,892 citas** (300 días atrás y 60 adelante) y 16,950 cobros, en MySQL 8 local (contenedor de
desarrollo, no un servidor de producción). Mediana de 5 corridas con el cliente de pruebas de Flask y número de
consultas SQL por petición. La base de pruebas se respaldó antes y se restauró después.

| Operación | Antes | Consultas antes | Después | Consultas después |
|---|---|---|---|---|
| Disponibilidad 7 días (sucursal y servicio) | 67 ms | 47 | 69 ms | 47 |
| Calendario semana (sucursal) | 83 ms | 78 | 54 ms | 50 |
| Calendario día (sucursal) | 107 ms | 78 | 54 ms | 50 |
| **Lista de citas 30 días** | **962 ms** | **1,513** | **50 ms** | **14** |
| Tablero 30 días | 571 ms | 221 | 498 ms | 221 |
| Tablero 62 días (máximo) | 882 ms | 221 | 953 ms | 221 |
| CSV de citas 31 días | 65 ms | 15 | 65 ms | 15 |
| **Corte de caja 31 días** | **3,206 ms** | **5,172** | **209 ms** | **23** |
| Búsqueda de clientes | 13 ms | 9 | 16 ms | 9 |
| Perfil de cliente | 40 ms | 45 | 22 ms | 17 |
| Finanzas de la empresa (mes) | 23 ms | 13 | 30 ms | 13 |
| Reservar una cita (panel) | — | — | 53 ms | 68 |

La medición de la reserva falló en la primera corrida por un error del script (clave de idempotencia inválida), por
eso no tiene valor «antes».

Corrección: `agenda_booking_service.prefetch(rows)` carga por lotes (de 500) profesionales, clientes, sucursales y el
primer concepto de cada cita; `serialize_appointment(..., preloaded=...)` lo usa en lugar de consultar por cita. Se
aplica en la lista de citas, el calendario, el perfil del cliente, las series y el corte de caja (que además carga
los reembolsos por lotes). Las respuestas no cambian (mismo contrato de API).
`tests/test_agenda_qa01_performance.py` fija que la lista, el corte de caja y el calendario hacen el mismo número de
consultas con 2 que con 9 citas.

Pendiente de observar (no bloquea): el tablero hace 221 consultas **constantes** (no crecen con las citas) y tarda
< 1 s con el rango máximo de 62 días. Si en producción se vuelve lento, el siguiente paso es agregar por SQL en lugar
de por día.

## 3. E2E (Playwright) y regresión de Events

`event-saas-frontend/eventos-e2e-playwright/e2e/specs/agenda-flows.spec.ts`:

1. **E2E-AGENDA-01** (API): sucursal, servicio y profesional; reserva con `Idempotency-Key` (repetir devuelve la misma
   cita), segundo intento al mismo horario → 409 `slot_unavailable`; otra empresa con Agenda no lee (404), no cancela
   y su lista está vacía; cancelar libera el horario.
2. **E2E-AGENDA-02** (navegador): se publica la página de reservas; un visitante sin sesión elige servicio y horario,
   llena sus datos (la casilla de aceptación nunca viene marcada) y reserva; el enlace privado lleva el token en el
   `#fragmento`; el negocio ve la cita en `/agenda/appointments`; el cliente abre su enlace y cancela.

Activar Agenda exige suscripción y bandera, que solo crea la plataforma. Para las pruebas existe
`flask e2e grant-agenda <empresa>`, que se niega a correr salvo con `FLASK_ENV=test` y la base MySQL
`crm_events_test` (plan inactivo `e2e-agenda` sin cobro, fuera del catálogo). Sin las variables `E2E_AGENDA_GRANT` y
`E2E_BACKEND_DIR` las pruebas de Agenda se omiten.

Resultado de la corrida completa (Flask `:5000` con `FLASK_ENV=test`, Angular `:4200`, Chromium):
**20 pasan, 1 omitida (`receipts-existing`, requiere un pago confirmado previo), 1 falla.** La falla es `E2E-03-05`, que necesita Mailpit en `:8025` (no disponible en este
entorno; no relacionada con Agenda). Pasan los E2E de Events: autenticación, firma comercial, recibos, kits, listas de
preparación, cotización por enlace y pipeline.

Suites completas: backend **877 passed** (SQLite + integración MySQL con la API en `:5001`; 17 pruebas nuevas),
frontend `npm test` **145** y `npm run build` correcto.

## 4. Aceptación en staging (cuando se autorice)

Con `docs/agenda/OPERACION-AGENDA.md` §4:

- [ ] Migraciones al día (`flask db current` = cabeza) en la base de staging, nunca la de producción.
- [ ] Cron de Agenda y CFDI instalados; primera corrida sin errores en `/var/log/eventos-agenda.log`.
- [ ] `suite.agenda` encendida solo en staging; plan de prueba en `/platform/plans`; empresa de prueba suscrita.
- [ ] Sucursal, horario, servicio y profesional; disponibilidad correcta en la zona horaria de la sucursal.
- [ ] Reserva desde el panel, calendario (arrastrar para reagendar), walk-in y bloqueo.
- [ ] Página pública con QR: reserva desde un celular, enlace privado, cancelación y cambio de horario.
- [ ] Aviso por correo (SMTP de prueba) y WhatsApp en modo `console`.
- [ ] Anticipo con Mercado Pago de **prueba** (`payments.mercadopago_connect` solo en staging); webhook y conciliación.
- [ ] Corte de caja, tablero y CSV con los datos de prueba.
- [ ] Factura CFDI con `CFDI_PROVIDER=fake` (marcada «Prueba», sin validez fiscal).
- [ ] Apagar `suite.agenda` y comprobar que Agenda se cierra sin perder datos (rollback funcional).

## Decisiones pendientes del dueño (no bloquean el código)

- **D-09:** planes y precios de Agenda (no se inventaron; `agenda-beta` es solo de desarrollo).
- **D-11:** PAC para CFDI y datos fiscales del emisor (los define el contador).
- **D-10:** lanzar con el anticipo en línea apagado si la revisión legal de PAY-01 no concluye.
- **D-12:** dedicación semanal y fecha objetivo de la beta.
- Revisión legal de los textos de privacidad y términos del portal de reservas.
- Plantillas de WhatsApp aprobadas por Meta antes de `AGENDA_WHATSAPP_BACKEND=cloud_api`.
- Autorización para crear el entorno de staging (servidor, base y dominio) y para encender banderas en producción.

## Pruebas

```bash
pytest tests/test_agenda_qa01_security.py tests/test_agenda_qa01_performance.py tests/test_agenda_qa01_e2e_cli.py
```
