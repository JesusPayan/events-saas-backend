# CTR-01 — Plantillas de contrato (S5)

Cláusulas reutilizables por empresa con variables que se llenan con los datos del contrato.

## Reglas
- Variables `{{grupo.campo}}` de una lista cerrada (`GET /contract-templates` la devuelve con su descripción):
  empresa, cliente (nombre, correo, teléfono, dirección), evento (nombre, tipo, fecha, hora, lugar, invitados),
  contrato (número, fecha, total, moneda), cotización (número y **condiciones**) y `calendario_pagos` (PAY-02).
  Una variable desconocida se rechaza al guardar (`unknown_variables`).
- El texto se **renderiza y se guarda** en `contracts.terms_conditions`: cambiar o archivar la plantilla no altera
  contratos existentes.
- Al crear el contrato desde la cotización (`POST /contracts`, campo opcional `template_id`):
  plantilla indicada → predeterminada de la empresa → términos de la cotización (comportamiento anterior).
  Para conservar las condiciones de la cotización dentro de una plantilla, usar `{{cotizacion.condiciones}}`.
- `PUT /contracts/{id}/terms` (plantilla o texto libre) solo en contratos **en borrador sin invitaciones de firma**
  (vigentes o históricas). Si ya hay un documento final, la respuesta indica `requires_new_document` para generar
  una nueva versión antes de enviar a firma.
- Una sola plantilla predeterminada por empresa; archivar es baja lógica. Todo se audita.
- Permisos: lectura `contracts.read`; escritura `contracts.update`. Módulo `COMMERCIAL_CONTRACTS`.
- El texto de las plantillas lo redacta cada empresa; EasiAcc no provee cláusulas legales.
