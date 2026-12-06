"""CFDI-01: subconjunto de catálogos del SAT (CFDI 4.0) para los datos fiscales del receptor.

Solo lo necesario para facturar una suscripción: régimen fiscal (``c_RegimenFiscal``) con el tipo de persona al que
aplica y los usos del CFDI que se ofrecen (``c_UsoCFDI``: G03 y S01). El contador debe validar esta lista antes del
lanzamiento; agregar un uso aquí no cambia ninguna factura ya timbrada.
"""
import re

# código: (descripción, aplica a persona física, aplica a persona moral)
TAX_REGIMES = {
    "601": ("General de Ley Personas Morales", False, True),
    "603": ("Personas Morales con Fines no Lucrativos", False, True),
    "605": ("Sueldos y Salarios e Ingresos Asimilados a Salarios", True, False),
    "606": ("Arrendamiento", True, False),
    "607": ("Régimen de Enajenación o Adquisición de Bienes", True, False),
    "608": ("Demás ingresos", True, False),
    "610": ("Residentes en el Extranjero sin Establecimiento Permanente en México", True, True),
    "611": ("Ingresos por Dividendos (socios y accionistas)", True, False),
    "612": ("Personas Físicas con Actividades Empresariales y Profesionales", True, False),
    "614": ("Ingresos por intereses", True, False),
    "615": ("Régimen de los ingresos por obtención de premios", True, False),
    "616": ("Sin obligaciones fiscales", True, False),
    "620": ("Sociedades Cooperativas de Producción que optan por diferir sus ingresos", False, True),
    "621": ("Incorporación Fiscal", True, False),
    "622": ("Actividades Agrícolas, Ganaderas, Silvícolas y Pesqueras", False, True),
    "623": ("Opcional para Grupos de Sociedades", False, True),
    "624": ("Coordinados", False, True),
    "625": ("Régimen de las Actividades Empresariales con ingresos a través de Plataformas Tecnológicas", True, False),
    "626": ("Régimen Simplificado de Confianza", True, True),
}

# código: (descripción, regímenes con los que se permite)
CFDI_USES = {
    "G03": ("Gastos en general",
            frozenset({"601", "603", "606", "612", "620", "621", "622", "623", "624", "625", "626"})),
    "S01": ("Sin efectos fiscales", frozenset(TAX_REGIMES)),
}

# RFC: 3 letras (moral) o 4 (física), fecha AAMMDD y homoclave de 3 caracteres.
RFC_RE = re.compile(r"^([A-ZÑ&]{3,4})(\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])([A-Z\d]{2}[A\d])$")
GENERIC_RFCS = frozenset({"XAXX010101000", "XEXX010101000"})
POSTAL_CODE_RE = re.compile(r"^\d{5}$")


def person_type(rfc):
    """``moral`` (12 caracteres) o ``fisica`` (13)."""
    return "moral" if len(rfc) == 12 else "fisica"


def regime_allowed(regime, rfc):
    entry = TAX_REGIMES.get(regime)
    if entry is None:
        return False
    return entry[1] if person_type(rfc) == "fisica" else entry[2]


def use_allowed(use, regime):
    entry = CFDI_USES.get(use)
    return entry is not None and regime in entry[1]


def catalog():
    return {
        "tax_regimes": [{"code": c, "name": n, "fisica": f, "moral": m} for c, (n, f, m) in TAX_REGIMES.items()],
        "cfdi_uses": [{"code": c, "name": n, "regimes": sorted(r)} for c, (n, r) in CFDI_USES.items()],
    }
