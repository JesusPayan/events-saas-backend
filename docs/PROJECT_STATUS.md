# Estado del proyecto — EasiAcc Events

Fecha: 2026-12-07 · Rama base: `development` · Versión en release: **backend v1.8.0**, **frontend v1.8.0** (EasiAcc Suite y
EasiAcc Agenda, apagada con `suite.agenda`); anterior publicada: v1.7.0.

**Estado: LISTO PARA STAGING · NO LISTO PARA PRODUCCIÓN.** El código está validado; faltan infraestructura,
configuraciones externas, CFDI y revisiones legales (ver §4).

## 1. Evidencia de la versión actual

| Verificación | Resultado |
|---|---|
| Backend `pytest` (MySQL 8.0 + API de pruebas en :5001) | **892 pasan** (2026-12-07, `development` con todo fusionado) |
| Migraciones | Solo aditivas; cada una con upgrade → downgrade → upgrade; cadena `c32 → c18 → c32` sin errores; cabeza única `c32000000001`; `flask db check` limpio |
| `pip-audit -r requirements.txt` | Sin vulnerabilidades conocidas (2026-12-07) |
| Frontend `npm test` / build de producción | **156 pasan** / compila (única advertencia conocida, ver §5) |
| `npm audit --omit=dev` (dependencias que se despliegan) | 0 vulnerabilidades (2026-12-07) |
| Playwright E2E-04 (kits, listas, cotización por enlace, pipeline) | 3/3 pasan; 9/9 con 3 repeticiones, contra `crm_events_test` |
| Playwright E2E de Agenda y regresión de Events (AGENDA-QA-01) | Ver `docs/agenda/AGENDA-QA-01.md` (la única falla requiere Mailpit) |
| CI en `development` y `master` | Backend (pytest MySQL + regresión de seguridad de contratos) y frontend en verde |

## 2. Funcionalidades

Leyenda: **D** desarrollada · **V** validada con pruebas automatizadas y/o navegador · **S** probada en sandbox ·
**P** configurada en producción.

| Módulo | Estado | Notas |
|---|---|---|
| Registro, login, multiempresa, miembros, roles e invitaciones | D · V | Requiere SMTP en producción |
| Roles de plataforma (dueño, administrador, promotor, Finanzas) | D · V | Soporte y Auditoría siguen reservados |
| Giros comerciales y módulos por empresa (MOD-01) | D · V | |
| Clientes, eventos, calendario | D · V | |
| Inventario: reservas, movimientos, incidencias, cargos, reposición, alertas, reportes | D · V | |
| Kits, tiempos de preparación/limpieza y apartados temporales (INV-ADV-01/02) | D · V | Prueba concurrente sin sobreventa en MySQL |
| Listas de preparación y de carga en PDF (LOG-ADV-01) | D · V | |
| Logística (preparación, despacho, entrega) | D · V | La devolución se registra en operaciones de inventario |
| Catálogo de servicios, proveedores y red entre organizaciones | D · V | |
| Cotizaciones (PDF), kits en cotizaciones (INV-ADV-03) | D · V | |
| Edición con versiones, duplicado y plantillas (SALES-ADV-02) | D · V | Cotizaciones con partidas de la red se duplican en lugar de editarse |
| Cotización interactiva por enlace (CUSTOMER-PORTAL-01) | D · V | Aceptación simple (nombre + confirmación): **pendiente revisión legal** |
| Pipeline de ventas (SALES-ADV-01) | D · V | |
| Contratos, firma electrónica (OTP), pagos y comprobantes | D · V | Comprobantes **no fiscales** |
| Mi página web: sitio público, catálogo, solicitudes y prospectos (WEB-01) | D · V | Plan Empresarial; requiere host público y SMTP |
| Finanzas de la empresa y de EasiAcc (FIN-01), métricas SaaS | D · V | Métricas indicativas hasta validar el webhook |
| Suscripciones con Mercado Pago | D · V · **S** | Cobro real en sandbox verificado (2026-11-22). **Webhook pendiente de validar** con URL fija |
| Plan Gratuito y límites por plan | D · V | Activar `BILLING_ENFORCE_ENTITLEMENTS=true` tras sembrar el catálogo |
| Administración de empresas (desactivar, archivar, restaurar) | D · V | |
| CFDI de los cobros de EasiAcc (CFDI-01) | D (base) | **Requisito de lanzamiento**; base lista (`billing.cfdi` apagada), espera PAC (D-11) y datos fiscales |
| EasiAcc Suite: selector de apps, productos y terminología (AGENDA-CORE-01) | D · V | Bandera `suite.agenda` **apagada** |
| EasiAcc Agenda: sucursales, servicios, profesionales, disponibilidad, citas, calendario, series | D · V | Sin planes con precio (D-09) |
| Agenda: página pública de reservas y políticas del negocio | D · V | Aviso de privacidad del negocio; **pendiente revisión legal** |
| Agenda: cobros de citas y anticipos con Mercado Pago | D · V | Anticipos en línea dependen de PAY-01 (apagado) |
| Agenda: avisos por correo; WhatsApp | D · V | WhatsApp apagado (`agenda.whatsapp`, plantillas pendientes) |
| Agenda: tablero, reportes CSV, lista de espera, comisiones | D · V | |
| Panel instalable (PWA) | D · V | Solo página «Sin conexión»; no funciona sin red a propósito |
| Despliegue opción A (Linode) | D · V (local) | **P pendiente**: no hay recursos creados |

## 3. Registro de riesgos

| # | Riesgo | Impacto | Probabilidad | Mitigación / estado |
|---|---|---|---|---|
| R1 | Webhook de Mercado Pago no llega en producción | Alto: suscripciones no se activan solas | Media | Validar en staging con URL fija; conciliación diaria como respaldo |
| R2 | Textos legales no publicados (aviso de privacidad LFPDPPP, términos, red y aceptación en línea) | Alto (legal) | Alta si no se atiende | Borradores en frontend `docs/legal/`; revisión de abogado antes de abrir registro público |
| R3 | Marca EasiAcc sin registro ante el IMPI | Medio | Media | Búsqueda en MARCia (clases 9, 35, 42) y solicitud de registro |
| R4 | Correo transaccional sin configurar | Alto: no llegan invitaciones, recuperaciones ni notificaciones | Alta | Contratar proveedor; SPF, DKIM y DMARC en Cloudflare |
| R5 | Historial de Git con secretos antiguos (`.env` de noviembre) | Medio | Baja (credenciales rotadas) | Rotación confirmada por el propietario |
| R6 | Restauración de backups no probada en producción | Alto | Media | `restore-check.sh` semanal; prueba manual antes del lanzamiento |
| R7 | Un solo servidor (opción A) | Medio | Baja | Backups + MySQL administrado con PITR; monitoreo externo |
| R8 | Sin CFDI para los cobros de EasiAcc | Alto (fiscal) | Alta | CFDI-01 bloquea el lanzamiento (ver `docs/project/LAUNCH-FINDINGS-v1.4.0.md`) |
| R9 | Herramientas de desarrollo del frontend con avisos de `npm audit` | Bajo (no se despliegan) | — | Se resuelven al subir a Angular CLI 22 (cambio mayor, a decidir) |

## 4. Bloqueadores de producción (requieren al propietario)

1. **CFDI-01**: PAC, datos fiscales de EasiAcc, credenciales de sandbox y política para empresas sin datos fiscales.
2. Crear recursos en Linode (servidor, firewall, MySQL administrado, Object Storage) y DNS en Cloudflare.
3. Credenciales de producción de Mercado Pago y webhook validado.
4. Correo transaccional con dominio verificado.
5. Aviso de privacidad y términos aprobados por un abogado (incluye red entre organizaciones y aceptación en línea).
6. Backups activos y una restauración probada.
7. Monitoreo externo de `/api/v1/health` y `/api/v1/ready`.

Decisiones vigentes del propietario: `docs/project/LAUNCH-FINDINGS-v1.4.0.md`. Guías de migración por versión:
`docs/operations/MIGRATION-v1.*.md`. Roadmap competitivo: `docs/competitive/`.

## 5. Pendientes no bloqueantes

- **S5 entregado en v1.7.0**: cobros con el Mercado Pago de cada empresa (PAY-01, OAuth, comisión 0 %; **apagado**
  con `payments.mercadopago_connect` hasta la revisión legal de `PAY-01_CLAUSULAS_BORRADOR.md` y la prueba en el
  sandbox de Mercado Pago, que requiere la aplicación de EasiAcc y sus credenciales), calendario de pagos (PAY-02),
  recordatorios internos (PAY-03) y plantillas de contrato (CTR-01). Recordatorios por correo al cliente final:
  pendientes de decisión del dueño.
- Advertencia del build del frontend («2 rules skipped»): proviene del plugin de Flowbite 4.0.2 (`:hover` anidado en
  `::file-selector-button`); la regla descartada no cambia el aspecto. Sin versión corregida publicada al 2026-12-02.
- Subir Angular CLI a la versión 22 para cerrar los avisos de `npm audit` de desarrollo (cambio mayor).
- Devolución como estado propio de las órdenes logísticas.
- Refinar el logotipo con un diseñador antes de imprimir material o registrarlo.
