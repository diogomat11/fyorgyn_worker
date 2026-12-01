"""
OP6 — Enviar Digitação de Itens de Faturamento (SADT) AMIL.

Contrato CONFIRMADO por captura HAR (envio_fat_tem.har, 2026-11-25):
  Para cada item do lote:
    1. GET  /sisamil-guias-medicas/api/credenciados/{cod}/guias-medicas/{codigoGuia}/sadt
    2. GET  /sisamil-credenciado/api/pesquisa/itens-procedimentos-medicos
            ?codigoOuNome={cod_fat}&somenteProcedimentoMedico=false&pesquisaGuiaMedica=true
            → tabela.codigo (ex.: 98), nome, indicadorDeObrigatoriedadeEquipeExecutante
    3. POST /credenciadomedico/contas-automaticas/valor-item-medico
            {"numeroPedido": guia, "itemMedico": cod_fat, "cnes": cnes, "profissionais": []}
            → {"valorItemMedico": 114.85}
    4. PUT  /credenciadomedico/contas-automaticas/guias/sadt/{codigoGuia}
            → 200/201 {"id": "...", "mensagem": "Guia alterada com sucesso.", "avisos": []}

Funções PURAS testáveis no topo (backend/tests/test_amil_op6.py).
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
from typing import TYPE_CHECKING, Optional, Tuple

from selenium.webdriver.support.ui import WebDriverWait

_mod_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path = [p for p in sys.path if not ("Worker" in p and os.path.basename(p)[0].isdigit() and p != _mod_root)]
if sys.path[0] != _mod_root:
    sys.path.insert(0, _mod_root)

from config.constants import (
    CONTAS_MEDICAS_URL,
    API_GUIAS_MEDICAS,
    API_PESQUISA_ITENS_MEDICOS,
    API_VALOR_ITEM_MEDICO,
    API_GUIA_SADT_PUT,
    ACCEPT_CONTAS_AUTOMATICAS,
    ACCEPT_JSON_PADRAO,
    SCRIPT_TIMEOUT_S,
)
from core.exceptions import SessionExpiredError
from core.http_client import fetch_json
from core.session_extractor import extrair_tokens_pagina

if TYPE_CHECKING:
    from base_scraper import BaseScraper


# ═══════════════ Funções puras (testáveis sem Selenium) ═══════════════

JUSTIFICATIVA_ALTERACAO_CODIGO_PADRAO = (
    "Alterado do código de autorização preenchido automaticamente "
    "para o código de faturamento correspondente do pacote."
)

def extrair_parametros_op6(job_data: dict) -> dict:
    """Mescla job_data com params (dict ou string JSON)."""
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


def montar_url_detalhe_sadt(cod_prestador: str, codigo_guia: str) -> str:
    cod_q = urllib.parse.quote(str(cod_prestador).strip(), safe="")
    guia_q = urllib.parse.quote(str(codigo_guia).strip(), safe="")
    return f"{API_GUIAS_MEDICAS}/{cod_q}/guias-medicas/{guia_q}/sadt"


def montar_url_pesquisa_item(codigo_faturamento: str) -> str:
    qs = urllib.parse.urlencode({
        "codigoOuNome": str(codigo_faturamento).strip(),
        "somenteProcedimentoMedico": "false",
        "pesquisaGuiaMedica": "true",
    })
    return f"{API_PESQUISA_ITENS_MEDICOS}?{qs}"


def montar_url_put_sadt(codigo_guia: str) -> str:
    guia_q = urllib.parse.quote(str(codigo_guia).strip(), safe="")
    return f"{API_GUIA_SADT_PUT}/{guia_q}"


def extrair_info_item_medico(resp, codigo_faturamento: str) -> Tuple[Optional[int], Optional[str], bool]:
    """Extrai (tabela_int, descricao, obriga_equipe) da resposta de pesquisa."""
    if not isinstance(resp, list) or not resp:
        return None, None, True
    alvo = str(codigo_faturamento).strip()
    escolhido = next(
        (it for it in resp if isinstance(it, dict) and str(it.get("codigo") or "").strip() == alvo),
        resp[0] if isinstance(resp[0], dict) else None,
    )
    if not escolhido:
        return None, None, True
    tab_raw = (escolhido.get("tabela") or {}).get("codigo") if isinstance(escolhido.get("tabela"), dict) else escolhido.get("tabela")
    try:
        tabela_int = int(tab_raw) if tab_raw is not None else None
    except (TypeError, ValueError):
        tabela_int = None
    desc = (escolhido.get("nome") or "").strip() or None
    obriga_eq = bool(escolhido.get("indicadorDeObrigatoriedadeEquipeExecutante", True))
    return tabela_int, desc, obriga_eq


def extrair_valor_item(resp) -> float:
    """Extrai float de {'valorItemMedico': 114.85}."""
    if not isinstance(resp, dict):
        return 0.0
    try:
        return float(resp.get("valorItemMedico") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _somente_digitos(val) -> str:
    return "".join(ch for ch in str(val or "") if ch.isdigit())


def montar_profissional_sadt_payload(prof_item: dict, prof_existente: Optional[dict] = None) -> dict:
    """Monta item de procedimentos[].profissionais conforme contrato do PUT SADT."""
    prof_item = prof_item or {}
    prof_existente = prof_existente or {}

    grau_cod = int(prof_item.get("grau_participacao") or 12)
    grau_desc = f"{grau_cod} - Clínico" if grau_cod == 12 else str(grau_cod)

    cod_amil_raw = prof_item.get("codigo_amil") or prof_existente.get("idEquipeClinicaOperadora")
    try:
        cod_amil_val = int(cod_amil_raw) if cod_amil_raw is not None and str(cod_amil_raw).strip() else None
    except (TypeError, ValueError):
        cod_amil_val = None

    conselho_tipo = (prof_item.get("conselho") or (prof_existente.get("conselho") or {}).get("tipo") or "").strip()
    conselho_num = (prof_item.get("registro") or (prof_existente.get("conselho") or {}).get("numero") or "").strip()
    conselho_uf = (prof_item.get("uf") or (prof_existente.get("conselho") or {}).get("uf") or "").strip()

    out = {
        "codigoEquipe": prof_existente.get("codigoEquipe"),
        "nome": (prof_item.get("nome") or prof_existente.get("nome") or "").strip(),
        "identificacao": _somente_digitos(prof_item.get("cpf") or prof_existente.get("identificacao")),
        "cbo": str(prof_item.get("cbo") or prof_existente.get("cbo") or "").strip(),
        "conselho": {
            "tipo": conselho_tipo,
            "numero": conselho_num,
            "uf": conselho_uf,
        },
        "grauParticipacao": {"codigo": grau_cod, "descricao": grau_desc},
        "codigoTipoClassificacaoEquipe": prof_existente.get("codigoTipoClassificacaoEquipe") or 1,
        "idEquipeClinicaOperadora": cod_amil_val,
        "indCadastrado": prof_existente.get("indCadastrado") or "N",
        "codigoPrestadorOperadora": prof_existente.get("codigoPrestadorOperadora"),
    }
    if prof_existente.get("id") is not None:
        out["id"] = prof_existente["id"]
    return out


def montar_payload_sadt_put(
    detalhe_atual: dict,
    item_envio: dict,
    valor_unitario: float,
    item_info: Tuple[Optional[int], Optional[str], bool],
    cod_prestador: str,
    enviar_observacao: bool = True,
    observacao_texto: Optional[str] = None,
) -> dict:
    """Constrói o body completo do PUT /contas-automaticas/guias/sadt/{codigoGuia}."""
    payload = json.loads(json.dumps(detalhe_atual or {}))
    tabela_int, desc_item, obriga_eq = item_info

    senha = str(item_envio.get("senha") or payload.get("senha") or "").strip()
    if senha and not payload.get("numeroGuiaPrincipal"):
        payload["numeroGuiaPrincipal"] = senha
    payload["codigoUsuario"] = str(cod_prestador).strip()
    if not payload.get("motivoEncerramentoObito"):
        payload["motivoEncerramentoObito"] = {}
    payload.setdefault("profissionalSolicitante", {"conselho": {}, "cbo": {}})
    payload.setdefault("local", {})
    payload.setdefault("valorTotal", 0)

    data_iso = str(item_envio.get("data_realizacao") or "")[:10]
    data_full = f"{data_iso}T00:00:00" if data_iso else payload.get("dataAtendimento")
    if data_full:
        payload["dataAtendimento"] = data_full

    procs = payload.get("procedimentos") or []
    if not procs:
        raise ValueError(f"Guia {payload.get('codigo')} sem procedimentos no detalhe SADT.")

    proc = procs[0]
    cod_orig = str(proc.get("codigo") or "").strip()
    cod_fat = str(item_envio.get("cod_procedimento_fat") or cod_orig).strip()
    qtd_aut = float(proc.get("quantidadeAutorizada") or proc.get("quantidadeSolicitada") or 1.0)
    valor_u = float(valor_unitario or proc.get("valorUnitario") or 0.0)

    obs_informada = str(item_envio.get("observacao") or "").strip()
    if obs_informada:
        payload["observacao"] = obs_informada
    elif (
        enviar_observacao
        and cod_fat
        and cod_orig
        and cod_fat != cod_orig
        and not str(payload.get("observacao") or "").strip()
    ):
        payload["observacao"] = (observacao_texto or "").strip() or JUSTIFICATIVA_ALTERACAO_CODIGO_PADRAO

    proc["codigo"] = cod_fat
    if tabela_int is not None:
        proc["tabela"] = tabela_int
    if desc_item:
        proc["descricao"] = desc_item
    proc["valorUnitario"] = valor_u
    proc["valorUnitarioAutomatico"] = valor_u
    proc["valorTotal"] = round(valor_u * qtd_aut, 2)
    if data_full:
        proc["data"] = data_full
    if item_envio.get("hora_inicio"):
        proc["horaInicio"] = str(item_envio["hora_inicio"])[:5]
    if item_envio.get("hora_fim"):
        proc["horaFim"] = str(item_envio["hora_fim"])[:5]
    proc["indicadorDeObrigatoriedadeEquipeExecutante"] = bool(obriga_eq or proc.get("indicadorDeObrigatoriedadeEquipeExecutante"))

    profs_orig = proc.get("profissionais") or []
    prof_base = profs_orig[0] if profs_orig else None
    proc["profissionais"] = [montar_profissional_sadt_payload(item_envio.get("profissional") or {}, prof_base)]
    return payload


# ═══════════════ Execução (com driver) ═══════════════

def run(scraper: "BaseScraper", job_data: dict) -> dict:
    """Envia a digitação (PUT SADT) dos itens pré-validados de um Lote AMIL."""
    job_id = job_data.get("job_id")
    params = extrair_parametros_op6(job_data)
    scraper.log("Iniciando OP6 AMIL (Enviar Digitação Faturamento)", job_id=job_id)
    driver = scraper.driver

    cod_prestador = str(scraper.cod_prestador or params.get("cod_prestador") or params.get("codigoPrestador") or "").strip()
    if not cod_prestador:
        raise ValueError("AMIL_OP6_SEM_PRESTADOR: cod_prestador ausente.")

    itens = params.get("itens") or []
    if not isinstance(itens, list) or not itens:
        raise ValueError("AMIL_OP6_SEM_ITENS: nenhum item informado para envio.")

    id_lote_interno = params.get("id_lote_interno") or params.get("id_lote")
    enviar_observacao = bool(params.get("enviar_observacao", True))
    observacao_texto = str(params.get("observacao_texto") or "").strip() or None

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

    cache_itens_medicos = {}
    itens_sucesso = []
    itens_erro = []

    for idx, item in enumerate(itens, start=1):
        codigo_guia = str(item.get("codigo_guia") or item.get("detalhe_id") or "").strip()
        cod_fat = str(item.get("cod_procedimento_fat") or "").strip()
        guia_num = str(item.get("guia") or "").strip()

        try:
            # 1. Detalhe SADT atual
            url_det = montar_url_detalhe_sadt(cod_prestador, codigo_guia)
            detalhe = fetch_json(
                scraper, driver, job_id, url_det, tokens_fn,
                accept_header=ACCEPT_CONTAS_AUTOMATICAS,
                contexto=f"detalhe SADT ({codigo_guia})",
            )
            if not isinstance(detalhe, dict) or not detalhe.get("codigo"):
                raise ValueError(f"Detalhe SADT vazio para guia {codigo_guia}")

            # 2. Pesquisa do código de faturamento (tabela + descrição)
            if cod_fat not in cache_itens_medicos:
                url_pesq = montar_url_pesquisa_item(cod_fat)
                resp_pesq = fetch_json(
                    scraper, driver, job_id, url_pesq, tokens_fn,
                    accept_header=ACCEPT_JSON_PADRAO,
                    contexto=f"pesquisa item médico ({cod_fat})",
                )
                cache_itens_medicos[cod_fat] = extrair_info_item_medico(resp_pesq, cod_fat)
            item_info = cache_itens_medicos[cod_fat]

            # 3. Valor automático do item médico
            cnes = str((detalhe.get("executante") or {}).get("cnes") or "").strip()
            resp_val = fetch_json(
                scraper, driver, job_id, API_VALOR_ITEM_MEDICO, tokens_fn,
                accept_header=ACCEPT_CONTAS_AUTOMATICAS,
                method="POST",
                body_payload={
                    "numeroPedido": str(detalhe.get("numeroPedido") or guia_num),
                    "itemMedico": cod_fat,
                    "cnes": cnes,
                    "profissionais": [],
                },
                contexto=f"valor-item-medico ({cod_fat})",
            )
            valor_u = extrair_valor_item(resp_val)

            # 4. PUT gravação da digitação da guia SADT
            body_put = montar_payload_sadt_put(
                detalhe,
                item,
                valor_u,
                item_info,
                cod_prestador,
                enviar_observacao=enviar_observacao,
                observacao_texto=observacao_texto,
            )
            url_put = montar_url_put_sadt(codigo_guia)
            resp_put = fetch_json(
                scraper, driver, job_id, url_put, tokens_fn,
                accept_header=ACCEPT_CONTAS_AUTOMATICAS,
                method="PUT",
                body_payload=body_put,
                contexto=f"PUT SADT ({codigo_guia})",
            )
            itens_sucesso.append({
                "id": item.get("id"),
                "detalhe_id": item.get("detalhe_id"),
                "codigo_guia": codigo_guia,
                "guia": guia_num,
                "valor": valor_u,
                "mensagem": (resp_put or {}).get("mensagem") if isinstance(resp_put, dict) else "OK",
            })
            scraper.log(
                f"[{idx}/{len(itens)}] Guia {guia_num} ({codigo_guia}) enviada com sucesso (R$ {valor_u:.2f}).",
                job_id=job_id,
            )
        except SessionExpiredError:
            raise
        except Exception as exc:
            msg = str(exc)
            itens_erro.append({
                "id": item.get("id"),
                "detalhe_id": item.get("detalhe_id"),
                "guia": guia_num,
                "erro": msg[:300],
            })
            scraper.log(f"[{idx}/{len(itens)}] Falha ao enviar guia {guia_num}: {msg}", level="WARN", job_id=job_id)

    scraper.log(
        f"OP6 concluída: {len(itens_sucesso)} sucesso(s), {len(itens_erro)} erro(s).",
        job_id=job_id,
    )
    return {
        "id_lote_interno": id_lote_interno,
        "itens_sucesso": itens_sucesso,
        "itens_erro": itens_erro,
    }
