"""
CAPTCHA SOLVER HÍBRIDO — Portal IPASGO (OutSystems)
====================================================
Estratégia (baseada no projeto hub_cnd_politeto + melhorias):
  1. ddddocr  → OCR local gratuito (modelo ONNX p/ captcha), tentativa primária.
  2. Gemini 2.5 Flash Lite → fallback via visão (alta precisão, free tier).

Uso:
    from core.captcha_solver import solve_captcha_hybrid
    texto, metodo = solve_captcha_hybrid(png_bytes)
"""

from __future__ import annotations

import io
import logging
import os
import re
import threading

logger = logging.getLogger(__name__)

# ── Config ──────────────────────────────────────────────────────────────
GEMINI_MODEL = "gemini-2.5-flash-lite"
# Captchas OutSystems usam alfanuméricos; remove ruído de OCR (espaços, pontuação)
_CHARS_KEEP = re.compile(r"[^A-Za-z0-9]")
# Ambíguos que alguns portais descartam (0/O, 1/I/L) — mantidos por padrão,
# Pois o OutSystems costuma gerar charset com eles.

# ── Singleton ddddocr (modelo ONNX é pesado p/ recarregar) ──────────────
_ocr = None
_ocr_lock = threading.Lock()


def _get_ocr():
    global _ocr
    if _ocr is None:
        with _ocr_lock:
            if _ocr is None:
                import ddddocr

                _ocr = ddddocr.DdddOcr(show_ad=False)
                logger.info("ddddocr carregado (modelo captcha local)")
    return _ocr


def _get_gemini_key() -> str:
    # GEMINI_API_KEYS aceita lista separada por vírgula (padrão do projeto);
    # aceita também GEMINI_API_KEY singular. Garante o .env carregado mesmo
    # quando o solver é usado fora do fluxo padrão (config.settings):
    # tenta CWD, depois o .env da raiz do Worker (Local_worker/.env).
    if "GEMINI_API_KEYS" not in os.environ and "GEMINI_API_KEY" not in os.environ:
        try:
            from dotenv import load_dotenv

            load_dotenv()  # CWD
            worker_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
            load_dotenv(os.path.join(worker_root, ".env"))
        except Exception:
            pass
    raw = os.getenv("GEMINI_API_KEYS") or os.getenv("GEMINI_API_KEY") or ""
    return next((k.strip() for k in raw.split(",") if k.strip()), "")


def _normalize(text: str) -> str:
    """Mantém apenas alfanuméricos e padroniza case (captcha OutSystems é case-insensitive na prática)."""
    return _CHARS_KEEP.sub("", (text or "")).strip()


# ── Estratégia 1: ddddocr (local, grátis) ───────────────────────────────
def solve_ddddocr(image_bytes: bytes) -> str:
    try:
        ocr = _get_ocr()
        raw = ocr.classification(image_bytes)
        text = _normalize(raw)
        logger.info(f"ddddocr leu: '{raw}' → normalizado '{text}'")
        return text
    except Exception as e:
        logger.error(f"Erro no ddddocr: {e}")
        return ""


# ── Estratégia 2: Gemini Flash Lite (visão) — padrão hub_cnd_politeto ───
def solve_gemini(image_bytes: bytes) -> str:
    api_key = _get_gemini_key()
    if not api_key:
        logger.warning("GEMINI_API_KEYS não configurada — pulando fallback Gemini")
        return ""
    try:
        from google import genai
        from google.genai import types as genai_types
        from PIL import Image

        img = Image.open(io.BytesIO(image_bytes))
        # PNG do Selenium pode vir com alpha; Gemini aceita JPEG/PNG via bytes
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="PNG")

        client = genai.Client(api_key=api_key)
        prompt = (
            "Extract the text from this captcha image. "
            "Return ONLY the extracted characters without any formatting, spaces, or extra words."
        )
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=[
                genai_types.Part.from_bytes(data=buf.getvalue(), mime_type="image/png"),
                prompt,
            ],
        )
        text = _normalize(response.text) if response.text else ""
        logger.info(f"Gemini leu: '{text}'")
        return text
    except Exception as e:
        logger.error(f"Erro no Gemini captcha: {e}")
        return ""


# ── Híbrido ─────────────────────────────────────────────────────────────
def solve_captcha_hybrid(image_bytes: bytes, prefer: str = "ddddocr") -> tuple[str, str]:
    """
    Resolve o captcha testando estratégias em ordem.
    Retorna (texto, metodo_usado). Texto vazio = ambas falharam.
    `prefer` permite alternar a estratégia primária entre tentativas.
    """
    strategies = [solve_ddddocr, solve_gemini]
    if prefer == "gemini":
        strategies.reverse()

    for solve_fn in strategies:
        text = solve_fn(image_bytes)
        if text:
            return text, solve_fn.__name__.replace("solve_", "")
    return "", "none"
