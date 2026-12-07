# ADR-001 — EasiAcc Suite como monolito modular sobre el backend de Events

- **Estado:** Aceptado — 2026-12-04 (decisiones D-01, D-02, D-04 a D-08 de `docs/agenda/FASE-0-DIAGNOSTICO.md`).
- **Contexto:** Existe `agenda-saas`, una aplicación de agenda independiente (identidad, empresas, planes y cobros
  propios; UUID; Celery + Redis). La suite debe permitir cambiar entre Events y Agenda sin volver a iniciar sesión,
  con una sola facturación y sin duplicar infraestructura.

## Decisión

1. EasiAcc Agenda se construye **dentro** de `events-saas-backend` y `event-saas-frontend` como un dominio más.
2. El «Core» (identidad, empresas, membresías, roles, módulos MOD-01, planes, pagos, auditoría, notificaciones) se
   **reutiliza donde está**; no hay refactorización masiva ni microservicios. Lo nuevo de la suite vive en
   `app/suite_registry.py`, `app/services/suite_service.py`, `app/api/suite.py` y `app/models/suite.py`.
3. El código y las pruebas de `agenda-saas` (rama `feature/fase-10-produccion`) se **portan** (UUID → BIGINT,
   Pydantic → validación del estilo del proyecto, Celery → cron + tablas de trabajo) citando el commit de origen.
   `agenda-saas` queda como repositorio donante de solo lectura.
4. Catálogo de apps en código (`SUITE_APPS`): `events` disponible, `agenda` en **vista previa** (bandera de plataforma
   `suite.agenda`, apagada; solo la habilita la plataforma) y el resto «próximamente», nunca contratables.
5. El acceso a una app se decide en el servidor (`suite_service.app_access` y el decorador `require_app`, que va
   debajo de `tenant_permission`). Events conserva su comportamiento: abierto para toda organización activa.
6. Permisos de Agenda con prefijo `agenda.` (catálogo `AGENDA_PERMISSIONS`) para no chocar con los de Events.
7. Sucursales serán entidad Core (`branches`) y Agenda reutilizará `clients` con una tabla de extensión (S2+).
8. Tareas en segundo plano: cron + tablas de trabajo (ADR-C03). Sin Celery.
9. Se mantiene la sesión actual (token firmado ligado a la contraseña); MFA y sesiones revocables quedan como P1.

## Consecuencias

- (+) Un solo login, una sola facturación, una sola auditoría; cambio de app sin re-login (misma SPA y mismo token).
- (+) Las 512 pruebas previas de Events actúan como red de seguridad en cada PR de Agenda.
- (−) Los repos se llaman `event(s)-saas-*`; renombrarlos queda fuera de alcance por ahora.
- (−) La portación exige adaptar código probado; se mitiga portando también sus pruebas.
