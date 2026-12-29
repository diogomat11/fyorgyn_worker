"""
OP24 - Cancelar guia/solicitação no regulador do IPASGO (WebPlan/FacPlan).

Cancela a guia via `POST /LocalizarProcedimentos/Cancelar` — o mesmo POST que
o botão "Cancelar" da tela LocalizarProcedimentos faz. O HAR de referência
(cancelar_solicitacao_ipasgo.har, 26/12/2026) mostra que o payload é a
serialização jQuery do VIEWMODEL da linha (~489 campos): escalares da guia +
arrays (`ChavesUtLib[]`, `Situacoes[]`, `CodigoAMBESituacoes[]`, `CodigoAMB[]`,
`Itens[i][campo]`…) + flags de tela, SEM token anti-forgery (a proteção é a
sessão) e sem campo de motivo obrigatório. Resposta de sucesso:
{"Guias":[{"NumeroGuiaPrestador":…,"StatusCancelamentoGuia":0}],…}.

Por isso a OP NÃO digita os campos: consulta a guia no
`/LocalizarProcedimentos/Localizar` (o model da linha veio de lá), serializa a
linha no formato jQuery e anexa o bloco de viewmodel da tela (constantes do
HAR) para as chaves que a linha não trouxer.

Params:
  guia          (obrigatório) número da guia OPERADORA;
  guia_prestador (opcional) desambigua quando a operadora bate em 2+ linhas;
  confirmar     DESTRUTIVO: sem `confirmar: true` a OP só SIMULA (lê a linha e
                devolve o que faria) — nunca envia o POST de cancelamento.

Fluxo: bootstrap LocalizarProcedimentos → Localizar (linha) → já "Cancelado"?
→ `ja_cancelada` (idempotente) → Cancelar → StatusCancelamentoGuia 0 =
sucesso → re-consulta confirma `Situacao = Cancelado` → encadeia a OP11
(skip_login) para o hub atualizar `solicitacoes.status_solicitacao` (o import
genérico do hub consome o `op11_data`, como na OP15/OP22).

Retorno: {"status": "guia_cancelada"|"ja_cancelada"|"simulacao", "numero_guia",
"guia_prestador", "status_cancelamento", "op11_data": [...]}.
"""
import os
import sys
import time
import importlib.util

# ── Isolate Environment ──
_mod_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _mod_root not in sys.path:
    sys.path.insert(0, _mod_root)

from core.webplan_client import WebPlanClient

BOOTSTRAP_URL = "https://novowebplanipasgo.facilinformatica.com.br/GuiasTISS/LocalizarProcedimentos"


def _load_op11_module():
    spec = importlib.util.spec_from_file_location(
        "op11_import_guias_api", os.path.join(_mod_root, "op", "op11_import_guias_api.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _bootstrap_localizar_context(driver, scraper, job_id):
    """Navega ao módulo LocalizarProcedimentos, garante sessão autenticada e fecha notificações."""
    def _nav_and_wait():
        driver.get(BOOTSTRAP_URL)
        for _ in range(10):
            try:
                if driver.execute_script("return document.readyState;") == "complete":
                    break
            except Exception:
                pass
            time.sleep(1)
        time.sleep(2)

    _nav_and_wait()
    curr = (getattr(driver, "current_url", "") or "").lower()
    if any(k in curr for k in ("login", "logon", "account")) or "localizarprocedimentos" not in curr:
        scraper.log("OP24 - Sessão expirada detectada no bootstrap; refazendo login (OP0)...", job_id=job_id)
        scraper.login()
        _nav_and_wait()

    op11_mod = _load_op11_module()
    for attempt in range(5):
        if op11_mod._close_notification_robust(driver, scraper, job_id):
            scraper.log(f"OP24 - Notificação fechada na tentativa {attempt + 1}", job_id=job_id)
            break
    time.sleep(1)


def _rodar_op11_da_guia(scraper, job_data, guia):
    """Executa a OP11 filtrando pela guia operadora e devolve suas linhas."""
    op11_job_data = dict(job_data)
    op11_job_data["guia"] = guia
    op11_job_data["skip_login"] = True
    op11_job_data.pop("data_ini", None)
    op11_job_data.pop("data_fim", None)
    # A OP11 devolve {"data": <linhas>, "guias_sem_pdf": [...]}; aqui só importam as linhas.
    resultado = scraper.execute_op("op11_import_guias_api", op11_job_data)
    if isinstance(resultado, dict):
        return resultado.get("data") or []
    return resultado or []


def _valor_form(v):
    """Escalar no formato que o form do portal usa (serialização do viewmodel)."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is None:
        return ""          # HAR: Senha=, MotivoAlta=, DataRealizacao= (null vira vazio)
    return str(v)


def _serializar_linha(row):
    """
    Linha do Localizar → lista de pares (chave, valor) na serialização jQuery
    do viewmodel: escalares diretos, listas de escalar como `k[]` (uma entrada
    por item), listas de dicts como `k[i][campo]` (Itens), dicts como
    `k[sub]`. Preserva ordem e duplicatas (ChavesUtLib[] ×N). Nos itens, anexa
    os flags de tela ausentes (IsChecked=false, CanChange=true,
    FoiGeradoSenha=false — o servidor não os manda no Localizar, a tela sim).
    """
    pares = []

    def _emit(chave, v):
        if isinstance(v, dict):
            for sub, sv in v.items():
                _emit(f"{chave}[{sub}]", sv)
            return
        if isinstance(v, list):
            if not v:
                return  # array vazio não é enviado (jQuery)
            if all(not isinstance(x, (list, dict)) for x in v):
                for x in v:
                    pares.append((f"{chave}[]", _valor_form(x)))
            else:
                for i, item in enumerate(v):
                    if isinstance(item, dict):
                        emitidos = set()
                        for sub, sv in item.items():
                            pares.append((f"{chave}[{i}][{sub}]", _valor_form(sv)))
                            emitidos.add(sub)
                        for sub, val in (("IsChecked", "false"), ("CanChange", "true"),
                                         ("FoiGeradoSenha", "false")):
                            if sub not in emitidos:
                                pares.append((f"{chave}[{i}][{sub}]", val))
                    else:
                        pares.append((f"{chave}[{i}]", _valor_form(item)))
            return
        pares.append((chave, _valor_form(v)))

    for k, v in (row or {}).items():
        _emit(str(k), v)
    return pares


def _bloco_viewmodel(row, guia_oper, guia_prest):
    """
    Campos de tela do viewmodel (grupo D do HAR) que o Localizar não devolve —
    anexados só para chaves ainda não emitidas pela linha. Valores de tela
    variáveis (tooltip/css, `novaObservacao=undefined`, datas de tela) vão
    como no HAR; os de conteúdo (SituacaoTiss, MotivoSituacaoEmAnalise, Url)
    derivam da linha/números de guia quando a linha não os trouxer.
    """
    gp, gpre = str(guia_oper), str(guia_prest)
    base_rel = f"NumGuiaOperadora={gp}&NumGuiaPrestador={gpre}"
    estaticos = [
        ("Pacote", "0"),
        ("DtAlta", ""),
        ("TemAltaEmAberto", "false"),
        ("EhAltaAdministrativa", "false"),
        ("MensagemInternacaoAoLiberarSenha", ""),
        ("DadosParaDtLiberacaoTela", ""),
        ("SituacaoTiss", str((row or {}).get("SituacaoTiss") or (row or {}).get("Situacao") or "")),
        ("MotivoSituacaoEmAnalise", ""),
        ("MotivoSituacaoEmAnaliseTiss", ""),
        ("MotivoSituacaoEmAnaliseCurto", ""),
        ("PossuiAnexoClinico", "false"),
        ("EhBiometriaValida", "false"),
        ("EhPendente", "true"),
        ("Url", f"/Relatorios/NovaViewRelatorioGuiaSPSADT?{base_rel}"),
        ("UrlAnexoQuimio", f"/Relatorios/ViewRelatorioGuiaAnexoQuimioterapia?{base_rel}"),
        ("UrlAnexoRadio", f"/Relatorios/ViewRelatorioGuiaAnexoRadioterapia?{base_rel}"),
        ("UrlAnexoOPME", f"/Relatorios/ViewRelatorioGuiaAnexoOPME?{base_rel}"),
        ("PossuiAnexosNaLixeira", "false"),
        ("HasConfirmacao", "false"),
        ("HasTodosItensConfirmados", "false"),
        ("HasSenha", "false"),
        ("HasSenhaExcetoNegCanc", "false"),
        ("PossuiProcedimentosNegados", "false"),
        ("PossuiProcedimentosNegadosOuCancelados", "false"),
        ("PermiteAlterarBeneficiarioNoLocal", "false"),
        ("PossuiOpmeQuimio", "false"),
        ("FoiReapresentado", "false"),
        ("PermiteReapresentar", "false"),
        ("TipoGuiaReapresentacao", "2"),
        ("PossuiPedidoExame", "false"),
        ("IdPedidoExame", "null"),
        ("PodeCancelarGuiaOriginalReapresentacao", "true"),
        ("PermiteAvaliarAtendimento", "false"),
        ("PermiteCancelarAtendimento", "false"),
        ("PermiteInformarDataNaConfirmacaoProcedimentos", "false"),
        ("PermiteCancelarConfirmacaoeProcedimentos", "false"),
        ("UltimoModeloParecer", "null"),
        ("DiariaAdequacao", ""),
        ("isProcessing", "true"),
        ("LixeiraEstaAberta", "false"),
        ("AnexosOb", ""),
        ("AnexosNaLixeiraOb", ""),
        ("novaObservacao", "undefined"),
        ("PodeAdicionarNovosDados", "false"),
        ("listaCorpoClinico", ""),
        ("ExibeAlterarStatus", "true"),
        ("TooltipImpressao", "Gerar relatório TISS"),
        ("CssImpressao", "fa fa-file-pdf-o fa-2x text-success pointer"),
        ("TooltipCancelamento", "Cancelar"),
        ("CssCancelamento", "fa fa-remove fa-2x pointer text-danger"),
        ("openClose", "undefined"),
        ("CodSegurado", str((row or {}).get("CodigoBenficiario") or "")),
        ("TooltipModalConfirmarProcedimentos", "Confirmar procedimentos"),
        ("TemItemNaoSeriado", "false"),
        ("TextoCancelamentoVencimento", ""),
        ("MotivoAlta", ""),
        ("DataRealizacao", ""),
    ]
    return estaticos


def run(scraper, job_data):
    driver = scraper.driver
    job_id = job_data.get("job_id")

    guia = str(job_data.get("guia") or job_data.get("numero_guia") or "").strip()
    guia_prestador = str(job_data.get("guia_prestador") or "").strip()
    confirmar = job_data.get("confirmar") is True or str(job_data.get("confirmar") or "").strip().lower() == "true"

    if not guia:
        raise ValueError("OP24 exige o parâmetro 'guia' (número da guia operadora).")

    scraper.log(
        f"OP24 - Cancelar guia {guia} (prestador={guia_prestador or 'a descobrir'}); "
        f"confirmar={'SIM' if confirmar else 'NÃO (simulação)'}...",
        job_id=job_id,
    )

    _bootstrap_localizar_context(driver, scraper, job_id)
    client = WebPlanClient(driver, referer_url=BOOTSTRAP_URL)

    def _executar_com_relogin(fn_call):
        nonlocal client
        try:
            return fn_call(client)
        except Exception as exc:
            err_low = str(exc).lower()
            if "401" in err_low or "sessão rejeitada" in err_low or "sessao rejeitada" in err_low:
                scraper.log("OP24 - Sessão rejeitada (401); refazendo login e repetindo operação...", level="WARN", job_id=job_id)
                scraper.login()
                _bootstrap_localizar_context(driver, scraper, job_id)
                client = WebPlanClient(driver, referer_url=BOOTSTRAP_URL)
                return fn_call(client)
            raise

    def _consultar(c, page=1):
        return c.post_consultar_guias(
            page=page,
            codigo_prestador=str(getattr(scraper, "cod_prestador", "") or ""),
            guia=guia,
        )

    def _achar_linha(resposta):
        procs = (resposta or {}).get("Procedimentos") or []
        linhas = [p for p in procs if str(p.get("NumeroGuiaOperadora") or "").strip() == guia]
        if guia_prestador:
            linhas = [p for p in linhas if str(p.get("NumeroGuiaPrestador") or "").strip() == guia_prestador]
        return linhas

    resposta = _executar_com_relogin(lambda c: _consultar(c))
    linhas = _achar_linha(resposta)
    if not linhas:
        raise ValueError(f"OP24 - Guia {guia} não encontrada no portal (LocalizarProcedimentos).")
    if len(linhas) > 1 and not guia_prestador:
        prests = sorted({str(p.get("NumeroGuiaPrestador") or "") for p in linhas})
        raise ValueError(
            f"OP24 - Guia {guia} bateu em {len(linhas)} linhas no portal "
            f"({', '.join(prests)}): informe 'guia_prestador' para desambiguar."
        )
    row = linhas[0]
    gp = str(row.get("NumeroGuiaOperadora") or guia)
    gpre = str(row.get("NumeroGuiaPrestador") or "")
    situacao = str(row.get("Situacao") or "").strip()

    if "cancelad" in situacao.lower():
        scraper.log(f"OP24 - Guia {guia} já está '{situacao}' no portal: nada a fazer.", job_id=job_id)
        try:
            op11_data = _rodar_op11_da_guia(scraper, job_data, guia)
        except Exception as e:
            scraper.log(f"OP24 - OP11 de atualização falhou (segue): {e}", level="WARN", job_id=job_id)
            op11_data = []
        return {
            "status": "ja_cancelada",
            "numero_guia": gp,
            "guia_prestador": gpre,
            "situacao": situacao,
            "op11_data": op11_data,
        }

    if not confirmar:
        scraper.log(f"OP24 - SIMULAÇÃO: guia {guia} está '{situacao}'; sem 'confirmar': true nada é cancelado.", job_id=job_id)
        return {
            "status": "simulacao",
            "numero_guia": gp,
            "guia_prestador": gpre,
            "situacao_atual": situacao,
            "mensagem": "Recrie o job com 'confirmar': true para cancelar de fato no portal.",
        }

    # Serializa a LINHA do portal (model pré-cancelamento, como a tela faz) + bloco de tela
    campos = _serializar_linha(row)
    emitidas = {k for k, _ in campos}
    for chave, valor in _bloco_viewmodel(row, gp, gpre):
        if chave not in emitidas:
            campos.append((chave, valor))
    scraper.log(f"OP24 - Enviando Cancelar com {len(campos)} campos...", job_id=job_id)

    resp_cancel = _executar_com_relogin(lambda c: c.cancelar_guia(campos, referer=BOOTSTRAP_URL))

    status_cod, prest_resp = None, None
    for g in ((resp_cancel or {}).get("Guias") or []):
        if str(g.get("NumeroGuiaPrestador") or "") == gpre or len((resp_cancel or {}).get("Guias") or []) == 1:
            status_cod = g.get("StatusCancelamentoGuia")
            prest_resp = g.get("NumeroGuiaPrestador")
            break
    if status_cod not in (0, "0", None):
        raise ValueError(f"OP24 - Portal recusou o cancelamento da guia {guia} (StatusCancelamentoGuia={status_cod}).")

    # Confirmação por re-consulta: a guia tem de aparecer "Cancelado"
    confirmado = False
    for tentativa in range(3):
        time.sleep(2)
        resp2 = _executar_com_relogin(lambda c, page=1: _consultar(c, page))
        linhas2 = _achar_linha(resp2)
        sit2 = str((linhas2[0].get("Situacao") if linhas2 else "") or "")
        if "cancelad" in sit2.lower():
            confirmado = True
            break
        scraper.log(f"OP24 - Tentativa {tentativa + 1}: portal ainda mostra '{sit2 or '?'}'; aguardando...", job_id=job_id)
    if not confirmado:
        raise ValueError(
            f"OP24 - Cancelamento enviado (StatusCancelamentoGuia={status_cod}) mas a re-consulta "
            f"não confirmou 'Cancelado' para a guia {guia}. Verificar no portal antes de repetir."
        )

    scraper.log(f"OP24 - Guia {guia} cancelada e confirmada no portal ('{sit2}').", job_id=job_id)
    try:
        op11_data = _rodar_op11_da_guia(scraper, job_data, guia)
    except Exception as e:
        scraper.log(f"OP24 - OP11 pós-cancelamento falhou (hub atualiza na próxima consulta): {e}", level="WARN", job_id=job_id)
        op11_data = []

    return {
        "status": "guia_cancelada",
        "numero_guia": gp,
        "guia_prestador": gpre or str(prest_resp or ""),
        "status_cancelamento": status_cod,
        "situacao_portal": sit2,
        "op11_data": op11_data,
    }
