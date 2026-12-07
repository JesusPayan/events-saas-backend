# AGENDA-EXPORT-01 — Exportar reportes de Agenda a Excel

Elemento P1 del backlog («exportación CSV/Excel»; el CSV ya existía desde AGENDA-DASH-01). Rama
`feature/AGENDA-EXPORT-01` en ambos repositorios.

## Alcance
| Ruta (`/api/v1`) | Permiso | Contenido |
|---|---|---|
| `GET /agenda/reports/appointments.xlsx` | `agenda.reports.export` | Igual que `appointments.csv` (hoja «Citas») |
| `GET /agenda/reports/payments.xlsx` | `agenda.reports.export` | Igual que `payments.csv` (hoja «Cobros») |

- Mismos filtros (`from`, `to`, `branch_id`, `professional_id`, `status` en citas), mismo límite (5,000 filas,
  `422 export_too_large`) y mismos errores que el CSV: ambas versiones salen de `appointments_export` y
  `payments_export`; no hay otra consulta.
- Importes (precio, cobrado neto, importe, reembolsado, neto) como **números** con formato `#,##0.00`; fechas y horas
  locales de la sucursal como texto, igual que el CSV.
- Texto que empieza con `=`, `+`, `-` o `@` se guarda con `'` al frente (no se ejecuta como fórmula), con el mismo
  `build_excel` que usa inventario. Se agregó el argumento opcional `number_columns`; inventario no cambia.
- `Cache-Control: no-store` y nombre de archivo `citas_<desde>_<hasta>.xlsx` / `cobros_citas_<desde>_<hasta>.xlsx`.
- Sin migraciones, banderas ni variables nuevas. Documentado en `openapi.json`.

## Frontend
En el tablero de Agenda, tarjeta «Exportar»: botones «Citas (Excel)» y «Cobros (Excel)» junto a los CSV; usan el mismo
periodo y filtros. Solo se muestran con `agenda.reports.export` (el servidor lo vuelve a validar).

## Pruebas
- Backend: `tests/test_agenda_export01.py` (3): contenido, números y protección contra fórmulas, filtro por estado y
  error de estado inválido, cobros con reembolso, aislamiento entre empresas, 401 sin sesión y 403 sin permiso. La
  barrida de seguridad de `tests/test_agenda_qa01_security.py` incluye las dos rutas nuevas. Suite completa: 895 passed.
- Frontend: `tests/agenda-dash01.test.mjs` (ajustada + 1 nueva). `npm test`: 157.
- Recorrido con navegador contra la base de desarrollo: descarga de Citas (Excel), Cobros (Excel) y Citas (CSV); el
  archivo de citas abre con importes numéricos y el nombre de cliente «=Prueba Excel» neutralizado. Sin errores de
  consola. La base de desarrollo quedó como estaba.
