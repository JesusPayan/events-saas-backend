"""AGENDA-NOTIF-01: adaptador de WhatsApp para los avisos de Agenda (basado en el de agenda-saas).

Backends (``AGENDA_WHATSAPP_BACKEND``):
- ``disabled`` (por defecto): no se ofrece WhatsApp.
- ``memory`` / ``console``: desarrollo y pruebas; no envían nada (``memory`` guarda en ``OUTBOX``).
- ``cloud_api``: WhatsApp Business Cloud API de Meta, ``POST /{version}/{phone_number_id}/messages`` con una PLANTILLA
  aprobada (los mensajes que inicia el negocio fuera de la ventana de 24 h la requieren). Sin token ni número no envía.
"""
import logging
import re
import uuid

import requests
from flask import current_app

log = logging.getLogger(__name__)
OUTBOX = []
BACKENDS = ("disabled", "memory", "console", "cloud_api")


class WhatsAppError(Exception):
    def __init__(self, message, *, retryable=True):
        super().__init__(message)
        self.retryable = retryable


def backend():
    value = current_app.config.get("AGENDA_WHATSAPP_BACKEND") or "disabled"
    return value if value in BACKENDS else "disabled"


def configured():
    name = backend()
    if name == "cloud_api":
        cfg = current_app.config
        return bool(cfg.get("AGENDA_WHATSAPP_TOKEN") and cfg.get("AGENDA_WHATSAPP_PHONE_NUMBER_ID"))
    return name in ("memory", "console")


def to_e164_digits(phone, default_cc="52"):
    """Dígitos E.164 sin «+». 10 dígitos se toman como número de México."""
    if not phone or not isinstance(phone, str):
        return None
    digits = re.sub(r"\D", "", phone)
    if phone.strip().startswith("+"):
        return digits if 8 <= len(digits) <= 15 else None
    if len(digits) == 10:
        return default_cc + digits
    if 11 <= len(digits) <= 15:
        return digits
    return None


def send_template(to_digits, template_name, language, params):
    """Envía una plantilla aprobada. Devuelve el id del mensaje del proveedor."""
    name = backend()
    payload = {
        "messaging_product": "whatsapp", "to": to_digits, "type": "template",
        "template": {"name": template_name, "language": {"code": language},
                     "components": [{"type": "body",
                                     "parameters": [{"type": "text", "text": str(p)[:1000]} for p in params]}]},
    }
    if name == "memory":
        OUTBOX.append(payload)
        return f"mem-{uuid.uuid4().hex[:12]}"
    if name == "console":
        log.info("whatsapp_console template=%s params=%d", template_name, len(params))
        return f"console-{uuid.uuid4().hex[:12]}"
    if name != "cloud_api" or not configured():
        raise WhatsAppError("whatsapp_unavailable", retryable=False)
    cfg = current_app.config
    url = (f"https://graph.facebook.com/{cfg.get('AGENDA_WHATSAPP_API_VERSION') or 'v21.0'}/"
           f"{cfg['AGENDA_WHATSAPP_PHONE_NUMBER_ID']}/messages")
    try:
        r = requests.post(url, json=payload, timeout=15,
                          headers={"Authorization": f"Bearer {cfg['AGENDA_WHATSAPP_TOKEN']}"})
    except requests.RequestException as exc:
        raise WhatsAppError(f"network_error: {type(exc).__name__}") from exc
    if r.status_code >= 500 or r.status_code == 429:
        raise WhatsAppError(f"whatsapp_http_{r.status_code}")
    if r.status_code >= 400:
        # Número inválido, plantilla no aprobada, etc.: no se reintenta.
        raise WhatsAppError(f"whatsapp_rejected_{r.status_code}", retryable=False)
    data = r.json() if r.content else {}
    return ((data.get("messages") or [{}])[0].get("id") or "")[:120]
