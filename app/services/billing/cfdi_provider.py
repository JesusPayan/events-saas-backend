"""CFDI-01: adaptador al PAC (proveedor autorizado de certificación). **El PAC aún no se elige (D-11).**

``CFDI_PROVIDER``:
- ``disabled`` (por defecto): no timbra; las facturas quedan en cola.
- ``fake``: solo pruebas y desarrollo. Devuelve un folio de prueba (``test_mode``), nunca un CFDI válido ante el SAT.

Cuando se elija el PAC se agrega su adaptador aquí con la misma interfaz (``stamp``/``cancel``), credenciales como
secreto del entorno y su sandbox. Los certificados (CSD) se cargan en el PAC, nunca en EasiAcc (ADR-C05).
"""
import uuid as uuidlib

from flask import current_app

BACKENDS = ("disabled", "fake")
OUTBOX = []  # adaptador ``fake``: lo timbrado, para pruebas


class CfdiProviderError(Exception):
    def __init__(self, message, *, retryable=True):
        super().__init__(message)
        self.retryable = retryable


def backend():
    value = (current_app.config.get("CFDI_PROVIDER") or "disabled").strip().lower()
    return value if value in BACKENDS else "disabled"


def available():
    return backend() != "disabled"


def stamp(payload):
    """Timbra un CFDI de ingreso. Devuelve ``{"uuid", "provider_invoice_id", "test_mode"}``."""
    name = backend()
    if name == "fake":
        folio = str(uuidlib.uuid4()).upper()
        OUTBOX.append({"uuid": folio, "payload": payload})
        return {"uuid": folio, "provider_invoice_id": f"fake-{len(OUTBOX)}", "test_mode": True}
    raise CfdiProviderError("provider_disabled")


def cancel(folio, reason_code):
    if backend() == "fake":
        OUTBOX.append({"cancel": folio, "reason": reason_code})
        return {"status": "canceled"}
    raise CfdiProviderError("provider_disabled")
