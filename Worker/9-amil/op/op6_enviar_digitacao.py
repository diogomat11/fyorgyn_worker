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
    API_SOLICITANTES_BASE,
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


def montar_url_solicitantes_procedimento(
    cod_prestador: str,
    numero_pedido: str,
    codigo_faturamento: str,
    nome_profissional: str,
) -> str:
    cod_q = urllib.parse.quote(str(cod_prestador).strip(), safe="")
    ped_q = urllib.parse.quote(str(numero_pedido).strip(), safe="")
    proc_q = urllib.parse.quote(str(codigo_faturamento).strip(), safe="")
    qs = urllib.parse.urlencode({
        "nomeCredenciado": (nome_profissional or "").strip(),
        "somenteAlocados": "false",
        "start": "1",
        "limit": "10",
    })
    return f"{API_SOLICITANTES_BASE}/{cod_q}/pedido-autorizacao/{ped_q}/procedimentos/{proc_q}/solicitantes?{qs}"


def extrair_solicitante_amil(resp, prof_item: Optional[dict] = None) -> Optional[dict]:
    """Extrai dados do solicitante/equipe clínica retornado pela API da AMIL."""
    if not isinstance(resp, dict):
        return None
    itens = resp.get("equipeClinicaAutorizacaoItens")
    if not isinstance(itens, list) or not itens:
        return None
    prof_item = prof_item or {}
    cod_amil_alvo = str(prof_item.get("codigo_amil") or "").strip()
    cbo_alvo = str(prof_item.get("cbo") or "").strip()
    cpf_alvo = _somente_digitos(prof_item.get("cpf"))
    nome_alvo = (prof_item.get("nome") or "").strip().upper()

    # 1ª prioridade: código AMIL + CBO exatos (profissionais multi-CBO como Gabriela)
    for it in itens:
        if not isinstance(it, dict):
            continue
        if (
            cod_amil_alvo
            and cbo_alvo
            and str(it.get("codigoTsEquipeClinica") or "").strip() == cod_amil_alvo
            and str(it.get("codigoCbo") or "").strip() == cbo_alvo
        ):
            return it

    escolhido = None
    for it in itens:
        if not isinstance(it, dict):
            continue
        if cod_amil_alvo and str(it.get("codigoTsEquipeClinica") or "").strip() == cod_amil_alvo:
            escolhido = it
            break
        if cpf_alvo and _somente_digitos(it.get("numeroInscricaoFiscal")) == cpf_alvo:
            escolhido = it
            break
        if nome_alvo and (it.get("nomeSolicitante") or "").strip().upper() == nome_alvo:
            escolhido = it
            break
    return escolhido or (itens[0] if isinstance(itens[0], dict) else None)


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


def extrair_item_atualizado_sadt(detalhe: Optional[dict], fallback_valor: float = 0.0) -> dict:
    """Extrai do GET .../sadt pós-PUT os campos atualizados do item para retorno no webhook."""
    if not isinstance(detalhe, dict) or not detalhe.get("codigo"):
        return {}
    procs = detalhe.get("procedimentos") or []
    proc = procs[0] if procs and isinstance(procs[0], dict) else {}

    data_raw = str(proc.get("data") or detalhe.get("dataAtendimento") or "").strip()
    data_iso = data_raw[:10] if len(data_raw) >= 10 else None
    hora_ini = str(proc.get("horaInicio") or "").strip()[:5] or None
    hora_fim = str(proc.get("horaFim") or "").strip()[:5] or None
    cod_fat = str(proc.get("codigo") or "").strip() or None
    val_raw = proc.get("valorTotal") if proc.get("valorTotal") is not None else proc.get("valorUnitario")
    try:
        valor_final = float(val_raw) if val_raw is not None else float(fallback_valor or 0.0)
    except (TypeError, ValueError):
        valor_final = float(fallback_valor or 0.0)

    profs = proc.get("profissionais") or []
    prof_0 = profs[0] if profs and isinstance(profs[0], dict) else {}
    prof_out = None
    if prof_0:
        cons = prof_0.get("conselho") if isinstance(prof_0.get("conselho"), dict) else {}
        grau = prof_0.get("grauParticipacao") if isinstance(prof_0.get("grauParticipacao"), dict) else {}
        cod_amil = prof_0.get("idEquipeClinicaOperadora")
        prof_out = {
            "id_profissional_portal": prof_0.get("id"),
            "nome": (prof_0.get("nome") or "").strip() or None,
            "cpf": _somente_digitos(prof_0.get("identificacao")) or None,
            "cbo": str(prof_0.get("cbo") or "").strip() or None,
            "conselho": str(cons.get("tipo") or "").strip() or None,
            "registro": str(cons.get("numero") or "").strip() or None,
            "uf": str(cons.get("uf") or "").strip() or None,
            "grau_participacao": grau.get("codigo"),
            "codigo_amil": str(cod_amil).strip() if cod_amil is not None else None,
        }

    situacao = str(detalhe.get("situacao") or "DIGITADO").strip().upper()
    return {
        "situacao_portal": situacao,
        "data_realizacao": data_iso,
        "hora_inicio": hora_ini,
        "hora_fim": hora_fim,
        "cod_procedimento_fat": cod_fat,
        "valor": valor_final,
        "profissional": prof_out,
        "portal_meta": {
            "codigo_guia": str(detalhe.get("codigo")),
            "id_procedimento_portal": proc.get("id"),
            "id_profissional_portal": (prof_out or {}).get("id_profissional_portal"),
            "tabela": proc.get("tabela"),
            "cbo": (prof_out or {}).get("cbo"),
        },
    }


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


_CONSELHO_AMIL_MAP = {
    "CREFONO": "CRFA",
}


def _normalizar_conselho_amil(tipo: str) -> str:
    t = (tipo or "").strip().upper()
    return _CONSELHO_AMIL_MAP.get(t, t)


def montar_profissional_sadt_payload(
    prof_item: dict,
    prof_existente: Optional[dict] = None,
    solicitante_amil: Optional[dict] = None,
) -> dict:
    """Monta item de procedimentos[].profissionais conforme contrato do PUT SADT."""
    prof_item = prof_item or {}
    prof_existente = prof_existente or {}
    sol = solicitante_amil or {}

    grau_cod = int(prof_item.get("grau_participacao") or 12)
    grau_desc = f"{grau_cod} - Clínico" if grau_cod == 12 else str(grau_cod)

    cod_amil_raw = (
        prof_item.get("codigo_amil")
        or sol.get("codigoTsEquipeClinica")
        or prof_existente.get("idEquipeClinicaOperadora")
    )
    try:
        cod_amil_val = int(cod_amil_raw) if cod_amil_raw is not None and str(cod_amil_raw).strip() else None
    except (TypeError, ValueError):
        cod_amil_val = None

    conselho_tipo = _normalizar_conselho_amil(
        sol.get("siglaConselho")
        or (prof_existente.get("conselho") or {}).get("tipo")
        or prof_item.get("conselho")
        or ""
    )
    conselho_num = (
        sol.get("numeroCrm")
        or prof_item.get("registro")
        or (prof_existente.get("conselho") or {}).get("numero")
        or ""
    ).strip()
    conselho_uf = (
        sol.get("siglaUfConselho")
        or prof_item.get("uf")
        or (prof_existente.get("conselho") or {}).get("uf")
        or ""
    ).strip()

    try:
        tipo_class_eq = int(sol.get("codigoTipoClassificacaoEquipe") or prof_existente.get("codigoTipoClassificacaoEquipe") or 1)
    except (TypeError, ValueError):
        tipo_class_eq = 1

    out = {
        "codigoEquipe": prof_existente.get("codigoEquipe"),
        "nome": (prof_item.get("nome") or sol.get("nomeSolicitante") or prof_existente.get("nome") or "").strip(),
        "identificacao": _somente_digitos(prof_item.get("cpf") or sol.get("numeroInscricaoFiscal") or prof_existente.get("identificacao")),
        "cbo": str(prof_item.get("cbo") or sol.get("codigoCbo") or prof_existente.get("cbo") or "").strip(),
        "conselho": {
            "tipo": conselho_tipo,
            "numero": conselho_num,
            "uf": conselho_uf,
        },
        "uf": conselho_tipo,
        "numeroConselho": conselho_num,
        "grauParticipacao": {"codigo": grau_cod, "descricao": grau_desc},
        "cadastrado": True,
        "codigoTipoClassificacaoEquipe": tipo_class_eq,
        "idEquipeClinicaOperadora": cod_amil_val,
        "indCadastrado": sol.get("indCadastrado") or prof_existente.get("indCadastrado") or "N",
        "codigoPrestadorOperadora": sol.get("codigoPrestadorOperadora") if sol else prof_existente.get("codigoPrestadorOperadora"),
    }
    prof_id = prof_existente.get("id") if prof_existente.get("id") is not None else sol.get("codigoSolicitante")
    if prof_id is not None:
        out["id"] = prof_id
    return out


def montar_payload_sadt_put(
    detalhe_atual: dict,
    item_envio: dict,
    valor_unitario: float,
    item_info: Tuple[Optional[int], Optional[str], bool],
    cod_prestador: str,
    enviar_observacao: bool = True,
    observacao_texto: Optional[str] = None,
    solicitante_amil: Optional[dict] = None,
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
    qtd_sol = float(proc.get("quantidadeSolicitada") or qtd_aut or 1.0)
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

    h_ini_final = str(item_envio.get("hora_inicio") or proc.get("horaInicio") or "")[:5]
    h_fim_final = str(item_envio.get("hora_fim") or proc.get("horaFim") or "")[:5]
    if h_ini_final and h_fim_final and h_fim_final <= h_ini_final:
        raise ValueError(
            f"AMIL_HORARIO_INVALIDO: hora_fim ({h_fim_final}) deve ser maior que hora_inicio ({h_ini_final})."
        )

    profs_orig = proc.get("profissionais") or []
    prof_base = profs_orig[0] if profs_orig else None
    profs_payload = [
        montar_profissional_sadt_payload(
            item_envio.get("profissional") or {},
            prof_base,
            solicitante_amil=solicitante_amil,
        )
    ]

    substituir_procedimento = bool(cod_fat and cod_orig and cod_fat != cod_orig) or bool(proc.get("automatico"))
    if substituir_procedimento:
        # Contrato HAR Excluir_enviar_dados.har: em guias automáticas ou troca de código,
        # o portal exige remover o procedimento automático antigo e enviar um novo item (id=1).
        novo_proc = {
            "id": 1,
            "fatorReducaoAcrescimo": proc.get("fatorReducaoAcrescimo") or 1,
            "profissionais": profs_payload,
            "quantidadeAutorizada": qtd_aut,
            "quantidadeSolicitada": qtd_sol,
            "valorUnitario": valor_u,
            "valorUnitarioAutomatico": valor_u,
            "valorTotal": round(valor_u * qtd_aut, 2),
            "registroAnvisa": proc.get("registroAnvisa"),
            "codigoRefFabricante": proc.get("codigoRefFabricante"),
            "codigo": cod_fat,
            "descricao": desc_item or proc.get("descricao"),
            "despesa": proc.get("despesa"),
            "tabela": tabela_int if tabela_int is not None else proc.get("tabela"),
            "data": data_full or proc.get("data"),
            "horaInicio": h_ini_final or None,
            "horaFim": h_fim_final or None,
            "indicadorDeObrigatoriedadePacote": bool(proc.get("indicadorDeObrigatoriedadePacote", False)),
        }
        payload["procedimentos"] = [novo_proc]
    else:
        proc["codigo"] = cod_fat
        if tabela_int is not None:
            proc["tabela"] = tabela_int
        if desc_item:
            proc["descricao"] = desc_item
        proc["quantidadeSolicitada"] = qtd_sol
        proc["valorUnitario"] = valor_u
        proc["valorUnitarioAutomatico"] = valor_u
        proc["valorTotal"] = round(valor_u * qtd_aut, 2)
        if data_full:
            proc["data"] = data_full
        if h_ini_final:
            proc["horaInicio"] = h_ini_final
        if h_fim_final:
            proc["horaFim"] = h_fim_final
        proc["indicadorDeObrigatoriedadeEquipeExecutante"] = bool(obriga_eq or proc.get("indicadorDeObrigatoriedadeEquipeExecutante"))
        proc["profissionais"] = profs_payload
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

    tokens_fn = lambda: extrair_tokens_pagina(driver)  # noqa: E731
    url_atual = (driver.current_url or "").lower()
    tokens_ini = tokens_fn() if ("credenciado.amil.com.br" in url_atual and "/login" not in url_atual) else {}
    if not (tokens_ini.get("authorization") and tokens_ini.get("x_session")):
        driver.get(CONTAS_MEDICAS_URL)
        if "/login" in (driver.current_url or "").lower():
            raise SessionExpiredError(f"SESSAO_EXPIRADA: {CONTAS_MEDICAS_URL} redirecionou para /login")
        try:
            WebDriverWait(driver, 20).until(lambda d: d.execute_script("return document.readyState") == "complete")
        except Exception:
            pass
        time.sleep(2)
        tokens_ini = tokens_fn()
    try:
        driver.set_script_timeout(SCRIPT_TIMEOUT_S)
    except Exception:
        pass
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

            # 3. Valor automático do item médico e resolução do solicitante na equipe AMIL
            cnes = str((detalhe.get("executante") or {}).get("cnes") or "").strip()
            numero_pedido = str(detalhe.get("numeroPedido") or guia_num)
            prof_item = item.get("profissional") or {}
            cbo_prof = str(prof_item.get("cbo") or "").strip()
            profs_valor = [{"funcao": int(prof_item.get("grau_participacao") or 12), "cbo": cbo_prof}] if cbo_prof else []
            resp_val = fetch_json(
                scraper, driver, job_id, API_VALOR_ITEM_MEDICO, tokens_fn,
                accept_header=ACCEPT_CONTAS_AUTOMATICAS,
                method="POST",
                body_payload={
                    "numeroPedido": numero_pedido,
                    "itemMedico": cod_fat,
                    "cnes": cnes,
                    "profissionais": profs_valor,
                },
                contexto=f"valor-item-medico ({cod_fat})",
            )
            valor_u = extrair_valor_item(resp_val)

            solicitante_amil = None
            if prof_item.get("nome"):
                try:
                    url_sol = montar_url_solicitantes_procedimento(
                        cod_prestador, numero_pedido, cod_fat, prof_item.get("nome") or ""
                    )
                    resp_sol = fetch_json(
                        scraper, driver, job_id, url_sol, tokens_fn,
                        accept_header=ACCEPT_JSON_PADRAO,
                        contexto=f"solicitantes ({codigo_guia})",
                    )
                    solicitante_amil = extrair_solicitante_amil(resp_sol, prof_item)
                except SessionExpiredError:
                    raise
                except Exception as exc_sol:
                    scraper.log(
                        f"[{idx}/{len(itens)}] Aviso ao consultar solicitantes ({codigo_guia}): {exc_sol}",
                        level="WARN",
                        job_id=job_id,
                    )

            # 4. PUT gravação da digitação da guia SADT
            body_put = montar_payload_sadt_put(
                detalhe,
                item,
                valor_u,
                item_info,
                cod_prestador,
                enviar_observacao=enviar_observacao,
                observacao_texto=observacao_texto,
                solicitante_amil=solicitante_amil,
            )
            url_put = montar_url_put_sadt(codigo_guia)
            resp_put = fetch_json(
                scraper, driver, job_id, url_put, tokens_fn,
                accept_header=ACCEPT_CONTAS_AUTOMATICAS,
                method="PUT",
                body_payload=body_put,
                contexto=f"PUT SADT ({codigo_guia})",
            )

            # 5. Reconsulta o detalhe SADT pós-PUT para devolver via webhook o estado real gravado no portal
            atualizado = {}
            try:
                detalhe_pos = fetch_json(
                    scraper, driver, job_id, url_det, tokens_fn,
                    accept_header=ACCEPT_CONTAS_AUTOMATICAS,
                    contexto=f"detalhe SADT pós-PUT ({codigo_guia})",
                )
                atualizado = extrair_item_atualizado_sadt(detalhe_pos, fallback_valor=valor_u)
            except SessionExpiredError:
                raise
            except Exception as exc_pos:
                scraper.log(
                    f"[{idx}/{len(itens)}] Aviso ao reconsultar detalhe pós-PUT ({codigo_guia}): {exc_pos}",
                    level="WARN",
                    job_id=job_id,
                )

            item_retorno = {
                "id": item.get("id"),
                "detalhe_id": item.get("detalhe_id"),
                "codigo_guia": codigo_guia,
                "guia": guia_num,
                "valor": atualizado.get("valor", valor_u),
                "mensagem": (resp_put or {}).get("mensagem") if isinstance(resp_put, dict) else "OK",
            }
            if atualizado:
                item_retorno.update(atualizado)
            itens_sucesso.append(item_retorno)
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
