# Economía unitaria (Fase 0) — supuestos explícitos

**Precios vigentes (sin cambios):** Básico 299, Profesional 699, Empresarial 1,499 MXN/mes.
**Mezcla supuesta:** 50 % Básico, 35 % Profesional, 15 % Empresarial → **ARPU ≈ 619 MXN/mes**.
**Supuestos de costo:** servidor base 4 GB ≈ 24 USD; +1 nodo cada ~400 empresas; MySQL administrado o en nodo; Object
Storage desde 100 empresas; correo gratis hasta ~100 empresas; comisión de cobro de suscripciones ≈ 4 % (verificar);
tipo de cambio 18. **Excluye** salarios, soporte, marketing y costos variables de complementos (CFDI, WhatsApp, IA), que
deben cobrarse aparte.

| Empresas | MRR (MXN) | Infraestructura (MXN/mes) | Comisión de cobro | Margen bruto aprox. | Costo infra/empresa |
|---|---|---|---|---|---|
| 10 | 6,190 | ≈ 900 | ≈ 250 | ≈ 81 % | 90 |
| 25 | 15,475 | ≈ 900 | ≈ 620 | ≈ 90 % | 36 |
| 50 | 30,950 | ≈ 1,000 | ≈ 1,240 | ≈ 93 % | 20 |
| 100 | 61,900 | ≈ 1,600 | ≈ 2,480 | ≈ 93 % | 16 |
| 250 | 154,750 | ≈ 2,500 | ≈ 6,190 | ≈ 94 % | 10 |
| 500 | 309,500 | ≈ 3,800 | ≈ 12,380 | ≈ 95 % | 8 |
| 1,000 | 619,000 | ≈ 6,500 | ≈ 24,760 | ≈ 95 % | 6.5 |

**Punto de equilibrio** de infraestructura: ≈ 2 empresas pagando. El equilibrio real depende de soporte y adquisición
(CAC), que aún no se miden (ver métricas SaaS en S1).

**Requieren límites o complementos:** CFDI (por timbre), WhatsApp (por conversación), IA (por tokens), almacenamiento de
fotos/evidencias, mapas con proveedor de pago, usuarios adicionales.
