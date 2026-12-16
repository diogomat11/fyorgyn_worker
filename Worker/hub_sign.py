"""Assinatura HMAC das chamadas worker→hub (Fase 3, D9).

Mesma convenção do backend (backend/services/webhook_security.py):
  X-Hub-Signature-256: sha256=<hex(hmac_sha256(secret, raw_body))>
  X-Hub-Timestamp: unix segundos

Compat: sem HUB_WEBHOOK_HMAC_SECRET no ambiente do worker, retorna {} (não
assina) — o hub em modo compat aceita. Quando o MESMO secret for setado nos
dois lados, o enforcement é automático.
"""
import hashlib
import hmac
import os
import time

HEADER_SIG = "X-Hub-Signature-256"
HEADER_TS = "X-Hub-Timestamp"


def sign_headers(body: bytes, secret: str = None) -> dict:
    """Headers de assinatura; {} quando o secret não está configurado (compat)."""
    secret = (secret or os.getenv("HUB_WEBHOOK_HMAC_SECRET", "")).strip()
    if not secret:
        return {}
    ts = str(int(time.time()))
    sig = "sha256=" + hmac.new(secret.encode(), body or b"", hashlib.sha256).hexdigest()
    return {HEADER_SIG: sig, HEADER_TS: ts}


def post_signed(session, url, json_payload=None, timeout=30):
    """requests.post assinado: serializa o payload e assina o body bruto.

    Mantém Content-Type application/json (equivalente a requests json=)."""
    import json as _json
    body = _json.dumps(json_payload, ensure_ascii=False, default=str).encode("utf-8") \
        if json_payload is not None else b""
    headers = {"Content-Type": "application/json"}
    headers.update(sign_headers(body))
    return session.post(url, data=body, headers=headers, timeout=timeout)
