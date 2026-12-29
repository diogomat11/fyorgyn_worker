"""
OP23 - Dados da Nota Fiscal / Fatura do IPASGO (WebPlan/FacPlan).

Dada a chave da fatura (nº que vem no e-mail do IPASGO pedindo emissão de NF),
consulta `POST /Relatorios/GetDadosNotaFatura` e devolve o JSON completo:
se a NF já foi emitida (NumeroNota/DataNota), valores bruto/impostos/líquido,
glosa e situação/datas de pagamento. LEITURA apenas — nunca emite nota.

Requisição validada ao vivo em 19/12/2026 (sonda #do dia): sessão do OP0 +
navegação até `GuiasTISS/Relatorios/ViewRelatorioServicos` + POST form
`chave=<fatura>&codigoEntidade=<prefixo do prestador>&tipoEntidade=2` com
`X-Requested-With: XMLHttpRequest` — sem token anti-forgery.

Params: `fatura` (chave; aceita `chave`), `codigo_entidade` (default = prefixo
de cod_prestador, ex. "00631") e `tipo_entidade` (default "2").

Retorno: {"status": "dados_nota_fatura_ok", "fatura": …, "dados": <JSON do portal>}.
O resultado fica em result_data do job (nada é importado para base_guias —
rotina marcada como não-importável no hub).
"""
import os
import sys
import time

# ── Isolate Environment ──
_mod_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _mod_root not in sys.path:
    sys.path.insert(0, _mod_root)

from core.webplan_client import WebPlanClient

BOOTSTRAP_URL = "https://novowebplanipasgo.facilinformatica.com.br/GuiasTISS/Relatorios/ViewRelatorioServicos"
CODIGO_ENTIDADE_FALLBACK = "00631"   # prefixo do CódigoPrestador do tenant 14 (00631-2)
TIPO_ENTIDADE_DEFAULT = "2"


def _bootstrap_view_relatorio(driver, scraper, job_id):
    """Navega ao módulo Relatorios/ViewRelatorioServicos e garante sessão autenticada."""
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
    if any(k in curr for k in ("login", "logon", "account")) or "viewrelatorioservicos" not in curr:
        scraper.log("OP23 - Sessão expirada detectada no bootstrap; refazendo login (OP0)...", job_id=job_id)
        scraper.login()
        _nav_and_wait()
    time.sleep(1)


def run(scraper, job_data):
    driver = scraper.driver
    job_id = job_data.get("job_id")

    fatura = str(job_data.get("fatura") or job_data.get("chave") or "").strip()
    if not fatura:
        raise ValueError("OP23 exige o parâmetro 'fatura' (chave da fatura no WebPlan, ex. '1915273').")

    codigo_entidade = str(job_data.get("codigo_entidade") or "").strip()
    if not codigo_entidade:
        prest = str(getattr(scraper, "cod_prestador", "") or "").strip()
        codigo_entidade = prest.split("-")[0] if "-" in prest else ""
    if not codigo_entidade:
        codigo_entidade = CODIGO_ENTIDADE_FALLBACK
    tipo_entidade = str(job_data.get("tipo_entidade") or TIPO_ENTIDADE_DEFAULT).strip()

    scraper.log(f"OP23 - Consultando dados da fatura {fatura} (entidade {codigo_entidade}/{tipo_entidade})...", job_id=job_id)

    _bootstrap_view_relatorio(driver, scraper, job_id)
    client = WebPlanClient(driver, referer_url=BOOTSTRAP_URL)

    def _executar_com_relogin(fn_call):
        nonlocal client
        try:
            return fn_call(client)
        except Exception as exc:
            err_low = str(exc).lower()
            if "401" in err_low or "sessão rejeitada" in err_low or "sessao rejeitada" in err_low:
                scraper.log("OP23 - Sessão rejeitada (401); refazendo login e repetindo...", level="WARN", job_id=job_id)
                scraper.login()
                _bootstrap_view_relatorio(driver, scraper, job_id)
                client = WebPlanClient(driver, referer_url=BOOTSTRAP_URL)
                return fn_call(client)
            raise

    dados = _executar_com_relogin(
        lambda c: c.get_dados_nota_fatura(fatura, codigo_entidade, tipo_entidade, referer=BOOTSTRAP_URL)
    )

    resumo = ""
    if isinstance(dados, dict):
        df = dados.get("DadosFatura") or {}
        pagamentos = dados.get("DadosPagamentoReal") or [{}]
        pag = pagamentos[0] if isinstance(pagamentos[0], dict) else {}
        resumo = (f"NF {df.get('NumeroNota') or '-'} em {df.get('DataNota') or '-'} | "
                  f"bruto {df.get('ValorReal') or '-'} | líquido {df.get('ValorLiquido') or '-'} | "
                  f"pago {pag.get('Pago') or '-'} venc {pag.get('DataVencimento') or '-'}")
    scraper.log(f"OP23 - Fatura {fatura}: {resumo}", job_id=job_id)

    return {
        "status": "dados_nota_fatura_ok",
        "fatura": fatura,
        "codigo_entidade": codigo_entidade,
        "tipo_entidade": tipo_entidade,
        "dados": dados,
    }
