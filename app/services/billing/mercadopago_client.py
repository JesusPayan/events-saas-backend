
"""Cliente HTTP de Mercado Pago.

No registra tokens, payloads ni datos personales.
Las llamadas de red deben simularse en pruebas unitarias.
"""

import json
import logging
import re
import urllib.error
import urllib.request

from flask import current_app

logger = logging.getLogger(__name__)

MAX_RESPONSE_BYTES = 1024 * 1024


_EMAIL = re.compile(r"[^@\s\"']+@[^@\s\"']+")
_LONG_TOKEN = re.compile(r"[A-Za-z0-9_\-]{24,}")


def _safe_error_detail(exc):
    """Resumen del error de Mercado Pago para diagnóstico, sin datos sensibles.

    Solo conserva ``message``/``error`` y los códigos de ``cause``; enmascara
    correos y cadenas largas (tokens/IDs) y limita la longitud.
    """
    try:
        body = json.loads(exc.read(16 * 1024) or b"{}")
    except Exception:
        return "-"
    if not isinstance(body, dict):
        return "-"
    parts = [str(body.get("message") or body.get("error") or "")]
    causes = body.get("cause")
    if isinstance(causes, list):
        for cause in causes[:3]:
            if isinstance(cause, dict):
                parts.append(f"cause={cause.get('code')}:{cause.get('description') or ''}")
    text = " | ".join(p for p in parts if p)
    text = _EMAIL.sub("<email>", text)
    text = _LONG_TOKEN.sub("<redacted>", text)
    return text[:300] or "-"


class MPError(Exception):
    def __init__(self, code, *, status_code=None):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def api(method, path, payload=None, *, idempotency_key=None):
    """Llamada con el token de EasiAcc (suscripciones)."""
    token = current_app.config.get("MP_ACCESS_TOKEN")

    if not token:
        raise MPError("mercadopago_not_configured")

    return call(method, path, payload, token=token, idempotency_key=idempotency_key)


def call(method, path, payload=None, *, token=None, idempotency_key=None):
    """Llamada a la API de Mercado Pago con el token indicado (PAY-01: token de la empresa).

    ``token=None`` solo se usa para el intercambio OAuth, que se autentica con el secreto de la aplicación.
    """
    if not path.startswith("/") or "://" in path:
        raise MPError("invalid_api_path")

    data = (
        json.dumps(payload).encode("utf-8")
        if payload is not None
        else None
    )

    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    if data is not None:
        headers["Content-Type"] = "application/json"

    if idempotency_key:
        headers["X-Idempotency-Key"] = idempotency_key

    request = urllib.request.Request(
        "https://api.mercadopago.com" + path,
        data=data,
        headers=headers,
        method=method,
    )

    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)

            if len(raw) > MAX_RESPONSE_BYTES:
                raise MPError("mercadopago_response_too_large")

            return json.loads(raw)

    except urllib.error.HTTPError as exc:
        status = exc.code

        if status in (401, 403):
            code = "mercadopago_auth_error"
        elif status == 404:
            code = "mercadopago_resource_not_found"
        elif status == 429:
            code = "mercadopago_rate_limited"
        elif status >= 500:
            code = "mercadopago_server_error"
        else:
            code = "mercadopago_http_error"

        logger.warning(
            "Mercado Pago HTTP error: method=%s status=%s code=%s detail=%s",
            method,
            status,
            code,
            _safe_error_detail(exc),
        )

        raise MPError(code, status_code=status) from exc

    except urllib.error.URLError as exc:
        logger.warning(
            "Mercado Pago connection error: method=%s",
            method,
        )
        raise MPError("mercadopago_connection_error") from exc

    except (ValueError, UnicodeError) as exc:
        logger.warning(
            "Mercado Pago invalid JSON response: method=%s",
            method,
        )
        raise MPError("mercadopago_invalid_response") from exc
