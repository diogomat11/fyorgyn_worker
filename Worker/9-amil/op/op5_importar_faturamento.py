"""
OP5 — Importar Itens de Faturamento (Contas Automáticas SADT) AMIL.

Contrato CONFIRMADO por captura HAR no portal real (2026-11-25):
  1. Listagem por situação (default: NAO_DIGITADO e DIGITADO — ignora ENVIADO/CANCELADO):
     GET /credenciadomedico/contas-automaticas/guias
         ?dataDe=YYYY-MM-DD&dataAte=YYYY-MM-DD&situacao={SITUACAO}&tipoGuia=SADT
         &start={1, 101, ...}&limit=100&sort=-dataConfirmacao
     404 com messageKey 'contas.automaticas.nao.encontrada' = lista vazia (sem erro/retry).

  2. Detalhe SADT por guia (usa `codigoGuia`, ex.: 324365546):
     GET /sisamil-guias-medicas/api/credenciados/{cod_prestador}/guias-medicas/{codigoGuia}/sadt
     Retorna `senha`, `numeroGuia` (numeroGuiaPrestador), `procedimentos[]`
     (codigo, data, horaInicio, horaFim, valorTotal) e `profissionais[]`
     (nome, identificacao, cbo, conselho{tipo, numero, uf}, grauParticipacao.codigo,
      idEquipeClinicaOperadora).

Funções PURAS testáveis no topo (backend/tests/test_amil_op5.py).
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
import urllib.parse
from typing import TYPE_CHECKING, List, Optional

from selenium.webdriver.support.ui import WebDriverWait

_mod_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path = [p for p in sys.path if not ("Worker" in p and os.path.basename(p)[0].isdigit() and p != _mod_root)]
if sys.path[0] != _mod_root:
    sys.path.insert(0, _mod_root)

from config.constants import (
    CONTAS_MEDICAS_URL,
    API_CONTAS_GUIAS,
    API_GUIAS_MEDICAS,
    ACCEPT_CONTAS_AUTOMATICAS,
    CONTAS_PAGE_LIMIT,
    KEY_MSG_404_CONTAS_VAZIO,
    MAX_PAGINAS,
    MAX_GUIAS_DETALHE,
    SCRIPT_TIMEOUT_S,
    LOTE_TAMANHO_DETALHE,
    LOTE_CONCORRENCIA,
)
from core.exceptions import SessionExpiredError
from core.http_client import fetch_json, fetch_lote_json
from core.session_extractor import extrair_tokens_pagina

if TYPE_CHECKING:
    from base_scraper import BaseScraper

SITUACOES_PADRAO = ("NAO_DIGITADO", "DIGITADO")
SITUACOES_VALIDAS = {"NAO_DIGITADO", "DIGITADO", "ENVIADO", "CANCELADO"}


# ═══════════════ Funções puras (testáveis sem Selenium) ═══════════════

def extrair_parametros_op5(job_data: dict) -> dict:
    """Mescla job_data com params (dict ou string JSON — regressão Job #29079)."""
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


def normalizar_data_iso(valor) -> Optional[str]:
    """Normaliza 'DD/MM/YYYY' ou 'YYYY-MM-DD...' para 'YYYY-MM-DD'."""
    if not valor:
        return None
    v = str(valor).strip()
    if "/" in v:
        partes = v[:10].split("/")
        if len(partes) == 3:
            d, m, y = partes
            if len(y) == 4:
                return f"{y}-{m.zfill(2)}-{d.zfill(2)}"
        return None
    return v[:10] if len(v) >= 10 and v[4:5] == "-" else None


def normalizar_situacoes(valor) -> List[str]:
    """Normaliza lista/string de situações; default = ['NAO_DIGITADO', 'DIGITADO']."""
    if not valor:
        return list(SITUACOES_PADRAO)
    if isinstance(valor, str):
        itens = [x.strip().upper() for x in valor.split(",") if x.strip()]
    elif isinstance(valor, (list, tuple, set)):
        itens = [str(x).strip().upper() for x in valor if str(x).strip()]
    else:
        itens = []
    validos = [s for s in itens if s in SITUACOES_VALIDAS]
    return validos or list(SITUACOES_PADRAO)


def validar_filtros_op5(params: dict, cod_prestador: str) -> dict:
    """Valida e normaliza os filtros obrigatórios da OP5."""
    if not str(cod_prestador or "").strip():
        raise ValueError("AMIL_OP5_SEM_PRESTADOR: cod_prestador ausente.")
    data_ini = normalizar_data_iso(params.get("data_ini") or params.get("dataDe") or params.get("data_inicio"))
    data_fim = normalizar_data_iso(params.get("data_fim") or params.get("dataAte"))
    if not (data_ini and data_fim):
        raise ValueError("AMIL_OP5_SEM_PERIODO: informe data_ini e data_fim.")
    if data_ini > data_fim:
        raise ValueError("AMIL_OP5_PERIODO_INVALIDO: data_ini posterior a data_fim.")
    return {
        "cod_prestador": str(cod_prestador).strip(),
        "data_ini": data_ini,
        "data_fim": data_fim,
        "situacoes": normalizar_situacoes(params.get("situacoes") or params.get("situacao")),
        "tipo_guia": str(params.get("tipo_guia") or "SADT").strip().upper(),
    }


def calcular_starts_contas(total_count: int, limit: int = CONTAS_PAGE_LIMIT) -> List[int]:
    """Starts de paginação determinística (1, 101, 201...) com safety cap."""
    if not total_count or total_count <= 0 or not limit or limit <= 0:
        return []
    paginas = min(math.ceil(int(total_count) / int(limit)), MAX_PAGINAS)
    return [1 + i * int(limit) for i in range(paginas)]


def montar_url_contas_lista(
    data_ini: str,
    data_fim: str,
    situacao: str,
    start: int = 1,
    limit: int = CONTAS_PAGE_LIMIT,
    tipo_guia: str = "SADT",
) -> str:
    query = urllib.parse.urlencode({
        "dataDe": data_ini,
        "dataAte": data_fim,
        "situacao": situacao,
        "tipoGuia": tipo_guia,
        "start": int(start),
        "limit": int(limit),
        "sort": "-dataConfirmacao",
    })
    return f"{API_CONTAS_GUIAS}?{query}"


def montar_url_detalhe_sadt(cod_prestador: str, codigo_guia: str) -> str:
    cod_q = urllib.parse.quote(str(cod_prestador).strip(), safe="")
    guia_q = urllib.parse.quote(str(codigo_guia).strip(), safe="")
    return f"{API_GUIAS_MEDICAS}/{cod_q}/guias-medicas/{guia_q}/sadt"


def _somente_digitos(valor) -> str:
    return "".join(ch for ch in str(valor or "") if ch.isdigit())


def _extrair_profissional(prof: dict) -> Optional[dict]:
    if not isinstance(prof, dict):
        return None
    conselho = prof.get("conselho") if isinstance(prof.get("conselho"), dict) else {}
    grau = prof.get("grauParticipacao") if isinstance(prof.get("grauParticipacao"), dict) else {}
    codigo_amil = prof.get("idEquipeClinicaOperadora")
    return {
        "id_profissional_portal": prof.get("id"),
        "nome": (prof.get("nome") or "").strip() or None,
        "cpf": _somente_digitos(prof.get("identificacao")) or None,
        "cbo": str(prof.get("cbo") or "").strip() or None,
        "conselho": str(conselho.get("tipo") or "").strip() or None,
        "registro": str(conselho.get("numero") or "").strip() or None,
        "uf": str(conselho.get("uf") or "").strip() or None,
        "grau_participacao": grau.get("codigo"),
        "codigo_amil": str(codigo_amil).strip() if codigo_amil is not None else None,
    }


def _to_int_safe(val) -> Optional[int]:
    try:
        return int(str(val).strip())
    except (TypeError, ValueError):
        return None


def mapear_guia_faturamento(item_lista: dict, detalhe_sadt: Optional[dict] = None) -> List[dict]:
    """Mapeia um item da listagem + detalhe SADT para itens de faturamento do hub."""
    item_lista = item_lista or {}
    detalhe = detalhe_sadt or {}

    codigo_guia = str(item_lista.get("codigoGuia") or detalhe.get("codigo") or "").strip()
    detalhe_id_base = _to_int_safe(codigo_guia)
    if detalhe_id_base is None:
        return []

    benef_det = detalhe.get("beneficiario") if isinstance(detalhe.get("beneficiario"), dict) else {}
    # Carteirinha SEMPRE texto preservando zeros à esquerda
    cod_benef = str(item_lista.get("codigoBeneficiario") or benef_det.get("numeroAssociado") or "").strip() or None
    nome_benef = str(item_lista.get("beneficiario") or benef_det.get("nome") or "").strip() or None

    data_confirmacao = normalizar_data_iso(item_lista.get("dataConfirmacao"))
    data_atend_det = normalizar_data_iso(detalhe.get("dataAtendimento"))
    situacao = str(item_lista.get("situacao") or detalhe.get("situacao") or "").strip() or None
    guia = str(item_lista.get("numeroPedido") or detalhe.get("numeroPedido") or "").strip() or None
    guia_prestador = str(item_lista.get("numeroGuiaPrestador") or detalhe.get("numeroGuia") or "").strip() or None
    senha = str(detalhe.get("senha") or "").strip() or None

    base = {
        "codigo_guia": codigo_guia,
        "guia": guia,
        "numero_guia_prestador": guia_prestador,
        "senha": senha,
        "codigo_beneficiario": cod_benef,
        "beneficiario": nome_benef,
        "data_confirmacao": data_confirmacao,
        "data_realizacao": data_atend_det or data_confirmacao,
        "hora_inicio": None,
        "hora_fim": None,
        "cod_procedimento_fat": None,
        "valor": float(item_lista.get("valor") or 0.0),
        "situacao_portal": situacao,
        "profissional": None,
    }

    procedimentos = detalhe.get("procedimentos") or []
    if not procedimentos:
        rec = dict(base)
        rec["detalhe_id"] = detalhe_id_base
        rec["portal_meta"] = {
            "codigo_guia": codigo_guia,
            "tipo_guia": item_lista.get("tipoGuia") or "SADT",
        }
        return [rec]

    records: List[dict] = []
    for idx, proc in enumerate(procedimentos):
        if not isinstance(proc, dict):
            continue
        rec = dict(base)
        proc_id = _to_int_safe(proc.get("id"))
        rec["detalhe_id"] = detalhe_id_base if idx == 0 else (proc_id or (detalhe_id_base * 10 + idx))
        rec["data_realizacao"] = normalizar_data_iso(proc.get("data")) or base["data_realizacao"]
        rec["hora_inicio"] = (str(proc.get("horaInicio") or "").strip()[:5]) or None
        rec["hora_fim"] = (str(proc.get("horaFim") or "").strip()[:5]) or None
        cod_proc = str(proc.get("codigo") or "").strip()
        rec["cod_procedimento_fat"] = cod_proc or None
        val_proc = proc.get("valorTotal")
        rec["valor"] = float(val_proc) if val_proc is not None else base["valor"]

        profs = proc.get("profissionais") or []
        prof_info = _extrair_profissional(profs[0]) if profs else None
        rec["profissional"] = prof_info
        rec["portal_meta"] = {
            "codigo_guia": codigo_guia,
            "id_procedimento_portal": proc.get("id"),
            "id_profissional_portal": (prof_info or {}).get("id_profissional_portal"),
            "tabela": proc.get("tabela"),
            "cbo": (prof_info or {}).get("cbo"),
            "tipo_guia": item_lista.get("tipoGuia") or "SADT",
        }
        records.append(rec)

    return records or [dict(base, detalhe_id=detalhe_id_base, portal_meta={"codigo_guia": codigo_guia})]


def dividir_em_lotes(itens: list, tamanho: int) -> List[list]:
    itens = list(itens or [])
    if tamanho <= 0:
        return [itens] if itens else []
    return [itens[i:i + tamanho] for i in range(0, len(itens), tamanho)]


# ═══════════════ Execução (com driver) ═══════════════

def run(scraper: "BaseScraper", job_data: dict) -> dict:
    """Importa guias faturáveis (NAO_DIGITADO e DIGITADO) + detalhes SADT da AMIL."""
    job_id = job_data.get("job_id")
    params = extrair_parametros_op5(job_data)
    scraper.log("Iniciando OP5 AMIL (Importar Faturamento / Contas Automáticas)", job_id=job_id)
    driver = scraper.driver

    cod_prestador = str(scraper.cod_prestador or params.get("cod_prestador") or params.get("codigoPrestador") or "").strip()
    filtros = validar_filtros_op5(params, cod_prestador)
    id_lote_interno = params.get("id_lote_interno") or params.get("id_lote")

    scraper.log(
        f"Filtros OP5: {filtros['data_ini']}..{filtros['data_fim']} | situacoes={filtros['situacoes']}",
        job_id=job_id,
    )

    driver.get(CONTAS_MEDICAS_URL)
    if "/login" in (driver.current_url or "").lower():
        raise SessionExpiredError(f"SESSAO_EXPIRADA: {CONTAS_MEDICAS_URL} redirecionou para /login")
    try:
        WebDriverWait(driver, 20).until(lambda d: d.execute_script("return document.readyState") == "complete")
    except Exception:
        pass
    time.sleep(2)
    try:
        driver.set_script_timeout(SCRIPT_TIMEOUT_S)
    except Exception:
        pass

    tokens_fn = lambda: extrair_tokens_pagina(driver)  # noqa: E731
    tokens_ini = tokens_fn()
    if not tokens_ini.get("authorization") or not tokens_ini.get("x_session"):
        raise SessionExpiredError("SESSAO_EXPIRADA: tokens ausentes no acesso-info — refazendo login")

    guias_coletadas: List[dict] = []
    totais_por_situacao = {}

    for situacao in filtros["situacoes"]:
        url_p1 = montar_url_contas_lista(
            filtros["data_ini"], filtros["data_fim"], situacao,
            start=1, limit=CONTAS_PAGE_LIMIT, tipo_guia=filtros["tipo_guia"],
        )
        payload = fetch_json(
            scraper, driver, job_id, url_p1, tokens_fn,
            accept_header=ACCEPT_CONTAS_AUTOMATICAS,
            empty_message_key=KEY_MSG_404_CONTAS_VAZIO,
            contexto=f"contas-automaticas ({situacao})",
        )
        if not payload:
            totais_por_situacao[situacao] = 0
            scraper.log(f"Situação {situacao}: 0 guia(s) (404 vazio).", job_id=job_id)
            continue

        total_sit = int(payload.get("totalCount") or 0)
        totais_por_situacao[situacao] = total_sit
        guias_sit = list(payload.get("guias") or [])

        starts = [s for s in calcular_starts_contas(total_sit, CONTAS_PAGE_LIMIT) if s != 1]
        if starts:
            urls_pags = [
                montar_url_contas_lista(
                    filtros["data_ini"], filtros["data_fim"], situacao,
                    start=s, limit=CONTAS_PAGE_LIMIT, tipo_guia=filtros["tipo_guia"],
                )
                for s in starts
            ]
            mapa_pags = fetch_lote_json(
                scraper, driver, job_id, urls_pags, tokens_fn,
                accept_header=ACCEPT_CONTAS_AUTOMATICAS,
                empty_message_key=KEY_MSG_404_CONTAS_VAZIO,
                contexto=f"paginação contas ({situacao})",
            )
            for u in urls_pags:
                pag = mapa_pags.get(u)
                if isinstance(pag, dict):
                    guias_sit.extend(pag.get("guias") or [])

        scraper.log(f"Situação {situacao}: {len(guias_sit)}/{total_sit} guia(s) coletada(s).", job_id=job_id)
        guias_coletadas.extend(guias_sit)

    # Deduplicar por codigoGuia preservando ordem
    vistos = set()
    guias_unicas: List[dict] = []
    for g in guias_coletadas:
        cg = str(g.get("codigoGuia") or "").strip()
        if not cg or cg in vistos:
            continue
        vistos.add(cg)
        guias_unicas.append(g)

    guias_para_detalhe = guias_unicas[:MAX_GUIAS_DETALHE]
    detalhes_map: dict = {}
    if guias_para_detalhe:
        lotes = dividir_em_lotes(guias_para_detalhe, LOTE_TAMANHO_DETALHE)
        scraper.log(
            f"Consultando detalhe SADT de {len(guias_para_detalhe)} guia(s) em {len(lotes)} lote(s) "
            f"({LOTE_CONCORRENCIA} concorrentes)...",
            job_id=job_id,
        )
        for idx, lote in enumerate(lotes, start=1):
            urls_det = [montar_url_detalhe_sadt(filtros["cod_prestador"], g["codigoGuia"]) for g in lote]
            mapa_det = fetch_lote_json(
                scraper, driver, job_id, urls_det, tokens_fn,
                accept_header=ACCEPT_CONTAS_AUTOMATICAS,
                contexto="detalhe SADT",
            )
            detalhes_map.update(mapa_det)
            ok = sum(1 for v in mapa_det.values() if isinstance(v, dict))
            scraper.log(f"Lote detalhe {idx}/{len(lotes)}: {ok}/{len(urls_det)} guia(s).", job_id=job_id)

    itens: List[dict] = []
    for g in guias_para_detalhe:
        url_det = montar_url_detalhe_sadt(filtros["cod_prestador"], g["codigoGuia"])
        itens.extend(mapear_guia_faturamento(g, detalhes_map.get(url_det)))

    scraper.log(
        f"OP5 concluída: {len(guias_unicas)} guia(s) → {len(itens)} item(ns) mapeado(s).",
        job_id=job_id,
    )
    return {
        "id_lote_interno": id_lote_interno,
        "cod_prestador": filtros["cod_prestador"],
        "data_ini": filtros["data_ini"],
        "data_fim": filtros["data_fim"],
        "situacoes": filtros["situacoes"],
        "itens": itens,
        "_meta": {
            "totais_por_situacao": totais_por_situacao,
            "guias_unicas": len(guias_unicas),
            "itens_mapeados": len(itens),
            "truncado": len(guias_unicas) > MAX_GUIAS_DETALHE,
        },
    }
