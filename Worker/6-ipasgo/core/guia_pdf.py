"""
PDF oficial da guia IPASGO — download do portal e armazenamento na hub.

O relatório da guia (Relatorios/NovaViewRelatorioGuiaSPSADT) é servido pelo
portal como arquivo PDF (é o que o visualizador de PDF do navegador exibe ao
clicar no ícone de impressão). Este núcleo baixa os bytes com a sessão
autenticada e guarda em ipasgo_guias/<guia>/guia_<guia>.pdf (bucket 'anexos'),
de onde o botão "Imprimir" da hub abre o PDF. Não imprime nada.

Histórico: a versão anterior "fotografava" a aba com Page.printToPDF (A4
retrato + zoom 90%) e armazenava um print da tela em vez do PDF do portal
(guia 27896383, 17/12/2026). Antes disso, window.print() em Chrome headless
era um no-op silencioso: job marcado como impresso sem imprimir (job #31840).
"""

import base64
import re
import time

from core.webplan_client import BASE_PORTAL, WebPlanClient, _eh_pdf
from infra.supabase_store import (
    anexo_storage_existe,
    chave_pdf_guia,
    nome_pdf_guia,
    upload_anexo_storage,
)

TAMANHO_MINIMO_PDF = 1024

# Carrega o módulo GuiasTISS no driver (mesmo bootstrap da OP11): garante os
# cookies da sessão e deixa uma página do portal como contexto para o fetch.
URL_BOOTSTRAP = f"{BASE_PORTAL}/GuiasTISS/LocalizarProcedimentos"


def _orientacao_pdf(pdf_bytes):
    """'paisagem' / 'retrato' pelo primeiro MediaBox (informativo, para os logs)."""
    m = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)", pdf_bytes[:200000] or b"")
    if not m:
        return "desconhecida"
    return "paisagem" if float(m.group(1)) > float(m.group(2)) else "retrato"


def _bootstrap(driver):
    driver.get(URL_BOOTSTRAP)
    for _ in range(10):
        try:
            if driver.execute_script("return document.readyState;") == "complete":
                break
        except Exception:
            pass
        time.sleep(1)
    time.sleep(1)


def _fetch_pdf_contexto_pagina(driver, url):
    """
    Baixa a URL pelo próprio navegador (fetch no contexto da página do portal:
    mesma origem, cookies e User-Agent reais). Segunda via quando o GET via
    requests não devolve PDF. Retorna os bytes ou None.
    """
    timeout_anterior = None
    try:
        timeout_anterior = driver.script_timeout
        driver.set_script_timeout(120)
        res = driver.execute_async_script(
            """
            const url = arguments[0];
            const done = arguments[arguments.length - 1];
            fetch(url, { credentials: 'include' })
              .then(r => r.arrayBuffer().then(buf => {
                const bytes = new Uint8Array(buf), chunk = 0x8000;
                let bin = '';
                for (let i = 0; i < bytes.length; i += chunk) {
                  bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
                }
                done({ status: r.status, contentType: r.headers.get('content-type') || '', b64: btoa(bin) });
              }))
              .catch(e => done({ error: String(e) }));
            """,
            url,
        )
    except Exception:
        return None
    finally:
        if timeout_anterior is not None:
            try:
                driver.set_script_timeout(timeout_anterior)
            except Exception:
                pass
    if not res or res.get("error") or not res.get("b64"):
        return None
    dados = base64.b64decode(res["b64"])
    return dados if _eh_pdf(dados) else None


def _resolver_guia_prestador(db, guia, user_id=None):
    """
    Número da Guia Prestador a partir da base_guias da hub. Jobs legados
    (OP5, /agendamentos/imprimir-ipasgo) não trazem esse número, e a URL do
    relatório exige NumGuiaPrestador. Prefere a linha do próprio usuário.
    """
    if db is None:
        return ""
    try:
        from models import BaseGuia

        q = db.query(BaseGuia.guia_prestador).filter(
            BaseGuia.guia == guia, BaseGuia.guia_prestador.isnot(None)
        )
        if user_id:
            propria = q.filter(BaseGuia.user_id == user_id).first()
            if propria and str(propria[0] or "").strip():
                return str(propria[0]).strip()
        linha = q.first()
        return str(linha[0]).strip() if linha and linha[0] else ""
    except Exception:
        return ""


def _resultado(guia, storage_key, ja_existia, origem=None, tamanho=None, orientacao=None):
    return {
        "numero_guia": guia,
        "storage_key": storage_key,
        "ja_existia": ja_existia,
        "origem": origem,
        "tamanho_bytes": tamanho,
        "orientacao": orientacao,
        "sucesso": True,
    }


def armazenar_pdf_guia(scraper, driver, job_data):
    """
    Baixa o PDF oficial da guia e armazena na hub. Idempotente: com o PDF já
    armazenado, não toca o portal.

    job_data: `guia` (Número da Guia Operadora) e `GuiaPrestador` obrigatórios;
    `url_relatorio` opcional (campo Url que o portal devolve no Localizar).
    Devolve o dict de resultado da OP; sem PDF do portal, lança PermanentError.
    """
    guia = str(job_data.get("guia") or "").strip()
    guia_prestador = str(job_data.get("GuiaPrestador") or "").strip()
    job_id = job_data.get("job_id")

    def _log(msg, level="INFO"):
        scraper.log(msg, level=level, job_id=job_id)

    if not guia or not guia_prestador or guia_prestador == guia:
        # GuiaPrestador ausente (OP5 legado) ou recebido igual ao número da guia
        # (/agendamentos/imprimir-ipasgo): resolve na base_guias da hub.
        if guia and guia_prestador:
            _log(f"GuiaPrestador do job ({guia_prestador}) é inválido; consultando a base_guias da hub.", level="WARN")
        guia_prestador = _resolver_guia_prestador(
            getattr(scraper, "db", None), guia, getattr(scraper, "user_id", None)
        )

    if not guia or not guia_prestador:
        msg = "PermanentError: Parâmetros obrigatórios 'guia' e/ou 'GuiaPrestador' ausentes para baixar o PDF da guia."
        _log(msg, level="ERROR")
        raise ValueError(msg)

    storage_key = chave_pdf_guia(guia)
    if anexo_storage_existe(storage_key):
        _log(f"PDF da guia {guia} já armazenado ({storage_key}) — nada a fazer.")
        return _resultado(guia, storage_key, ja_existia=True)

    # Campo `Url` do Localizar chega como caminho relativo ("/Relatorios/..."):
    # completa com a origem do portal. Só aceita URL do próprio portal.
    url_relatorio = str(job_data.get("url_relatorio") or "").strip()
    if url_relatorio.startswith("/"):
        url_relatorio = BASE_PORTAL + url_relatorio
    if not url_relatorio.startswith(BASE_PORTAL + "/Relatorios/"):
        url_relatorio = ""

    _log(f"Baixando o PDF oficial da guia {guia} (GuiaPrestador {guia_prestador})...")
    _bootstrap(driver)
    client = WebPlanClient(driver, referer_url=URL_BOOTSTRAP)

    try:
        pdf_bytes = client.download_pdf_relatorio_guia(guia, guia_prestador, url=url_relatorio, log=_log)
        origem = "pdf_direto"
    except Exception as err_http:
        _log(
            f"GET do relatório não devolveu PDF ({err_http}); tentando pelo contexto do navegador.",
            level="WARN",
        )
        url = url_relatorio or client.url_relatorio_guia_spsadt(guia, guia_prestador)
        pdf_bytes = _fetch_pdf_contexto_pagina(driver, url)
        if not pdf_bytes:
            raise ValueError(
                f"PermanentError: Portal não devolveu o PDF da guia {guia}. "
                f"HTTP: {err_http}"
            )
        origem = "pdf_navegador"

    if len(pdf_bytes) < TAMANHO_MINIMO_PDF:
        raise ValueError(
            f"PermanentError: PDF da guia {guia} veio com {len(pdf_bytes)} bytes (vazio/inválido)."
        )

    s_key = upload_anexo_storage(guia, nome_pdf_guia(guia), pdf_bytes, content_type="application/pdf")
    if not s_key:
        raise ValueError(f"PermanentError: Falha ao armazenar o PDF da guia {guia} no Storage.")

    orientacao = _orientacao_pdf(pdf_bytes)
    _log(
        f"PDF da guia {guia} armazenado: {len(pdf_bytes) / 1024:.0f} KB, {orientacao}, "
        f"origem {origem} → {s_key}."
    )
    return _resultado(
        guia, s_key, ja_existia=False, origem=origem,
        tamanho=len(pdf_bytes), orientacao=orientacao,
    )
