"""
Cliente HTTP compartilhado para as OPs da AMIL (9-amil) no contexto autenticado do SPA.

Unifica (DRY):
  - montagem de headers vendor + Bearer + x-session + x-user;
  - fetch único via JS (GET/POST/PUT) com AbortController;
  - pool de fetches concorrentes dentro do navegador (_LOTE_JS);
  - classificação uniforme de 200, 404-vazio, 401/403 Akamai (SessionExpiredError) e transientes,
    re-extraindo tokens do localStorage['acesso-info'] ANTES de cada tentativa (rotação ~30 min).
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Callable, List, Optional

_mod_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _mod_root not in sys.path:
    sys.path.insert(0, _mod_root)

from config.constants import (
    FETCH_TIMEOUT_S,
    SCRIPT_TIMEOUT_S,
    FETCH_RETRIES,
    THROTTLE_S,
    BACKOFF_S,
    LOTE_CONCORRENCIA,
    LOTE_BATCH_TIMEOUT_S,
)
from core.exceptions import SessionExpiredError


def montar_headers(tokens: dict, accept_header: str) -> dict:
    """Headers padrão da API AMIL a partir dos tokens do acesso-info (D4)."""
    headers = {
        "accept": accept_header,
        "content-type": "application/json",
    }
    if tokens.get("authorization"):
        headers["authorization"] = tokens["authorization"]
    if tokens.get("x_session"):
        headers["x-session"] = tokens["x_session"]
    if tokens.get("x_user"):
        headers["x-user"] = tokens["x_user"]
    return headers


def eh_vazio_negocio(http_status: int, body, message_key: Optional[str]) -> bool:
    """True quando 404/400 com messageKey explícito significa apenas 'sem registros'."""
    if not message_key or http_status not in (400, 404):
        return False
    try:
        parsed = json.loads(body) if isinstance(body, (str, bytes)) else body
        return isinstance(parsed, dict) and parsed.get("messageKey") == message_key
    except Exception:
        return False


def _raise_se_sessao(http_status: int, body, contexto: str):
    if http_status in (401, 403):
        corpo = str(body or "")
        akamai = "Acesso Negado" in corpo or "<!doctype html" in corpo.lower()
        raise SessionExpiredError(
            f"SESSAO_EXPIRADA: HTTP {http_status} "
            + ("Akamai 'Acesso Negado' — preferir SGUCARD_HEADLESS=false" if akamai else f"em {contexto}")
        )


def fetch_via_js(
    driver,
    url: str,
    tokens: dict,
    accept_header: str,
    timeout_s: int = FETCH_TIMEOUT_S,
    method: str = "GET",
    body_payload: Optional[dict] = None,
):
    """Executa fetch(url, {method, credentials:'include', headers, body}) no navegador."""
    headers = montar_headers(tokens or {}, accept_header)
    body_str = json.dumps(body_payload, ensure_ascii=False) if body_payload is not None else None

    script = """
    var callback = arguments[arguments.length - 1];
    var url = arguments[0];
    var timeoutMs = arguments[1];
    var headers = arguments[2];
    var method = arguments[3];
    var bodyStr = arguments[4];

    var controller = new AbortController();
    var timer = setTimeout(function() { controller.abort(); }, timeoutMs);
    var opts = {method: method, credentials: 'include', headers: headers, signal: controller.signal};
    if (bodyStr !== null && bodyStr !== undefined) { opts.body = bodyStr; }

    fetch(url, opts)
      .then(function(r) {
          return r.text().then(function(txt) {
              clearTimeout(timer);
              callback({status: r.status, body: txt});
          });
      })
      .catch(function(err) {
          clearTimeout(timer);
          callback({status: 0, body: (err && err.message) ? err.message : 'network error'});
      });
    """
    result = driver.execute_async_script(script, url, int(timeout_s * 1000), headers, method, body_str)
    if not isinstance(result, dict):
        return 0, None
    return result.get("status", 0), result.get("body")


_LOTE_JS = """
var callback = arguments[arguments.length - 1];
var urls = arguments[0];
var headers = arguments[1];
var timeoutMs = arguments[2];
var maxConc = arguments[3];

function fetchOne(url) {
    return new Promise(function(resolve) {
        var ctrl = new AbortController();
        var t = setTimeout(function() { ctrl.abort(); }, timeoutMs);
        fetch(url, {method: 'GET', credentials: 'include', headers: headers, signal: ctrl.signal})
            .then(function(r) {
                return r.text().then(function(txt) {
                    clearTimeout(t);
                    resolve({url: url, status: r.status, body: txt});
                });
            })
            .catch(function(e) {
                clearTimeout(t);
                resolve({url: url, status: 0, body: (e && e.message) ? e.message : 'network error'});
            });
    });
}

var resultados = [];
var fila = urls.slice();
var ativos = 0;
function proxima() {
    if (!fila.length && !ativos) { callback(resultados); return; }
    while (ativos < maxConc && fila.length) {
        ativos++;
        fetchOne(fila.shift()).then(function(r) {
            ativos--;
            resultados.push(r);
            proxima();
        });
    }
}
proxima();
"""


def fetch_em_lote(
    driver,
    urls: List[str],
    tokens: dict,
    accept_header: str,
    timeout_s: int,
    max_conc: int = LOTE_CONCORRENCIA,
) -> dict:
    """Dispara N GETs concorrentes no contexto autenticado e devolve {url: (status, body)}."""
    if not urls:
        return {}
    headers = montar_headers(tokens or {}, accept_header)
    try:
        driver.set_script_timeout(max(SCRIPT_TIMEOUT_S, int(timeout_s) + 10))
    except Exception:
        pass
    resultados = driver.execute_async_script(
        _LOTE_JS, list(urls), headers, int(timeout_s * 1000), int(max_conc)
    )
    mapa = {}
    for item in resultados or []:
        if isinstance(item, dict) and item.get("url") in urls:
            mapa[item["url"]] = (item.get("status", 0), item.get("body"))
    for url in urls:
        mapa.setdefault(url, (0, "sem resposta do lote"))
    return mapa


def _formatar_detalhe_erro_http(body, limite: int = 400) -> str:
    """Extrai mensagem legível do corpo de erro da API AMIL para log e diagnóstico."""
    if body is None:
        return "sem corpo na resposta"
    raw = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else str(body)
    raw = raw.strip()
    if not raw:
        return "corpo vazio"
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            partes = []
            for chave in ("mensagem", "message", "erro", "error", "detail", "title", "codigo"):
                val = parsed.get(chave)
                if val not in (None, "", [], {}):
                    partes.append(f"{chave}={val}")
            for chave_lista in ("erros", "errors", "avisos"):
                val = parsed.get(chave_lista)
                if val:
                    partes.append(f"{chave_lista}={json.dumps(val, ensure_ascii=False)}")
            if partes:
                return " | ".join(partes)[:limite]
    except Exception:
        pass
    return " ".join(raw.split())[:limite]


def _eh_http_transiente(http_status: int) -> bool:
    """True apenas para falhas de rede/timeout, rate-limit (429) ou 5xx."""
    return http_status == 0 or http_status in (408, 429) or http_status >= 500


def fetch_json(
    scraper,
    driver,
    job_id,
    url: str,
    tokens_fn: Callable[[], dict],
    accept_header: str,
    empty_message_key: Optional[str] = None,
    method: str = "GET",
    body_payload: Optional[dict] = None,
    contexto: str = "API AMIL",
) -> Optional[dict]:
    """Fetch com retry transiente (1x), re-extração de tokens e tratamento 404-vazio / 401-403."""
    http_status = 0
    detalhe = ""
    for tentativa in range(FETCH_RETRIES + 1):
        if tentativa > 0:
            time.sleep(BACKOFF_S)
            scraper.log(f"Retry {tentativa}/{FETCH_RETRIES} após HTTP {http_status}: {url[:120]}", level="WARN", job_id=job_id)
        tokens = tokens_fn() or {}
        http_status, body = fetch_via_js(driver, url, tokens, accept_header, FETCH_TIMEOUT_S, method, body_payload)

        if 200 <= http_status < 300:
            if not body:
                time.sleep(THROTTLE_S)
                return {}
            try:
                parsed = json.loads(body)
            except (json.JSONDecodeError, TypeError):
                raise ValueError(f"AMIL_API_RESPOSTA_INVALIDA: corpo não-JSON em {contexto}")
            time.sleep(THROTTLE_S)
            return parsed

        if eh_vazio_negocio(http_status, body, empty_message_key):
            time.sleep(THROTTLE_S)
            return None

        _raise_se_sessao(http_status, body, contexto)
        detalhe = _formatar_detalhe_erro_http(body)

        if not _eh_http_transiente(http_status):
            scraper.log(
                f"Erro HTTP {http_status} em {contexto} ({url[:120]}): {detalhe}",
                level="WARN",
                job_id=job_id,
            )
            raise ValueError(f"AMIL_API_ERRO_HTTP_{http_status} ({contexto}): {detalhe}")

        scraper.log(
            f"Falha transiente HTTP {http_status} em {contexto} ({url[:120]}): {detalhe}",
            level="WARN",
            job_id=job_id,
        )

    raise ValueError(f"AMIL_API_TRANSIENTE: HTTP {http_status} persistiu após {FETCH_RETRIES + 1} tentativas ({detalhe})")


def fetch_lote_json(
    scraper,
    driver,
    job_id,
    urls: List[str],
    tokens_fn: Callable[[], dict],
    accept_header: str,
    empty_message_key: Optional[str] = None,
    timeout_s: int = LOTE_BATCH_TIMEOUT_S,
    contexto: str = "API AMIL",
) -> dict:
    """Lote de URLs GET com classificação por item e 1 retry batch para transientes."""
    pendentes = list(urls)
    resultado: dict = {}
    for tentativa in range(FETCH_RETRIES + 1):
        if not pendentes:
            break
        if tentativa > 0:
            time.sleep(BACKOFF_S)
            scraper.log(
                f"Retry batch {tentativa}/{FETCH_RETRIES} para {len(pendentes)} url(s) transiente(s)",
                level="WARN", job_id=job_id,
            )
        tokens = tokens_fn() or {}
        mapa = fetch_em_lote(driver, pendentes, tokens, accept_header, timeout_s)
        transientes = []
        for url in pendentes:
            status, body = mapa.get(url, (0, "sem resposta"))
            _raise_se_sessao(status, body, contexto)
            if eh_vazio_negocio(status, body, empty_message_key):
                resultado[url] = None
            elif status == 200:
                try:
                    resultado[url] = json.loads(str(body or ""))
                except (json.JSONDecodeError, TypeError):
                    transientes.append(url)
            else:
                transientes.append(url)
                if tentativa == FETCH_RETRIES:
                    detalhe = _formatar_detalhe_erro_http(body)
                    scraper.log(
                        f"Item transiente sem retry disponível (HTTP {status}) em {url[:120]}: {detalhe}",
                        level="WARN",
                        job_id=job_id,
                    )
        pendentes = transientes
    return resultado
