"""AGENDA-CORE-01: registro de aplicaciones de EasiAcc Suite.

Fuente única (en código, como ``modules_registry``) de las aplicaciones de la suite, su estado comercial,
la terminología configurable de cada una y el catálogo de permisos de EasiAcc Agenda.

Estados:
- ``available``: producto lanzado; se puede contratar.
- ``preview``: en desarrollo; solo visible si su bandera de plataforma está encendida y solo la habilita la
  plataforma (asignación manual de una suscripción). **Nunca** se ofrece en el autoservicio de pago.
- ``coming_soon``: se muestra como «próximamente»; no se puede contratar ni abrir.

Reglas:
- Events conserva el comportamiento previo: cualquier organización activa puede abrirlo (sus límites siguen
  en ``billing_plan_entitlements`` y MOD-01).
- Los derechos (``feature_code``) de una app que no es Events llevan su prefijo (``agenda.``). El prefijo decide a
  qué suscripción (producto) se consulta; los códigos sin prefijo pertenecen a Events.
"""
from dataclasses import dataclass

AVAILABLE = "available"
PREVIEW = "preview"
COMING_SOON = "coming_soon"

DEFAULT_PRODUCT = "events"


@dataclass(frozen=True)
class SuiteApp:
    code: str
    name: str
    description: str
    icon: str
    status: str
    sort_order: int
    route: str | None = None           # ruta del frontend al abrir la app
    feature_flag: str | None = None    # bandera de plataforma requerida (apps en preview)
    access_feature: str | None = None  # derecho del plan que habilita la app (None = sin restricción)
    free_plan_code: str | None = None  # nivel gratuito del producto (None = sin nivel gratuito)


SUITE_APPS = (
    SuiteApp("events", "EasiAcc Events", "Clientes, eventos, cotizaciones, contratos, pagos e inventario.",
             "calendar-days", AVAILABLE, 10, route="/dashboard", free_plan_code="free"),
    SuiteApp("agenda", "EasiAcc Agenda", "Citas, reservaciones en línea, profesionales, servicios y sucursales.",
             "clock", PREVIEW, 20, route="/agenda", feature_flag="suite.agenda", access_feature="agenda.access"),
    SuiteApp("pos", "EasiAcc POS", "Punto de venta.", "shopping-cart", COMING_SOON, 30),
    SuiteApp("vet", "EasiAcc Vet", "Gestión para clínicas veterinarias.", "heart", COMING_SOON, 40),
    SuiteApp("crm", "EasiAcc CRM", "Prospectos y seguimiento comercial.", "users", COMING_SOON, 50),
    SuiteApp("services", "EasiAcc Services", "Órdenes de servicio.", "wrench", COMING_SOON, 60),
    SuiteApp("inventory", "EasiAcc Inventory", "Inventario independiente.", "archive", COMING_SOON, 70),
    SuiteApp("finance", "EasiAcc Finance", "Finanzas empresariales.", "banknotes", COMING_SOON, 80),
    SuiteApp("marketing", "EasiAcc Marketing", "Campañas y fidelización.", "megaphone", COMING_SOON, 90),
)

APPS_BY_CODE = {a.code: a for a in SUITE_APPS}
PRODUCT_CODES = frozenset(a.code for a in SUITE_APPS)

# Prefijos de derechos por producto. Los códigos sin prefijo conocido son de Events.
_FEATURE_PREFIXES = {a.code: f"{a.code}." for a in SUITE_APPS if a.code != DEFAULT_PRODUCT}


def product_for_feature(feature_code):
    """Producto (suscripción) que decide un derecho: ``agenda.x`` → ``agenda``; sin prefijo → ``events``."""
    if isinstance(feature_code, str):
        for product, prefix in _FEATURE_PREFIXES.items():
            if feature_code.startswith(prefix):
                return product
    return DEFAULT_PRODUCT


def free_plan_code(product):
    app = APPS_BY_CODE.get(product)
    return app.free_plan_code if app else None


# --------------------------------------------------------------------------------------------------------------
# Terminología configurable (por empresa y app). Lista cerrada de términos; textos cortos y sin HTML.
# --------------------------------------------------------------------------------------------------------------
TERMINOLOGY = {
    "agenda": {
        "professional": ("Profesional", "Profesionales"),
        "service": ("Servicio", "Servicios"),
        "appointment": ("Cita", "Citas"),
        "client": ("Cliente", "Clientes"),
        "branch": ("Sucursal", "Sucursales"),
        "resource": ("Recurso", "Recursos"),
    },
}

# Sugerencias por giro (solo se aplican si la empresa las elige; nunca otorgan acceso).
TERMINOLOGY_PRESETS = {
    "agenda": {
        "barbershop": {"professional": ("Barbero", "Barberos")},
        "beauty_salon": {"professional": ("Estilista", "Estilistas")},
        "spa": {"professional": ("Terapeuta", "Terapeutas"), "resource": ("Cabina", "Cabinas")},
        "nails": {"professional": ("Manicurista", "Manicuristas")},
        "tattoo": {"professional": ("Artista", "Artistas"), "appointment": ("Sesión", "Sesiones")},
        "fitness": {"professional": ("Entrenador", "Entrenadores"), "appointment": ("Sesión", "Sesiones")},
        "academy": {"professional": ("Instructor", "Instructores"), "appointment": ("Clase", "Clases"),
                    "client": ("Alumno", "Alumnos")},
        "auto_shop": {"professional": ("Técnico", "Técnicos"), "resource": ("Bahía", "Bahías")},
        "space_rental": {"professional": ("Responsable", "Responsables"), "resource": ("Espacio", "Espacios"),
                         "appointment": ("Reservación", "Reservaciones")},
    },
}

TERM_MAX_LENGTH = 40

# --------------------------------------------------------------------------------------------------------------
# Permisos de EasiAcc Agenda (catálogo). Se agregan a las plantillas de rol en ``members_service``.
# Prefijo ``agenda.`` para no chocar con permisos de Events (p. ej. ``finance.read``).
# --------------------------------------------------------------------------------------------------------------
AGENDA_PERMISSIONS = {
    "agenda.read": "Consultar agenda y citas",
    "agenda.create": "Crear citas",
    "agenda.update": "Modificar citas",
    "agenda.cancel": "Cancelar citas",
    "agenda.reschedule": "Reprogramar citas",
    "agenda.branches.manage": "Administrar sucursales y horarios",
    "agenda.resources.manage": "Administrar recursos",
    "agenda.services.manage": "Administrar servicios",
    "agenda.professionals.manage": "Administrar profesionales",
    "agenda.customers.read": "Consultar clientes de la agenda",
    "agenda.customers.manage": "Administrar clientes de la agenda",
    "agenda.payments.manage": "Registrar cobros de citas",
    "agenda.payments.refund": "Reembolsar cobros de citas",
    "agenda.commissions.manage": "Administrar comisiones",
    "agenda.reports.read": "Consultar reportes de la agenda",
    "agenda.reports.export": "Exportar reportes de la agenda",
    "agenda.settings.manage": "Configurar la agenda",
}

AGENDA_OPERATION_PERMISSIONS = ("agenda.read", "agenda.create", "agenda.update", "agenda.cancel",
                                "agenda.reschedule", "agenda.customers.read", "agenda.customers.manage")
AGENDA_READ_PERMISSIONS = ("agenda.read",)
