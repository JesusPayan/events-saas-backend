# EasiAcc Web — Costos y propuesta comercial

## Supuestos (verificar con los precios vigentes de cada proveedor)
- Tipo de cambio 18 MXN/USD. Linode compartido 4 GB ≈ 24 USD/mes (incluye transferencia). Object Storage ≈ 5 USD/mes
  por 250 GB y 1 TB de salida. Brevo gratis hasta 300 correos/día; plan de pago desde ≈ 9–25 USD/mes.
- Por empresa: 100 MB de imágenes en promedio (cuota 150 MB), 1,000 visitas/mes de ≈ 1.5 MB (WebP), 30 solicitudes/mes
  (2 correos cada una). Turnstile gratuito. Sin WhatsApp API ni dominios propios (fase 3).
- Precio vigente del plan Empresarial: 1,499 MXN/mes (no se modifica).

## Escenarios (costo incremental del módulo, MXN/mes)

| Empresas | Infraestructura | Correo | Total | Por empresa | Ingreso potencial* | Margen bruto |
|---|---|---|---|---|---|---|
| 10 | 0 (servidor actual) | 0 | ≈ 0–90 | ≈ 9 | 14,990 | ≈ 99 % |
| 50 | 90 (Object Storage) | 0 | ≈ 180 | ≈ 4 | 74,950 | ≈ 99 % |
| 100 | 180 | 180 | ≈ 360 | ≈ 4 | 149,900 | ≈ 99 % |
| 500 | 610 (+1 nodo) | 450 | ≈ 1,100 | ≈ 2 | 749,500 | ≈ 99 % |
| 1,000 | 1,330 (+2 nodos) | 1,170 | ≈ 2,500 | ≈ 2.5 | 1,499,000 | ≈ 99 % |

\* Si todas las empresas con página pagan Empresarial. El ingreso **incremental** real es el de las empresas que suben
de plan por este módulo. Punto de equilibrio: con la primera empresa Empresarial se cubre el costo variable; el costo
dominante es el **soporte** (acompañar la configuración: ≈ 1–2 h por empresa).

## Límites recomendados
150 MB y 80 imágenes por empresa; 8 MB por foto; 200 solicitudes/día por empresa; 5 envíos/min por IP.

## Propuesta comercial (sin aplicar)
- Mensaje: «Tu propia página web y tu sistema de gestión de eventos en una sola suscripción».
- Diferenciación: Básico y Profesional sin página; Empresarial con página, catálogo, galería, solicitudes y QR.
- Opción a evaluar: complemento «Página web» para Profesional (p. ej. +300–400 MXN/mes) para capturar empresas que no
  necesitan todo Empresarial; y dominio propio como extra en fase 3. **Requiere decisión del propietario.**
