"""
OP2 — Elegibilidade (consulta) AMIL.

Somente leitura. Contrato CONFIRMADO por captura HAR no portal real (2026-11-25):

  GET /credenciadomedico/elegibilidade/credenciado/{codigoCredenciado}/beneficiario/{carteirinha}/1
  accept: application/vnd.amil.credenciado.medico.elegibilidade.v1+json
  + authorization (Bearer, rotaciona ~30 min) / x-session / x-user (D4)

  200 → {"elegibilidade": {"beneficiario": {...status, plano{...}, carencias[]...},
                           "elegivel": bool, "motivosNegativa": []}, "beneficiarios": []}
  400 → {"messageKey": "elegibilidade.contrato.nao.encontrado"} = carteirinha inexistente
        (resultado de NEGÓCIO, não erro — sem retry)
  401/403 → SessionExpiredError (escada de re-login do core; 403 HTML = Akamai)

Parâmetros do job: carteirinha (texto; zeros à esquerda preservados).

Privacidade (LGPD): o resultado devolve apenas o necessário para decidir
elegibilidade — NÃO devolve CPF, endereços, telefones, e-mails nem a lista de
outros beneficiários do contrato.

Funções PURAS testáveis (backend/tests/test_amil_op2.py): normalizar_carteirinha,
montar_url, classificar_resposta, mapear_elegibilidade.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
from typing import TYPE_CHECKING, Optional, Tuple

from selenium.webdriver.support.ui import WebDriverWait

# ── Isolate Environment (mesma defesa da OP0/OP1) ──
_mod_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path = [p for p in sys.path if not ("Worker" in p and os.path.basename(p)[0].isdigit() and p != _mod_root)]
if sys.path[0] != _mod_root:
    sys.path.insert(0, _mod_root)

from config.constants import (
    PEDIDOS_URL,
    API_ELEGIBILIDADE,
    ACCEPT_ELEGIBILIDADE,
    FETCH_TIMEOUT_S,
    SCRIPT_TIMEOUT_S,
    FETCH_RETRIES,
    BACKOFF_S,
)
from core.exceptions import SessionExpiredError
from core.session_extractor import extrair_tokens_pagina

if TYPE_CHECKING:
    from base_scraper import BaseScraper

KEY_NAO_ENCONTRADO = "elegibilidade.contrato.nao.encontrado"


# ═══════════════ Funções puras (testáveis sem Selenium) ═══════════════

def normalizar_carteirinha(valor) -> str:
    """Carteirinha SEMPRE texto, só dígitos (preserva zeros à esquerda).

    Levanta ValueError('AMIL_OP2_SEM_CARTEIRINHA') se vazia/sem dígitos.
    """
    texto = "".join(ch for ch in str(valor if valor is not None else "") if ch.isdigit())
    if not texto:
        raise ValueError("AMIL_OP2_SEM_CARTEIRINHA: informe a carteirinha (params.carteirinha).")
    return texto


def montar_url(cod_prestador: str, carteirinha: str) -> str:
    """URL da consulta de elegibilidade (segmento final '/1' = contrato da captura)."""
    cod = urllib.parse.quote(str(cod_prestador), safe="")
    cart = urllib.parse.quote(str(carteirinha), safe="")
    return f"{API_ELEGIBILIDADE}/credenciado/{cod}/beneficiario/{cart}/1"


def classificar_resposta(http_status: int, body) -> Tuple[str, Optional[dict]]:
    """Classifica a resposta HTTP.

    Retorna (tipo, payload):
      ('ok', dict)            200 com JSON;
      ('nao_encontrado', None) 400 com messageKey de contrato inexistente;
      ('sessao', None)         401/403;
      ('transiente', None)     0/429/5xx/200 não-JSON/400 com outra chave (retry/erro).
    """
    if http_status in (401, 403):
        return "sessao", None
    parsed = None
    if isinstance(body, (dict, list)):
        parsed = body
    elif isinstance(body, (str, bytes)):
        try:
            parsed = json.loads(body)
        except (json.JSONDecodeError, TypeError):
            parsed = None
    if http_status == 200:
        return ("ok", parsed) if isinstance(parsed, dict) else ("transiente", None)
    if http_status in (400, 404) and isinstance(parsed, dict) and parsed.get("messageKey") == KEY_NAO_ENCONTRADO:
        return "nao_encontrado", None
    return "transiente", None


def _data10(valor) -> Optional[str]:
    return str(valor)[:10] if valor else None


def mapear_elegibilidade(carteirinha: str, payload: dict) -> dict:
    """Mapeia o JSON da API para o resultado do hub (sem dados sensíveis extras)."""
    eleg = (payload or {}).get("elegibilidade") or {}
    benef = eleg.get("beneficiario") or {}
    plano = benef.get("plano") or {}
    status = benef.get("status")
    # 'elegivel' vem do portal; fallback conservador: ATIVO sem motivos de negativa
    motivos = eleg.get("motivosNegativa") or []
    if isinstance(eleg.get("elegivel"), bool):
        elegivel = eleg["elegivel"]
    else:
        elegivel = (str(status or "").upper() == "ATIVO") and not motivos
    return {
        "carteirinha": str(carteirinha),
        "encontrado": True,
        "elegivel": bool(elegivel),
        "situacao": status,
        "motivos_negativa": motivos,
        "nome_beneficiario": benef.get("nome"),
        "data_nascimento": _data10(benef.get("dataNascimento")),
        "plano": plano.get("plano"),
        "codigo_plano": plano.get("codigoPlano"),
        "rede": plano.get("rede"),
        "operadora": plano.get("operadora"),
        "acomodacao": plano.get("acomodacao"),
        "segmento": plano.get("segmento"),
        "contrato_numero": (benef.get("contrato") or {}).get("numero"),
        "data_inclusao": _data10(benef.get("dataInclusao")),
        "carencias": benef.get("carencias") or [],
    }


def resultado_nao_encontrado(carteirinha: str) -> dict:
    return {
        "carteirinha": str(carteirinha),
        "encontrado": False,
        "elegivel": False,
        "situacao": "NAO_ENCONTRADO",
        "motivos_negativa": ["Contrato não encontrado."],
    }


# ═══════════════ Execução (com driver) ═══════════════

def _fetch_get(driver, url: str, tokens: dict, timeout_s: int):
    headers = {"accept": ACCEPT_ELEGIBILIDADE, "content-type": "application/json"}
    if tokens.get("authorization"):
        headers["authorization"] = tokens["authorization"]
    if tokens.get("x_session"):
        headers["x-session"] = tokens["x_session"]
    if tokens.get("x_user"):
        headers["x-user"] = tokens["x_user"]
    script = """
    var callback = arguments[arguments.length - 1];
    var controller = new AbortController();
    var timer = setTimeout(function() { controller.abort(); }, arguments[1]);
    fetch(arguments[0], {method: 'GET', credentials: 'include', headers: arguments[2], signal: controller.signal})
      .then(function(r) { return r.text().then(function(t) {
          clearTimeout(timer); callback({status: r.status, body: t}); }); })
      .catch(function(e) { clearTimeout(timer);
          callback({status: 0, body: (e && e.message) ? e.message : 'network error'}); });
    """
    res = driver.execute_async_script(script, url, int(timeout_s * 1000), headers)
    if not isinstance(res, dict):
        return 0, None
    return res.get("status", 0), res.get("body")


def extrair_parametros_op2(job_data: dict) -> dict:
    """Extrai um dict plano de parâmetros a partir de job_data (mescla params se for dict ou JSON str)."""
    if not isinstance(job_data, dict):
        return {}
    merged = dict(job_data)
    params_raw = job_data.get("params")
    if isinstance(params_raw, dict):
        merged.update(params_raw)
    elif isinstance(params_raw, str) and params_raw.strip():
        try:
            parsed = json.loads(params_raw)
            if isinstance(parsed, dict):
                merged.update(parsed)
        except Exception:
            pass
    return merged


def run(scraper: "BaseScraper", job_data: dict) -> list:
    """Consulta a elegibilidade de UMA carteirinha (somente leitura)."""
    job_id = job_data.get("job_id")
    params = extrair_parametros_op2(job_data)
    scraper.log("Iniciando OP2 AMIL (Elegibilidade)", job_id=job_id)
    driver = scraper.driver

    carteirinha = normalizar_carteirinha(
        params.get("carteirinha")
        or params.get("Carteira")
        or params.get("numeroAssociado")
    )
    cod_prestador = str(scraper.cod_prestador or params.get("cod_prestador") or params.get("codigoPrestador") or "").strip()
    if not cod_prestador:
        raise ValueError("AMIL_OP2_SEM_PRESTADOR: cod_prestador ausente (params do job e user_convenios).")

    # SPA no contexto autenticado (mesmo padrão da OP1)
    driver.get(PEDIDOS_URL)
    if "/login" in (driver.current_url or "").lower():
        raise SessionExpiredError(f"SESSAO_EXPIRADA: {PEDIDOS_URL} redirecionou para /login — refazendo login")
    try:
        WebDriverWait(driver, 20).until(lambda d: d.execute_script("return document.readyState") == "complete")
    except Exception:
        pass
    time.sleep(2)
    try:
        driver.set_script_timeout(SCRIPT_TIMEOUT_S)
    except Exception:
        pass

    url = montar_url(cod_prestador, carteirinha)
    status = 0
    for tentativa in range(FETCH_RETRIES + 1):
        if tentativa > 0:
            time.sleep(BACKOFF_S)
            scraper.log(f"Retry {tentativa}/{FETCH_RETRIES} após HTTP {status}", level="WARN", job_id=job_id)
        tokens = extrair_tokens_pagina(driver) or {}  # re-lê a cada tentativa (Bearer rotaciona)
        if not tokens.get("authorization") or not tokens.get("x_session"):
            raise SessionExpiredError("SESSAO_EXPIRADA: tokens ausentes no acesso-info — refazendo login")
        status, body = _fetch_get(driver, url, tokens, FETCH_TIMEOUT_S)
        tipo, payload = classificar_resposta(status, body)
        if tipo == "sessao":
            akamai = "Acesso Negado" in str(body or "")
            raise SessionExpiredError(
                f"SESSAO_EXPIRADA: HTTP {status} na elegibilidade" + (" (Akamai — preferir SGUCARD_HEADLESS=false)" if akamai else "")
            )
        if tipo == "nao_encontrado":
            scraper.log("Carteirinha não encontrada no portal (contrato inexistente).", job_id=job_id)
            return [resultado_nao_encontrado(carteirinha)]
        if tipo == "ok":
            resultado = mapear_elegibilidade(carteirinha, payload)
            scraper.log(
                f"OP2 concluída: elegivel={resultado['elegivel']} situacao={resultado['situacao']} plano={resultado['plano']}",
                job_id=job_id,
            )
            return [resultado]
        scraper.log(f"Falha transiente HTTP {status} na elegibilidade", level="WARN", job_id=job_id)
    raise ValueError(f"AMIL_API_TRANSIENTE: HTTP {status} persistiu após {FETCH_RETRIES + 1} tentativas")
